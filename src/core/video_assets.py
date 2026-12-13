"""视频素材下载器（v7.22）：分片并发 + 片级断点续传。

## 为什么要分片（不是在文件里多开线程）

实测（2026-12-08，真实 Gitee 源）：`foruda.gitee.com` 的附件直链

* **按 TCP 连接限速 ~1.95 MB/s（16Mbps）**，但**没有 IP 级总限速**：
  1/4/8/16/32 连接 → 1.99 / 7.99 / 15.67 / 31.92 / 61.85 MB/s；
* **完全不支持 `Range`**：永远 `200` + 全量 `Content-Length`，没有 `Accept-Ranges`。

所以「单文件开 N 个线程各下字节区间」在这源上无效（最后一个流仍要读完整文件，
墙钟时间不变，还多烧流量）。唯一办法是把「分片」从协议层下沉到**文件层**：
每个 4 MiB 分片是一个独立文件，各占一条连接、各吃一份 1.95 MB/s 配额。
（清单 v2 由 `tools/shard_videos.py` 生成，分片放 `videos-2` Release。）

## 会话流程

1. `start(verify)` → 后台线程 `_worker`；
2. `_prepare()`：整文件已在且大小对（verify 时还比 sha256）→ 直接算完成；
   否则扫已有分片，把能用的字节计入进度并列入待下清单；
3. `_download_files()`：分片队列 + 线程池并发拉，连接数 AIMD 自适应（8→24）；
4. 每个文件的分片齐了 → 按序拼装 → **整文件 sha256** 校验 → 原子替换；
5. 拼装产物如果是 zip（解码器），再解出 exe。

## 断点续传

* 片级：已存在且大小/哈希正确的分片直接跳过（这就是断点，比 Range 可靠）；
* 片内：`.part` + `Range` 续传 —— **但必须先看状态码**：源站忽略 Range 时返回
  200 全量，此时必须 `got=0`、用 `"wb"` 重写，绝不能 `"ab"` 追加
  （v7.21 及之前就错在无条件 `"ab"`：跳过下载后再启动会「大小不符」永久报错）。

线程只写 `state / done / current / error` 等简单属性（GIL 下安全），
界面读它们画状态；**不要**从线程里碰 pygame。
"""

import hashlib
import os
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from src.core.paths import writable_dir

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

STATE_IDLE = "idle"
STATE_CHECK = "check"       # 正在校验本地文件
STATE_DOWNLOAD = "download"
STATE_READY = "ready"
STATE_ERROR = "error"

CHUNK = 1 << 18             # 256KB：够大省系统调用，够小让进度条与「跳过」响应及时
SPEED_EVERY = 0.5           # 下载速度的刷新间隔（秒）：太快会一直跳，0.5s 看着稳

START_CONNS = 8             # 起始并发：首屏立刻有速度，又不会一上来就打爆源站
MIN_CONNS = 4
MAX_CONNS = 24              # 上限：实测 32 连接 869MB 未被限，但 24 更保守
GROW_EVERY = 2.0            # AIMD 采样间隔
GROW_RATIO = 1.15           # 吞吐还涨 15% 以上 → 加连接
FLAT_RATIO = 1.05           # 涨不到 5% → 已经贴住带宽/源站上限 → 退一档
SHARD_RETRY = 3


def video_dir():
    """用户数据目录下的视频目录（下载目标，也是播放优先读取的位置）。"""
    return os.path.join(writable_dir(), "video")


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def _sha256(path, on_bytes=None, stop=None, chunk=CHUNK):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            blk = f.read(chunk)
            if not blk:
                break
            h.update(blk)
            if on_bytes is not None:
                on_bytes(len(blk))
            if stop is not None and stop():
                raise InterruptedError("已跳过")
    return h.hexdigest()


def _mb(n):
    return f"{max(0.0, n / 1048576.0):.1f}MB"


def download_one(url, dst, want_size=0, want_sha="", stop=None, on_bytes=None,
                 timeout=30, retries=SHARD_RETRY):
    """单文件下载（带 `.part` 续传 + 大小/sha256 校验）。

    **Range 兼容性**：先看响应状态码。只有 `206` 才是真的续传；源站忽略 Range
    返回 `200` 时必须从头写（`"wb"`），否则会把全量追加到残片后面 → 大小不符。
    """
    tmp = dst + ".part"
    want_size = int(want_size or 0)
    last = None
    for attempt in range(max(1, retries)):
        if stop is not None and stop():
            raise InterruptedError("已跳过")
        got = _size(tmp)
        if got < 0 or (want_size and got > want_size):
            got = 0
        if got == 0 and os.path.isfile(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        headers = {"User-Agent": UA, "Referer": "https://gitee.com/"}
        if got:
            headers["Range"] = f"bytes={got}-"
        req = urllib.request.Request(url, headers=headers)
        try:
            resp = urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code == 416:                      # 已经下全了
                resp = None
            else:
                last = e
                if e.code in (403, 429, 451):
                    time.sleep(min(6.0, 2.0 * (attempt + 1)))
                continue
        if resp is not None:
            status = getattr(resp, "status", 200)
            if status != 206:                      # 源站不认 Range：从头来
                got = 0
                mode = "wb"
            else:
                mode = "ab"
            with resp, open(tmp, mode) as f:
                while True:
                    if stop is not None and stop():
                        raise InterruptedError("已跳过")
                    blk = resp.read(CHUNK)
                    if not blk:
                        break
                    f.write(blk)
                    got += len(blk)
                    if on_bytes is not None:
                        on_bytes(got)
        if want_size and _size(tmp) != want_size:
            last = ValueError(f"大小不符 {_size(tmp)} != {want_size}")
            try:
                os.remove(tmp)
            except OSError:
                pass
            continue
        if want_sha:
            got_sha = _sha256(tmp, stop=stop)
            if got_sha.lower() != str(want_sha).lower():
                last = ValueError("sha256 校验失败")
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                continue
        os.replace(tmp, dst)
        return True
    raise (last or RuntimeError("下载失败"))


class VideoAssets:
    """后台校验 / 分片并发下载。主线程只读状态。"""

    def __init__(self, config, game=None):
        self.config = config
        self.game = game
        self.state = STATE_IDLE
        self.error = ""
        self.detail = ""          # 正在做什么（文件名 / 校验对象）
        self.total = 0            # 本次需要处理的字节总量（清单总和）
        self.done = 0             # 已就绪字节（校验通过 + 已下载）
        self.bytes_now = 0        # 当前文件已就绪字节
        self.file_size = 0        # 当前文件总字节
        self.files_left = 0       # 当前文件之后还剩几个文件待下载
        self.current = ""         # 当前文件名
        self.file_index = 0
        self.file_count = 0
        self.skipped = False      # 玩家点了「跳过」
        self.speed = 0.0          # 字节/秒（每 SPEED_EVERY 秒更新一次）
        self.conns = START_CONNS  # 当前目标并发连接数（AIMD 调）
        self.shard_count = 0      # 本次会话的分片任务总数
        self.auto = False
        self.downloader = "builtin"   # "builtin" / "aria2"（由 BootState 设置）

        self._thread = None
        self._stop = False
        self._q = queue.Queue()

        self._last_done = 0
        self._spd_win = 0.0
        self._spd_bytes = 0

        # 分片调度
        self._lock = threading.Lock()
        self._pending = []        # [(fi, si)]，表头取任务
        self._active = 0
        self._live = {}           # (fi, si) -> 在飞字节（含未落盘的）
        self._got = {}            # fi -> 本次会话已完成字节
        self._runs = []           # [(row, dst, shard_paths)]
        self._engine = None       # 外部下载器（aria2）接口，见 downloader.py
        self._done_event = threading.Event()
        self._base = 0            # 本次会话「开始下载」时已就绪的字节

        # AIMD
        self._aim_t = 0.0
        self._aim_last = 0
        self._aim_hist = 0.0

        self.reload_config(config)

    # ---------------------------------------------------------- 配置
    def reload_config(self, config):
        self.config = config
        cfg = config.get("video.json") or {}
        self.enabled = bool(cfg.get("enabled", True))
        self.manifest = cfg.get("manifest") or {}
        self.files = [dict(r) for r in (self.manifest.get("files") or [])
                      if r.get("name") and r.get("size")]
        self.base = str(self.manifest.get("base", "") or "")
        self.base_v1 = str(self.manifest.get("base_v1", "") or self.base)
        self.shard_size = int(self.manifest.get("shard", 0) or 0)
        self.dl_cfg = dict(self.manifest.get("downloader") or {})
        cap = int((cfg.get("download") or {}).get("max_conns", MAX_CONNS) or MAX_CONNS)
        self.max_conns = max(1, min(MAX_CONNS, cap))
        self.conns = max(1, min(START_CONNS, self.max_conns))

    @property
    def idle(self):
        return self.state in (STATE_IDLE, STATE_READY, STATE_ERROR)

    @property
    def busy(self):
        return self.state in (STATE_CHECK, STATE_DOWNLOAD)

    @property
    def progress(self):
        if self.total <= 0:
            return 0.0
        return max(0.0, min(1.0, self.done / self.total))

    @property
    def file_progress(self):
        """当前这一个文件的完成度（0~1），界面中间那块用。"""
        if self.file_size <= 0:
            return 0.0
        return max(0.0, min(1.0, self.bytes_now / self.file_size))

    # ---------------------------------------------------------- 本地检查
    def _shards_of(self, row):
        return row.get("shards") or []

    def missing(self):
        """清单里还缺（或大小不对）的文件 —— 只比大小，快；哈希校验走 `start(verify)`。"""
        out = []
        d = video_dir()
        for row in self.files:
            p = os.path.join(d, row["name"])
            if _size(p) != int(row.get("size", 0)):
                out.append(row)
                continue
            unzip = row.get("unzip")
            if unzip and not os.path.isfile(os.path.join(d, str(unzip))):
                out.append(row)          # zip 在但没解压过（上次解压失败）
        return out

    def complete(self):
        return bool(self.files) and not self.missing()

    # ---------------------------------------------------------- 入口
    def ensure_async(self):
        """进联机大厅时调用：缺什么补什么。已经全了 / 正在下就什么都不做。"""
        if not self.enabled or not self.base or not self.files:
            return False
        if self._thread is not None and self._thread.is_alive():
            return False
        if self.complete():
            self.state = STATE_READY
            return False
        return self.start()

    def start(self, verify=True):
        """启动后台任务。`verify=True` 时逐个文件核对 sha256（启动自检用）。

        返回是否真的起了一个线程。已在下 / 已在验时返回 False。
        """
        if not self.enabled or not self.base or not self.files:
            return False
        if self._thread is not None and self._thread.is_alive():
            return False
        self._stop = False
        self.skipped = False
        self.error = ""
        self.state = STATE_CHECK
        self.done = 0
        self.bytes_now = 0
        self.file_size = 0
        self.files_left = 0
        self.speed = 0.0
        self.conns = START_CONNS
        self.shard_count = 0
        self._base = 0
        self._last_done = 0
        self._spd_win = 0.0
        self._spd_bytes = 0
        self._aim_t = 0.0
        self._aim_last = 0
        self._aim_hist = 0.0
        with self._lock:
            self._pending = []
            self._active = 0
            self._live = {}
            self._got = {}
            self._runs = []
        self._done_event.clear()
        self.total = sum(int(r.get("size", 0)) for r in self.files)
        self.file_count = len(self.files)
        self.file_index = 0
        self.current = ""
        self._thread = threading.Thread(target=self._worker, args=(bool(verify),),
                                        name="video-dl", daemon=True)
        self._thread.start()
        return True

    def skip(self):
        """玩家点「跳过」：立刻停手，保留已完成分片与 `.part` 供下次续传。"""
        self.skipped = True
        self._stop = True
        if self._engine is not None:
            try:
                self._engine.stop()
            except Exception:
                pass
            self._engine = None
        if not self.busy:
            self.state = STATE_IDLE

    def tick(self, dt=0.0):
        """主线程每帧调用：搬队列、算速度、调并发。"""
        while True:
            try:
                kind, payload = self._q.get_nowait()
            except queue.Empty:
                break
            if kind == "state":
                self.state = payload
            elif kind == "detail":
                self.detail = str(payload)
            elif kind == "file":
                self.current, self.file_index, self.bytes_now, self.file_size = payload
            elif kind == "left":
                self.files_left = int(payload)
            elif kind == "done":
                self.done = int(payload)
            elif kind == "conns":
                self.conns = int(payload)
            elif kind == "error":
                self.state = STATE_ERROR
                self.error = str(payload)
                self.speed = 0.0
            elif kind == "log" and self.game is not None:
                try:
                    self.game.log.add("SYS", str(payload))
                except Exception:
                    pass
        if not (dt > 0 and self.state == STATE_DOWNLOAD):
            self._last_done = self.done
            self._spd_win = 0.0
            self._spd_bytes = 0
            return
        # 速度：攒够 SPEED_EVERY 秒才算一次，界面上的数字就不会每帧乱跳。
        # 窗口内取平均 + 和历史值五五开，既跟得上真实速度，也不会一个抖动就归零。
        self._spd_win += dt
        self._spd_bytes += max(0, self.done - self._last_done)
        self._last_done = self.done
        if self._spd_win >= SPEED_EVERY:
            inst = self._spd_bytes / self._spd_win
            self.speed = inst if self.speed <= 0 else self.speed * 0.5 + inst * 0.5
            self._spd_win = 0.0
            self._spd_bytes = 0
        self._aimd(dt)

    def _aimd(self, dt):
        """并发自适应：吞吐还在涨就加连接，贴住上限就退一档（省源站压力）。"""
        self._aim_t += dt
        if self._aim_t < GROW_EVERY:
            return
        cur = self.done
        rate = (cur - self._aim_last) / self._aim_t
        self._aim_t = 0.0
        self._aim_last = cur
        if self.progress > 0.85:          # 快完了，吞吐自然掉，别误判
            self._aim_hist = rate
            return
        if self._aim_hist <= 0:
            self._aim_hist = rate
            return
        ratio = rate / self._aim_hist if self._aim_hist > 1 else 1.0
        new = self.conns
        if ratio >= GROW_RATIO and self.conns < self.max_conns:
            new = min(self.max_conns, self.conns + 4)
        elif ratio < FLAT_RATIO and self.conns > MIN_CONNS:
            new = max(MIN_CONNS, self.conns - 2)
        self._aim_hist = rate if ratio >= FLAT_RATIO else rate * 2   # 退档后别立刻又加
        if new != self.conns:
            self.conns = new
            self._emit("log", f"下载并发调整为 {new}")

    def speed_text(self):
        s = self.speed
        if s <= 1:
            return "0 KB/s"
        if s < 1048576:
            return f"{s / 1024:.0f} KB/s"
        return f"{s / 1048576:.1f} MB/s"

    # ---------------------------------------------------------- 线程
    def _emit(self, kind, payload):
        self._q.put((kind, payload))

    def _worker(self, verify):
        try:
            todo = self._prepare(verify)
            if self._stop or not todo:
                if self._stop:
                    return
                self._emit("done", self.total)
                self.state = STATE_READY
                self._emit("state", STATE_READY)
                self._emit("detail", "资源完整")
                return
            self._download_files(todo)
        except InterruptedError:
            self._emit("state", STATE_IDLE)
        except Exception as e:                       # noqa: BLE001
            self._emit("error", f"{type(e).__name__}: {e}")
            self._emit("state", STATE_ERROR)

    def _prepare(self, verify):
        """逐个文件校验 → 返回还需要下载的行。

        整文件已在（大小对 + verify 时哈希对）→ 直接计入完成；
        否则扫它的分片，能用的字节先计入进度（断点续传的"已完成部分"）。
        """
        d = video_dir()
        try:
            os.makedirs(d, exist_ok=True)
        except OSError:
            pass
        todo = []
        done = 0
        self.total = sum(int(r.get("size", 0)) for r in self.files)
        self.files_left = 0
        self._emit("state", STATE_CHECK)
        for i, row in enumerate(self.files):
            if self._stop:
                return []
            name = row["name"]
            want = int(row.get("size", 0))
            self.current = name
            self.file_size = want
            self._emit("file", (name, i, 0, want))
            self._emit("detail", f"校验 {name}")
            path = os.path.join(d, name)
            ok = False
            if _size(path) == want:
                unzip = row.get("unzip")
                if unzip and not os.path.isfile(os.path.join(d, str(unzip))):
                    ok = False           # zip 完好但没解压 → 重来一次（快，命中缓存）
                elif not verify:
                    ok = True
                else:
                    base = done
                    try:
                        got = _sha256(
                            path,
                            on_bytes=lambda n, b=base, nm=name: self._progress(n, b, nm),
                            stop=lambda: self._stop)
                    except InterruptedError:
                        return []
                    if got.lower() == str(row.get("sha256", "")).lower() \
                            or not row.get("sha256"):
                        ok = True
                    else:
                        self._emit("log", f"{name} 校验失败（哈希不符），将重新下载")
                        try:
                            os.remove(path)
                        except OSError:
                            pass
            if ok:
                done += want
                self._emit("done", done)
                continue
            # 已有分片：按大小算进度（哈希在下载完那一刻已校验过）
            have = 0
            if self._shards_of(row):
                for s in self._shards_of(row):
                    p = os.path.join(d, s["name"])
                    if _size(p) == int(s["size"]):
                        have += int(s["size"])
            if have:
                self._emit("log", f"{name} 找到已完成分片 {_mb(have)}，继续续传")
            done += have
            self._emit("done", done)
            todo.append(row)
        self.done = done
        self._emit("done", done)
        return todo

    def _progress(self, n, base, name):
        """校验过程中累计已就绪字节（base = 前面文件的总和）。"""
        self.done = base + n
        self.bytes_now = n
        self._emit("done", self.done)

    # ---- 分片调度 --------------------------------------------------
    def _plan(self, todo):
        """建分片任务队列 + 每个文件的拼装计划。"""
        d = video_dir()
        runs = []
        pending = []
        base = self.done
        for row in todo:
            name = row["name"]
            shards = self._shards_of(row)
            dst = os.path.join(d, name)
            fi = self.files.index(row)
            if not shards:                  # 清单没有分片（旧 v1 兜底）：整文件单任务
                runs.append((row, dst, []))
                pending.append((fi, -1))
                continue
            paths = []
            for s in shards:
                si = int(s["i"])
                p = os.path.join(d, s["name"])
                paths.append(p)
                if _size(p) != int(s["size"]):
                    pending.append((fi, si))
            runs.append((row, dst, paths))
        self.shard_count = len(pending)
        with self._lock:
            self._pending = pending
            self._runs = runs
            # 已有分片的字节已经算进 base（_prepare 里计入 done），这里必须归零，
            # 否则进度条会把同一批字节算两遍。
            self._got = {self.files.index(r): 0 for r in todo}
            self._live = {}
        return base

    def _download_files(self, todo):
        d = video_dir()
        self._emit("state", STATE_DOWNLOAD)
        self.auto = True
        base = self._plan(todo)
        self._base = base
        left = len(todo)
        for i, row in enumerate(todo):
            fi = self.files.index(row)
            self.current = row["name"]
            self.file_size = int(row["size"])
            self.files_left = left - i - 1
            self._emit("file", (row["name"], fi, 0, int(row["size"])))
            self._emit("left", self.files_left)
        self._emit("detail", "正在下载缺失资源")

        engine = self._engine
        if engine is not None and getattr(engine, "available", lambda: False)():
            if engine.run(self, todo):          # aria2 接管成功就等它下完
                self._finish(todo)
                return
            self._emit("log", "外部下载器失败，回退内置分片下载")

        self._run_pool()
        if self._stop:
            raise InterruptedError()
        self._finish(todo)

    def _run_pool(self):
        """起 N 个 worker，靠 `_claim()` 做并发闸门（AIMD 直接改闸门值）。"""
        workers = []
        for _ in range(self.max_conns):
            t = threading.Thread(target=self._spin, daemon=True)
            t.start()
            workers.append(t)
        while not self._done_event.is_set():
            if self._stop:
                break
            self._done_event.wait(0.1)
            with self._lock:
                empty = not self._pending
            if empty and all(not t.is_alive() for t in workers):
                self._done_event.set()
        for t in workers:
            t.join(timeout=2.0)

    def _claim(self):
        """取一个任务；当前在飞数已达上限就返回 None（调用方稍后再来）。"""
        with self._lock:
            if not self._pending:
                return None
            if self._active >= self.conns:
                return None
            self._active += 1
            return self._pending.pop(0)

    def _release(self):
        with self._lock:
            self._active = max(0, self._active - 1)

    def _spin(self):
        idle_rounds = 0
        while not self._stop:
            task = self._claim()
            if task is None:
                with self._lock:
                    left = len(self._pending)
                if left == 0:
                    return                      # 队列空了，这条 worker 退休
                idle_rounds += 1
                if idle_rounds > 40 and left == 0:
                    return
                time.sleep(0.05)
                continue
            idle_rounds = 0
            try:
                self._do_task(task)
            except InterruptedError:
                return
            except Exception as e:              # noqa: BLE001
                self._emit("error", f"{type(e).__name__}: {e}")
                self._stop = True
                return
            finally:
                self._release()

    def _do_task(self, task):
        fi, si = task
        row = self.files[fi]
        d = video_dir()
        shards = self._shards_of(row)
        if si < 0:                              # 旧清单：整文件直下
            name, want, sha = row["name"], int(row["size"]), row.get("sha256", "")
            url = self._url(row)
            dst = os.path.join(d, name)
        else:
            s = shards[si]
            name, want, sha = s["name"], int(s["size"]), s.get("sha256", "")
            url = self._url(s)
            dst = os.path.join(d, name)
        key = (fi, si)                          # 同一文件可能有多片在飞，必须分 key

        def on_bytes(n, k=key):
            with self._lock:
                self._live[k] = n
            self._bump(fi)

        try:
            download_one(url, dst, want, sha, stop=lambda: self._stop, on_bytes=on_bytes)
        finally:
            with self._lock:
                self._live.pop(key, None)
        with self._lock:
            self._got[fi] = self._got.get(fi, 0) + want
        self._bump(fi)

    def _bump(self, fi):
        """重算整体 done 与本文件字节，推给界面。"""
        with self._lock:
            live_all = sum(self._live.values())
            live_fi = sum(v for (f, _s), v in self._live.items() if f == fi)
            total_done = self._base + sum(self._got.values()) + live_all
            got_fi = self._got.get(fi, 0)
        self.done = min(self.total, total_done) if self.total else total_done
        self._emit("done", self.done)
        if fi == self.file_index:
            self.bytes_now = got_fi + live_fi
            self._emit("file", (self.current, fi, self.bytes_now, self.file_size))

    # ---- 拼装 ------------------------------------------------------
    def _finish(self, todo):
        d = video_dir()
        for row in todo:
            if self._stop:
                raise InterruptedError()
            dst = os.path.join(d, row["name"])
            want = int(row["size"])
            if _size(dst) != want:              # aria2 已经落成整文件时跳过
                self._emit("detail", f"拼装 {row['name']}")
                self._assemble(row, dst, d)
            unzip = row.get("unzip")
            if unzip and not os.path.isfile(os.path.join(d, str(unzip))):
                self._unzip_into(dst, d, str(unzip))
        self.done = self.total
        self.state = STATE_READY
        self._emit("state", STATE_READY)
        self._emit("detail", "资源完整")
        self._emit("log", "资源下载完成")

    def _assemble(self, row, dst, d):
        """按序拼接分片 → 整文件 sha256 校验 → 原子替换 → 删分片。"""
        shards = self._shards_of(row)
        want = int(row["size"])
        tmp = dst + ".part"
        if not shards:                          # 旧清单：直接下整文件
            download_one(self._url(row), dst, want, row.get("sha256", ""),
                         stop=lambda: self._stop,
                         on_bytes=lambda n: self._progress(n, self.done, row["name"]))
            return
        with open(tmp, "wb") as out:
            for s in shards:
                p = os.path.join(d, s["name"])
                if _size(p) != int(s["size"]):
                    raise ValueError(f"{s['name']} 缺失，无法拼装")
                with open(p, "rb") as f:
                    for blk in iter(lambda: f.read(1 << 20), b""):
                        out.write(blk)
        if _size(tmp) != want:
            raise ValueError(f"{row['name']} 拼装后大小不符 {_size(tmp)} != {want}")
        want_sha = str(row.get("sha256", "") or "")
        if want_sha and _sha256(tmp).lower() != want_sha.lower():
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise ValueError(f"{row['name']} 拼装后 sha256 校验失败（请重试）")
        os.replace(tmp, dst)
        for s in shards:                        # 分片用完就删，别占着磁盘
            try:
                os.remove(os.path.join(d, s["name"]))
            except OSError:
                pass

    @staticmethod
    def _unzip_into(zip_path, out_dir, member_name):
        """把 zip 里指定的那个文件解出来（解码器：ffmpeg.zip → ffmpeg.exe）。"""
        import zipfile
        with zipfile.ZipFile(zip_path) as z:
            target = None
            for info in z.infolist():
                if os.path.basename(info.filename).lower() == member_name.lower():
                    target = info
                    break
            if target is None:
                raise ValueError(f"{os.path.basename(zip_path)} 里没有 {member_name}")
            tmp = os.path.join(out_dir, member_name + ".part")
            with z.open(target) as src, open(tmp, "wb") as dst:
                while True:
                    blk = src.read(1 << 20)
                    if not blk:
                        break
                    dst.write(blk)
            os.replace(tmp, os.path.join(out_dir, member_name))

    # ---------------------------------------------------------- URL
    def _url(self, obj):
        name = urllib.parse.quote(str(obj["name"]))
        base = self.base
        if not base.endswith("/"):
            base += "/"
        return base + name

    def url_v1(self, name):
        base = self.base_v1 or self.base
        if not base.endswith("/"):
            base += "/"
        return base + urllib.parse.quote(str(name))

    def pending_shards(self):
        """供 aria2 用的待下分片列表（URL + 落盘名）。"""
        with self._lock:
            tasks = list(self._pending)
        out = []
        d = video_dir()
        for fi, si in tasks:
            row = self.files[fi]
            shards = self._shards_of(row)
            s = shards[si] if si >= 0 else row
            out.append({"url": self._url(s), "name": s["name"],
                        "size": int(s["size"]),
                        "path": os.path.join(d, s["name"])})
        return out

    def set_engine(self, engine):
        self._engine = engine

    # ---------------------------------------------------------- 文案
    def status_text(self):
        st = self.state
        if st == STATE_CHECK:
            return "正在校验本地资源…"
        if st == STATE_DOWNLOAD:
            name = "aria2" if self.downloader == "aria2" else "分片并发"
            return f"正在下载 {int(self.progress * 100)}%（{name} · {self.conns} 连接）"
        if st == STATE_READY:
            return "资源完整"
        if st == STATE_ERROR:
            return self.error or "下载失败"
        return "未检查"

    def size_text(self):
        return f"{_mb(self.done)} / {_mb(self.total)}"

    def file_size_text(self):
        """当前文件自己的「已下 / 总量」，与整体 size_text 区分开。"""
        return f"{_mb(self.bytes_now)} / {_mb(self.file_size)}"

    def shutdown(self):
        self._stop = True
        if self._engine is not None:
            try:
                self._engine.stop()
            except Exception:
                pass
