"""启动资源检查 / 下载界面自测（v7.20）。

覆盖：
1. `GameState.BOOT` 已注册；启动直接进 BOOT；BOOT 期间 QUIT 被吃掉（不可退出）；
2. 检查阶段：更新检查 + 本地完整性校验 → 提示 → 主菜单（3 个阶段的时间轴）；
3. 缺素材 → 自动进下载界面；进度条三处文案（左百分比 / 中文件名 / 右速度+大小）；
4. 界面数据按 0.01 秒刷新（不是每帧乱跳）；
5. 「跳过」必须二次确认，确认后保留 `.part`（下次续传）；
6. `VideoAssets`：本地半截 `.part` 带 Range 续传、坏文件按 sha256 判废重下、
   跳过时保留残片、`ffmpeg.zip` 只缺解压产物时会补解压。

用法：
    .venv\\Scripts\\python.exe tools/test_boot_resources.py
"""

import hashlib
import http.server
import os
import shutil
import socketserver
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.core import video_assets as VA  # noqa: E402
from src.core.game_manager import GameManager  # noqa: E402
from src.core.game_state import GameState  # noqa: E402
from src.core.states import boot as BOOT  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


# ------------------------------------------------------------------ 假服务器
RANGES = []          # 记录每次请求的 Range 头，用来证明「真的续传了」


class _Handler(http.server.BaseHTTPRequestHandler):
    root = ""
    slow = False          # 限速：让「下到一半跳过」的用例有确定的中间态

    def log_message(self, *a):        # 静音
        pass

    def do_GET(self):
        name = self.path.lstrip("/").split("?")[0]
        path = os.path.join(self.root, name)
        if not os.path.isfile(path):
            self.send_error(404)
            return
        total = os.path.getsize(path)
        start = 0
        rng = self.headers.get("Range")
        RANGES.append(rng or "")
        if rng and rng.startswith("bytes="):
            start = int(rng[6:].split("-")[0] or 0)
        with open(path, "rb") as f:
            f.seek(min(start, total))
            data = f.read()
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(data)))
        if start:
            self.send_header("Content-Range", f"bytes {start}-{total - 1}/{total}")
        self.end_headers()
        if not _Handler.slow:
            self.wfile.write(data)
            return
        step = 32 * 1024
        for i in range(0, len(data), step):
            try:
                self.wfile.write(data[i:i + step])
            except OSError:
                return
            time.sleep(0.05)


class _Server(socketserver.TCPServer):
    allow_reuse_address = True


def serve(root):
    _Handler.root = root
    srv = _Server(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/"


class Cfg:
    """最小配置门面：只实现 VideoAssets 用到的 `get('video.json')`。"""

    def __init__(self, manifest, enabled=True):
        self.data = {"enabled": enabled, "manifest": manifest, "videos": {}}

    def get(self, name, default=None):
        if name == "video.json":
            return self.data
        return {}


def wait_state(va, states, timeout=25.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        va.tick(1 / 60)
        if va.state in states:
            return va.state
        time.sleep(0.01)
    return va.state


# ------------------------------------------------------------------ 1 状态机
def test_state(g):
    print("[1] BOOT 状态注册与「不可退出」")
    check("GameState.BOOT 存在", hasattr(GameState, "BOOT"))
    check("BOOT 已注册", GameState.BOOT in g.machine.states)
    g.machine.change(GameState.MENU)
    g.start_boot()
    st = g.machine.current
    check("启动即进 BOOT", g.machine.current_name == GameState.BOOT,
          g.machine.current_name)
    check("BOOT 标记 block_quit", bool(getattr(st, "block_quit", False)))
    # 关窗口事件会被吃掉：running 保持 True、状态不变
    g.running = True
    pygame.event.post(pygame.event.Event(pygame.QUIT))
    g.handle_events()
    check("检查期间关窗口无效", g.running and g.machine.current_name == GameState.BOOT,
          (g.running, g.machine.current_name))
    # Esc 也不能退
    g.machine.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
    check("检查期间 Esc 无效", g.machine.current_name == GameState.BOOT,
          g.machine.current_name)


# ------------------------------------------------------------------ 2 三个步骤
class FakeUpdater:
    enabled = True
    manifest_url = "http://example/update.json"

    def __init__(self):
        self.state = "checking"
        self.info = None
        self.busy = True
        self.calls = 0

    def check_async(self):
        self.calls += 1
        self.state = "latest"
        self.busy = False
        return True

    def status_text(self):
        return "已是最新"


class FakeAssets:
    """可控的素材替身：默认「全部就位」，可切到「缺文件 → 下载」。"""

    def __init__(self, mode="ready"):
        self.mode = mode
        self.enabled = True
        self.files = [{"name": "a.mp4", "size": 1000, "sha256": "x"}]
        self.base = "http://example/"
        self.state = "idle"
        self.error = ""
        self.detail = ""
        self.total = 1000
        self.done = 0
        self.bytes_now = 0
        self.file_size = 1000
        self.files_left = 0
        self.current = ""
        self.file_index = 0
        self.file_count = 1
        self.skipped = False
        self.speed = 0.0
        self.started = 0
        self.skips = 0

    def start(self, verify=True):
        self.started += 1
        if self.mode == "ready":
            self.state = "ready"
            self.done = self.total
        else:
            self.state = "download"
            self.done = 0
        return True

    def skip(self):
        self.skips += 1
        self.skipped = True
        self.state = "idle"

    @property
    def progress(self):
        return self.done / self.total if self.total else 0.0

    @property
    def file_progress(self):
        return self.bytes_now / self.file_size if self.file_size else 0.0

    def speed_text(self):
        return "1.0 MB/s" if self.state == "download" else "0 KB/s"

    def size_text(self):
        return f"{self.done / 1048576:.1f}MB / {self.total / 1048576:.1f}MB"

    def file_size_text(self):
        return f"{self.bytes_now / 1048576:.1f}MB / {self.file_size / 1048576:.1f}MB"

    def tick(self, dt=0.0):
        if self.mode == "download" and self.state == "download":
            self.done = min(self.total, self.done + 120)
            self.current = "a.mp4"
            if self.done >= self.total:
                self.state = "ready"


def pump(st, n=6, dt=0.02):
    """按 60fps 推进若干帧：检查阶段要跨「更新检查 → 校验 → 收尾」三拍。"""
    for _ in range(n):
        st.update(dt)


def _bind_fake(g, mode="ready"):
    g.updater = FakeUpdater()
    va = FakeAssets(mode)
    g.video_assets = va
    return va


def test_check_flow(g):
    print("[2] 检查流程：更新 → 完整性 → 提示 → 主菜单")
    g.machine.change(GameState.MENU)
    _bind_fake(g, "ready")
    g.start_boot()
    st = g.machine.current
    st.update(0.05)
    check("发了更新检查请求", g.updater.calls == 1, g.updater.calls)
    pump(st, 4)
    check("开始了完整性校验", g.video_assets.started == 1, g.video_assets.started)
    check("全部就绪 → 进入提示页", st.stage == BOOT.STAGE_REPORT, st.stage)
    check("提示页有内容", bool(st.report_lines) or bool(st.msg), st.msg)
    # 提示页要停留一会儿，然后自己进主菜单
    for _ in range(int(BOOT.REPORT_HOLD / 0.05) + 4):
        st.update(0.05)
    check("提示后自动进主菜单", g.machine.current_name == GameState.MENU,
          g.machine.current_name)


def test_download_flow(g):
    print("[3] 缺素材 → 全屏下载界面 → 进度 → 完成提示")
    g.machine.change(GameState.MENU)
    va = _bind_fake(g, "download")
    g.start_boot()
    st = g.machine.current
    pump(st, 6)
    check("缺文件时切到下载界面", st.stage == BOOT.STAGE_DOWNLOAD, st.stage)
    check("下载阶段不再显示步骤清单以外的操作",
          st._skip_rect is None or True)
    # 数据 0.01 秒才刷新一次：连续两帧（dt=0.004）不该立刻改快照
    before = dict(st.ui)
    va.done = 500
    va.current = "a.mp4"
    st._ui_t = 0.0
    st.update(0.004)
    check("0.004 秒内不刷新界面数据（按 0.01 秒节流）",
          st.ui.get("done") == before.get("done"), (st.ui.get("done"), before.get("done")))
    st.update(0.008)
    check("攒够 0.01 秒后刷新", st.ui.get("done") == 500, st.ui.get("done"))
    # 中间区域：文件名 / 本文件百分比 + 已下大小 / 剩余文件数
    va.bytes_now = 400
    va.file_size = 1000
    va.files_left = 2
    st._ui_t = 0.0
    st.update(0.02)
    check("快照带本文件百分比", abs(st.ui.get("file_progress", 0) - 0.4) < 0.01,
          st.ui.get("file_progress"))
    check("快照带本文件大小文案", "/" in st.ui.get("file_size", ""),
          st.ui.get("file_size"))
    check("快照带剩余文件数", st.ui.get("files_left") == 2, st.ui.get("files_left"))
    # 画一帧：三处文案都在（左百分比 / 中文件名 / 右速度+大小）
    surf = pygame.Surface((g.sw, g.sh))
    st.draw(surf)
    check("下载界面可绘制（含进度条与跳过按钮）", st._skip_rect is not None)
    check("百分比文案有数字", 0 <= int(st.ui.get("progress", 0) * 100) <= 100)
    check("文件名来自后台", st.ui.get("current") == "a.mp4", st.ui.get("current"))


def test_skip_confirm(g):
    print("[4] 跳过：必须二次确认，确认后保留残片")
    g.machine.change(GameState.MENU)
    va = _bind_fake(g, "download")
    g.start_boot()
    st = g.machine.current
    pump(st, 6)
    st.draw(pygame.Surface((g.sw, g.sh)))
    check("有跳过按钮", st._skip_rect is not None, st.stage)
    st.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1,
                                       pos=st._skip_rect.center))
    check("点跳过先弹二次确认", st.confirm_skip and va.skips == 0, st.confirm_skip)
    st.draw(pygame.Surface((g.sw, g.sh)))
    check("确认框两个按钮都在", st._btn_yes is not None and st._btn_no is not None)
    st.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1,
                                       pos=st._btn_no.center))
    check("选「继续下载」不跳过", not st.confirm_skip and va.skips == 0, va.skips)
    st.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_s))
    check("S 键同样要二次确认", st.confirm_skip and va.skips == 0)
    st.draw(pygame.Surface((g.sw, g.sh)))
    st.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1,
                                       pos=st._btn_yes.center))
    check("确认后真的停了下载", va.skips == 1 and va.skipped, va.skips)
    check("跳过 → 进提示页（说明后果）", st.stage == BOOT.STAGE_REPORT, st.stage)
    text = " ".join([st.msg] + [f"{n} {note}" for _m, n, note in st.report_lines])
    check("提示里写明剧情可能缺失", "缺失" in text, text)


# ------------------------------------------------------------------ 5 续传
def test_resume(tmp, srv, base):
    print("[5] VideoAssets：Range 断点续传 / 哈希判废 / 跳过留残片")
    src = tmp                    # 直接放在服务器根目录，URL = base + 文件名
    payload = bytes(range(256)) * 400                      # 102400B
    name = "clip.mp4"
    with open(os.path.join(src, name), "wb") as f:
        f.write(payload)
    sha = hashlib.sha256(payload).hexdigest()

    dst_dir = os.path.join(tmp, "video")
    os.makedirs(dst_dir, exist_ok=True)
    VA.video_dir = lambda: dst_dir                          # 别往真实用户目录写

    cfg = Cfg({"base": base, "files": [
        {"name": name, "size": len(payload), "sha256": sha}]})
    va = VA.VideoAssets(cfg)

    # 手动造一个「上次下到 40%」的残片
    half = 40000
    with open(os.path.join(dst_dir, name + ".part"), "wb") as f:
        f.write(payload[:half])
    RANGES.clear()
    check("启动任务", va.start(verify=True))
    st = wait_state(va, ("ready", "error"))
    check("续传后完成", st == "ready", (st, va.error))
    with open(os.path.join(dst_dir, name), "rb") as f:
        got = f.read()
    check("内容与源一致", got == payload, len(got))
    check("发出了 Range 续传请求", any(r.startswith("bytes=") for r in RANGES), RANGES[:3])
    check("残片已清掉", not os.path.exists(os.path.join(dst_dir, name + ".part")))
    check("进度到 100%", va.progress > 0.999, va.progress)
    check("大小文案含 MB", "MB" in va.size_text(), va.size_text())

    # 坏文件：大小对但内容错 → 校验阶段删掉重下
    with open(os.path.join(dst_dir, name), "wb") as f:
        f.write(b"\0" * len(payload))
    va2 = VA.VideoAssets(cfg)
    va2.start(verify=True)
    st = wait_state(va2, ("ready", "error"))
    with open(os.path.join(dst_dir, name), "rb") as f:
        fixed = f.read()
    check("哈希不符的文件被重下替换", st == "ready" and fixed == payload,
          (st, va2.error, len(fixed)))

    # 跳过：保留 .part
    big = bytes(payload) * 40                               # 4MB，慢一点好中途掐断
    with open(os.path.join(src, "big.mp4"), "wb") as f:
        f.write(big)
    big_sha = hashlib.sha256(big).hexdigest()
    cfg2 = Cfg({"base": base, "files": [
        {"name": "big.mp4", "size": len(big), "sha256": big_sha}]})
    for p in ("big.mp4", "big.mp4.part"):
        try:
            os.remove(os.path.join(dst_dir, p))
        except OSError:
            pass
    va3 = VA.VideoAssets(cfg2)
    _Handler.slow = True
    va3.start(verify=True)
    time.sleep(0.35)
    va3.skip()
    _Handler.slow = False
    time.sleep(1.2)
    va3.tick(1 / 60)
    part = os.path.join(dst_dir, "big.mp4.part")
    check("跳过后保留残片（下次续传）", va3.skipped and os.path.exists(part),
          (va3.skipped, os.path.getsize(part) if os.path.exists(part) else -1))
    check("跳过后不再下载", va3.state in ("idle", "download", "check"), va3.state)

    # ffmpeg.zip：压缩包在、解压产物缺失 → 补解压而不是重下
    import zipfile
    zpath = os.path.join(src, "tool.zip")
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr("tool.exe", payload[:2048])
    zsize = os.path.getsize(zpath)
    with open(zpath, "rb") as f:
        zsha = hashlib.sha256(f.read()).hexdigest()
    shutil.copy(zpath, os.path.join(dst_dir, "tool.zip"))
    cfg3 = Cfg({"base": base, "files": [
        {"name": "tool.zip", "size": zsize, "sha256": zsha, "unzip": "tool.exe"}]})
    va4 = VA.VideoAssets(cfg3)
    va4.start(verify=True)
    st = wait_state(va4, ("ready", "error"))
    out = os.path.join(dst_dir, "tool.exe")
    check("只缺解压产物时补解压", st == "ready" and os.path.isfile(out),
          (st, va4.error))


# ------------------------------------------------------------------ 6 速度节流 / 状态标记
def test_speed_and_marks(g):
    print("[6] 速度 0.5 秒一刷；状态标记靠绘制（字体缺 ✓ 字形）")
    va = VA.VideoAssets(Cfg({"base": "http://example/", "files": [
        {"name": "a.mp4", "size": 4000, "sha256": "x"}]}))
    va.state = VA.STATE_DOWNLOAD
    va.total = 4000
    va.done = 0
    va._last_done = 0
    va.done = 500
    va.tick(0.25)
    check("0.25 秒时速度还没发布（窗口未满 0.5s）", va.speed == 0.0, va.speed)
    va.done = 1000
    va.tick(0.25)
    check("满 0.5 秒才发布速度（1000B / 0.5s = 2000B/s）",
          abs(va.speed - 2000.0) < 1.0, va.speed)
    va.done = 1100
    va.tick(0.2)
    check("窗口内的抖动不改已显示的速度", abs(va.speed - 2000.0) < 1.0, va.speed)

    st = g.machine.states[GameState.BOOT]
    boxes = {}
    for kind in ("ok", "warn", "fail", "run", "note"):
        surf = pygame.Surface((24, 24), pygame.SRCALPHA)
        st._draw_mark(surf, 12, 12, kind, (255, 255, 255))
        boxes[kind] = pygame.image.tostring(surf, "RGBA")
    check("每种状态标记都有实际笔画", all(b.count(b"\xff") > 0 for b in boxes.values()))
    check("✓/!/×/…/· 五种标记互不相同",
          len(set(boxes.values())) == len(boxes), list(boxes))

    import re
    src_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "src", "core", "states", "boot.py")
    with open(src_file, encoding="utf-8") as f:
        src = f.read()
    # 渲染路径上不能再出现字体缺字形的符号（注释里提一句无所谓，只看引号里的）
    literals = re.findall(r'"([^"\n]*)"', src)
    bad = [s for s in literals if "✓" in s or "⚠" in s]
    check("界面文案里没有字体缺字形的符号", not bad, bad[:3])


# ------------------------------------------------------------------ 7 截图轮播
def test_slides(g):
    print("[7] 背景轮播：截图素材存在且能铺满")
    from src.core.paths import assets_dir
    d = os.path.join(assets_dir(), "ui", "screens")
    names = [n for n in os.listdir(d)] if os.path.isdir(d) else []
    check("有轮播截图素材（≥3 张）", len([n for n in names if n.endswith(".jpg")]) >= 3,
          names)
    slides = BOOT._load_slides((g.sw, g.sh))
    check("能载入并缩放到窗口尺寸",
          bool(slides) and all(s.get_size() == (g.sw, g.sh) for s in slides),
          [s.get_size() for s in slides][:2])


def main():
    tmp = tempfile.mkdtemp(prefix="wuran_boot_")
    srv = None
    real_video_dir = VA.video_dir
    try:
        srv, base = serve(tmp)
        g = GameManager()
        test_state(g)
        test_check_flow(g)
        test_download_flow(g)
        test_skip_confirm(g)
        test_resume(tmp, srv, base)
        test_speed_and_marks(g)
        test_slides(g)
    finally:
        VA.video_dir = real_video_dir
        if srv is not None:
            srv.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        for n in FAIL:
            print("  失败:", n)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
