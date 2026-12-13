"""视频播放器：ffmpeg 解码 → rawvideo 管道 → pygame Surface。

为什么不用 pygame 自带的影片模块：pygame-ce 2.x 已经没有 `pygame.movie` 了，
而 mp4 解复用/解码（H.264 / HEVC）自己写不现实。这里把 **ffmpeg 当解码子进程**：

    ffmpeg -i in.mp4 -vf scale=<w>:-2 -fps_mode cfr -r <fps> -f rawvideo -pix_fmt rgb24 -

后台线程按帧读满固定字节数，塞进有界队列；主循环按「第几帧」取图，取不到就
继续显示上一帧（宁可慢一帧，也不卡住主线程）。

设计约束
--------
- **不落盘中间帧**：全程内存流，2.2MB/帧 × 6 帧预取 ≈ 14MB，跑完即释放。
- **不重采样时间轴**：输出用 CFR（`-r`），播放端按 `帧号 = 时间 × fps` 取图，
  音频单独走 wav，两边都以「秒」为准，不靠帧计数对齐。
- **解码比播放快**（实测 8 倍实时），所以队列满时解码线程会阻塞，自动限速。
- 进程带 `CREATE_NO_WINDOW`，打包成 windowed exe 后不会闪黑框。
- 找不到 ffmpeg / 文件缺失时 `available=False`，调用方回退旧演出，不抛异常。
"""

import os
import subprocess
import sys
import threading


def _creation_flags():
    if sys.platform.startswith("win"):
        return 0x08000000        # CREATE_NO_WINDOW
    return 0


def _exe_suffix():
    return ".exe" if sys.platform.startswith("win") else ""


def find_ffmpeg():
    """按优先级找 ffmpeg 可执行文件；找不到返回 None。

    1. 环境变量 `WURAN_FFMPEG`（自己装了解码器的人可以指定）
    2. 打包后的 `_MEIPASS/ffmpeg.exe`（build_exe 会把它塞进包里）
    3. 程序目录 `assets/bin/ffmpeg.exe`（外置替换，无需重新打包）
    4. 开发环境：imageio_ffmpeg 自带的那个
    """
    env = os.environ.get("WURAN_FFMPEG", "").strip()
    if env and os.path.isfile(env):
        return env
    # 用户下载目录：视频与解码器一起补下来的位置
    try:
        from src.core.paths import writable_dir
        cands_dl = [os.path.join(writable_dir(), "video", "ffmpeg" + _exe_suffix())]
    except Exception:
        cands_dl = []
    root = getattr(sys, "_MEIPASS", "")
    cands = list(cands_dl)
    if root:
        cands.append(os.path.join(root, "ffmpeg" + _exe_suffix()))
        cands.append(os.path.join(root, "assets", "bin", "ffmpeg" + _exe_suffix()))
    base = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False)
                                           else __file__))
    cands.append(os.path.join(base, "assets", "bin", "ffmpeg" + _exe_suffix()))
    cands.append(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(base))),
                              "assets", "bin", "ffmpeg" + _exe_suffix()))
    for p in cands:
        if p and os.path.isfile(p):
            return p
    try:                                  # 开发环境兜底
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def find_media_dir():
    """视频素材目录：返回**真的装着 mp4** 的那个目录。

    候选顺序：环境变量 → 用户下载目录（writable_dir/video）→ 包内 assets/video →
    程序目录 assets/video → 当前目录。空目录不算数（否则一个空文件夹就会把
    自带的素材挡住）。
    """
    env = os.environ.get("WURAN_VIDEO_DIR", "").strip()
    if env:
        return env
    root = getattr(sys, "_MEIPASS", "")
    base = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False)
                                           else __file__))
    cands = []
    try:
        from src.core.paths import writable_dir
        cands.append(os.path.join(writable_dir(), "video"))
    except Exception:
        pass
    if root:
        cands.append(os.path.join(root, "assets", "video"))
    cands.append(os.path.join(os.path.dirname(os.path.dirname(base)), "assets", "video"))
    cands.append(os.path.join(base, "assets", "video"))
    cands.append(os.path.join(os.getcwd(), "assets", "video"))

    fallback = ""
    for cand in cands:
        if not os.path.isdir(cand):
            continue
        if not fallback:
            fallback = cand
        try:
            if any(n.lower().endswith(".mp4") for n in os.listdir(cand)):
                return cand
        except OSError:
            continue
    return fallback or os.path.join(os.getcwd(), "assets", "video")


class VideoPlayer:
    """一次播放的完整生命周期：start() → frame(t) → close()。"""

    def __init__(self, path, fps=24.0, width=1280, prefetch=6, audio_path="",
                 size=None):
        self.path = path
        self.fps = max(1.0, float(fps))
        self.width = int(width) if width else 0
        self.prefetch = max(1, int(prefetch))
        self.audio_path = audio_path
        self.available = False
        self.error = ""
        self.proc = None
        self.thread = None
        self.audio = None
        self.channel = None
        self._frames = []
        self._cond = threading.Condition()
        self._closed = False
        self._eof = False
        self._size = tuple(size) if size else None   # (w, h)，由配置给出
        self._frame_bytes = 0
        self._last = None
        self._dropped = 0

    # ---------------------------------------------------------- 生命周期
    def open(self):
        """启动解码线程。返回是否可用（不可用时调用方走回退分支）。"""
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            self.error = "找不到 ffmpeg"
            return False
        if not self.path or not os.path.isfile(self.path):
            self.error = f"缺少视频文件：{os.path.basename(self.path or '')}"
            return False
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
               "-i", self.path]
        if self.width:
            cmd += ["-vf", f"scale={self.width}:-2:flags=bilinear"]
        cmd += ["-fps_mode", "cfr", "-r", f"{self.fps:.3f}",
                "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
        try:
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL, creationflags=_creation_flags())
        except OSError as e:
            self.error = f"无法启动解码器：{e}"
            return False

        # 输出尺寸：配置里写死了宽高（prepare_videos.py 生成），不用猜
        w = int(self._size[0]) if self._size else (self.width or 1280)
        h = int(self._size[1]) if self._size else (int(round(w * 9 / 16)) & ~1)
        self._size = (w, h)
        self._frame_bytes = w * h * 3
        self.available = True
        self._start_audio()
        self.thread = threading.Thread(target=self._reader, name="video-decode",
                                       daemon=True)
        self.thread.start()
        return True

    def _start_audio(self):
        if not self.audio_path or not os.path.isfile(self.audio_path):
            return
        try:
            import pygame
            if not pygame.mixer.get_init():
                return
            self.audio = pygame.mixer.Sound(self.audio_path)
        except Exception:
            self.audio = None

    def play_audio(self, volume=None):
        if self.audio is None:
            return
        try:
            if volume is not None:
                self.audio.set_volume(max(0.0, min(1.0, float(volume))))
            self.channel = self.audio.play()
        except Exception:
            self.channel = None

    def close(self):
        self._closed = True
        with self._cond:
            self._frames = []
            self._cond.notify_all()
        try:
            if self.channel is not None:
                self.channel.stop()
        except Exception:
            pass
        self.channel = None
        self.audio = None
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass
            try:
                proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    # ---------------------------------------------------------- 取帧
    def frame(self, t):
        """返回 t 秒（按 fps 折算成帧号）对应的 Surface；暂时没有就返回上一帧。"""
        if not self.available:
            return None
        import pygame
        idx = max(0, int(t * self.fps))
        got = None
        with self._cond:
            while self._frames and self._frames[0][0] <= idx:
                got = self._frames.pop(0)
            self._cond.notify_all()
        if got is not None:
            self._last = got[1]
        data = self._last
        if data is None:
            return None
        try:
            return pygame.image.frombuffer(data, self._size, "RGB")
        except Exception:
            return None

    def buffered(self):
        with self._cond:
            return len(self._frames)

    # ---------------------------------------------------------- 线程
    def _read_exact(self, n):
        stream = self.proc.stdout if self.proc else None
        if stream is None:
            return None
        parts = []
        got = 0
        while got < n:
            try:
                chunk = stream.read(n - got)
            except Exception:
                return None
            if not chunk:
                return None
            parts.append(chunk)
            got += len(chunk)
        return parts[0] if len(parts) == 1 else b"".join(parts)

    def _reader(self):
        idx = 0
        while not self._closed:
            size = self._frame_bytes
            buf = self._read_exact(size)
            if buf is None:
                break
            with self._cond:
                while len(self._frames) >= self.prefetch and not self._closed:
                    self._cond.wait(0.05)
                if self._closed:
                    break
                self._frames.append((idx, buf))
                self._cond.notify_all()
            idx += 1
        self._eof = True
        with self._cond:
            self._cond.notify_all()

    @property
    def eof(self):
        return self._eof

    def stats(self):
        return {"buffered": self.buffered(), "eof": self._eof,
                "size": self._size, "fps": self.fps}
