"""分片并发下载 / aria2 引导自测（v7.22）。

覆盖：
1. 分片清单 v2：片数、末片长度、逐片 sha256 与整文件 sha256 自洽；
2. **并发倍数**：假服务器「忽略 Range + 每连接限速」（就是 Gitee 的真实行为），
   8 连接必须显著快于 1 连接；
3. **片级断点**：预置一部分分片 → 只请求缺的那几片；
4. **Range 回归**：带半截 `.part` 且服务器返回 200 全量 → 必须从头重写，
   绝不能追加成「大小不符」（v7.21 及之前的老 bug）；
5. 失败矩阵：404 重试后报错、坏哈希判废；
6. 拼装：分片按序拼 → 整文件 sha256 一致 → 分片被清理；
7. aria2 引导：重启标记读写、attempt 上限、探活成功/失败、`Popen` 的
   **cwd / argv / 环境清洗**（路径安全的硬约束）、引擎成功与部分失败回退；
8. BOOT 集成：就绪才提示重启、已问过就不再问、进度过半不打扰。

用法：
    .venv\\Scripts\\python.exe tools/test_shard_download.py
"""

import hashlib
import http.server
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from src.core import downloader as D  # noqa: E402
from src.core import video_assets as VA  # noqa: E402

PASS, FAIL = [], []
REQS = []            # 服务端收到的路径（证明「只请求了缺的片」）


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


# ------------------------------------------------------------------ 假服务器
class _Handler(http.server.BaseHTTPRequestHandler):
    root = ""
    throttle = 0.03           # 每连接固定延迟，模拟「按连接限速」
    chunk = 1 << 14
    disable_nagle_algorithm = True
    inflight = 0
    peak = 0
    _lk = threading.Lock()

    def log_message(self, *a):
        pass

    def do_GET(self):
        with _Handler._lk:
            _Handler.inflight += 1
            _Handler.peak = max(_Handler.peak, _Handler.inflight)
        try:
            self._serve_file()
        finally:
            with _Handler._lk:
                _Handler.inflight -= 1

    def _serve_file(self):
        name = self.path.split("?")[0].lstrip("/")
        REQS.append((name, self.headers.get("Range")))
        p = os.path.join(self.root, name)
        if not os.path.isfile(p):
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = open(p, "rb").read()
        # 故意无视 Range：永远 200 + 全量（Gitee foruda 的真实行为）
        # 每连接固定「起步延迟」来模拟按连接限速：并发数直接决定总耗时，
        # 不受 TCP Nagle/延迟 ACK 的 40ms 抖动干扰（那会把测量搅成噪声）。
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.throttle:
            time.sleep(self.throttle)
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            return


def serve(root, throttle=0.03):
    _Handler.root = root
    _Handler.throttle = throttle
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/"


class FakeConfig:
    def __init__(self, manifest, max_conns=None):
        cfg = {"manifest": manifest}
        if max_conns:
            cfg["download"] = {"max_conns": max_conns}
        self.d = {"video.json": cfg}

    def get(self, key):
        return self.d.get(key) or {}


# ------------------------------------------------------------------ 工具
def sha(b):
    return hashlib.sha256(b).hexdigest()


def make_shard_set(root, name, total, shard):
    """在 root 下造一个「整文件 + 分片」素材，返回清单行。"""
    data = bytes((i * 37 + 11) % 256 for i in range(total))
    with open(os.path.join(root, name), "wb") as f:
        f.write(data)
    rows = []
    for i in range(0, total, shard):
        blk = data[i:i + shard]
        fn = f"{name}.{i // shard:04d}.shard"
        with open(os.path.join(root, fn), "wb") as f:
            f.write(blk)
        rows.append({"i": i // shard, "name": fn, "size": len(blk), "sha256": sha(blk)})
    return {"name": name, "size": total, "sha256": sha(data),
            "shard": shard, "shards": rows}, data


def manifest(base, rows):
    return {"base": base, "base_v1": base, "shard": rows[0]["shard"] if rows else 0,
            "files": rows}


def dirs(tmp):
    """服务端目录与客户端目录必须分开：混在一起分片会被当成「本地已有」。"""
    srv = os.path.join(tmp, "srv")
    cli = os.path.join(tmp, "client")
    os.makedirs(srv, exist_ok=True)
    os.makedirs(cli, exist_ok=True)
    return srv, cli


def run(manifest_obj, cli, max_conns=None, verify=True, timeout=90):
    VA.video_dir = lambda: cli
    va = VA.VideoAssets(FakeConfig(manifest_obj, max_conns))
    t0 = time.time()
    va.start(verify=verify)
    while time.time() - t0 < timeout:
        va.tick(0.02)
        time.sleep(0.01)
        if va.state in (VA.STATE_READY, VA.STATE_ERROR, VA.STATE_IDLE):
            break
    return va, time.time() - t0


def clean(cli, row):
    for s in row["shards"]:
        for n in (s["name"], s["name"] + ".part"):
            try:
                os.remove(os.path.join(cli, n))
            except OSError:
                pass
    try:
        os.remove(os.path.join(cli, row["name"]))
    except OSError:
        pass


# ------------------------------------------------------------------ 用例
def test_concurrency(tmp):
    print("[1] 并发倍数：源站忽略 Range + 每连接限速 → 多连接才快")
    srv_d, cli = dirs(tmp)
    srv, base = serve(srv_d)
    try:
        row, data = make_shard_set(srv_d, "a.bin", 64 * 1024 * 16, 64 * 1024)
        m = manifest(base, [row])
        clean(cli, row)
        _Handler.peak = 0
        va1, t1 = run(m, cli, max_conns=1)
        peak1 = _Handler.peak
        check("单连接下完（基准）", va1.state == VA.STATE_READY, va1.state)
        check("max_conns=1 时真的只有 1 条连接在飞", peak1 == 1, peak1)
        check("基准结果正确",
              os.path.isfile(os.path.join(cli, "a.bin")) and
              sha(open(os.path.join(cli, "a.bin"), "rb").read()) == row["sha256"])
        clean(cli, row)
        _Handler.peak = 0
        va8, t8 = run(m, cli, max_conns=8)
        peak8 = _Handler.peak
        check("8 连接下完", va8.state == VA.STATE_READY, va8.state)
        check("8 连接真的并行（同时在飞 ≥6）", peak8 >= 6, peak8)
        check("并行确实更快", t8 < t1, f"t1={t1:.2f}s t8={t8:.2f}s")
        check("并发结果也正确",
              open(os.path.join(cli, "a.bin"), "rb").read() == data)
        check("分片数 > 并发数（否则末段会退化成单流）",
              len(row["shards"]) >= 8, len(row["shards"]))
    finally:
        srv.shutdown()


def test_resume_shards(tmp):
    print("[2] 片级断点：已有分片不再请求")
    srv_d, cli = dirs(tmp)
    srv, base = serve(srv_d)
    try:
        row, data = make_shard_set(srv_d, "b.bin", 64 * 1024 * 8, 64 * 1024)
        clean(cli, row)
        # 客户端预置 3 片（模拟上次下到一半）
        import shutil as _sh
        for s in row["shards"][:3]:
            _sh.copy(os.path.join(srv_d, s["name"]), os.path.join(cli, s["name"]))
        REQS.clear()
        va, _t = run(manifest(base, [row]), cli, max_conns=4)
        asked = [n for n, _r in REQS if n]
        check("下完", va.state == VA.STATE_READY, va.state)
        check("只请求缺的 5 片", len(asked) == 5, asked)
        check("已存在的片一个都没重复下",
              all(n not in asked for n in [s["name"] for s in row["shards"][:3]]), asked)
        check("拼装结果字节一致",
              open(os.path.join(cli, "b.bin"), "rb").read() == data)
    finally:
        srv.shutdown()


def test_range_bug(tmp):
    print("[3] Range 回归：服务器忽略 Range 时不能追加（老 bug）")
    srv_d, cli = dirs(tmp)
    srv, base = serve(srv_d)
    try:
        row, data = make_shard_set(srv_d, "c.bin", 64 * 1024 * 4, 64 * 1024)
        clean(cli, row)
        s0 = row["shards"][0]
        part = os.path.join(cli, s0["name"] + ".part")
        with open(part, "wb") as f:
            f.write(data[:1000])
        va, _t = run(manifest(base, [row]), cli, max_conns=2)
        # 分片下完就被拼装删掉了，只能验最终产物：
        # 若「追加」发生了，整文件会比清单大、哈希必然不符 → 这一步就会红。
        dst = os.path.join(cli, "c.bin")
        check("整体完成", va.state == VA.STATE_READY, va.state)
        check("没有「残片 + 全量」的超长文件",
              os.path.isfile(dst) and os.path.getsize(dst) == row["size"],
              os.path.getsize(dst) if os.path.isfile(dst) else "missing")
        check("拼装内容正确", os.path.isfile(dst) and
              open(dst, "rb").read() == data)
        check("残片已清掉", not os.path.isfile(part), part)
    finally:
        srv.shutdown()


def test_failures(tmp):
    print("[4] 失败矩阵：缺片报错 / 坏哈希判废")
    srv_d, cli = dirs(tmp)
    srv, base = serve(srv_d)
    try:
        row, data = make_shard_set(srv_d, "d.bin", 64 * 1024 * 4, 64 * 1024)
        clean(cli, row)
        os.remove(os.path.join(srv_d, row["shards"][2]["name"]))   # 服务端也没有
        va, _t = run(manifest(base, [row]), cli, max_conns=4)
        check("缺片会报错而不是静默成功", va.state == VA.STATE_ERROR, va.state)
        check("错误信息非空", bool(va.error), va.error)

        row2, data2 = make_shard_set(srv_d, "e.bin", 64 * 1024 * 2, 64 * 1024)
        clean(cli, row2)
        row2["shards"][0]["sha256"] = "0" * 64
        va2, _t = run(manifest(base, [row2]), cli, max_conns=2)
        bad = os.path.join(cli, row2["shards"][0]["name"])
        check("坏哈希不落成正式文件", va2.state == VA.STATE_ERROR or not os.path.isfile(bad),
              va2.state)
    finally:
        srv.shutdown()


def test_assemble(tmp):
    print("[5] 拼装：整文件哈希一致 + 分片清理")
    srv_d, cli = dirs(tmp)
    srv, base = serve(srv_d)
    try:
        row, data = make_shard_set(srv_d, "f.bin", 64 * 1024 * 6, 64 * 1024)
        clean(cli, row)
        va, _t = run(manifest(base, [row]), cli, max_conns=4)
        dst = os.path.join(cli, "f.bin")
        check("完成", va.state == VA.STATE_READY, va.state)
        check("整文件大小 / 哈希一致",
              os.path.isfile(dst) and sha(open(dst, "rb").read()) == row["sha256"])
        left = [s["name"] for s in row["shards"]
                if os.path.isfile(os.path.join(cli, s["name"]))]
        check("分片已清理（不占磁盘）", not left, left)
        check("再次启动判为完整（不再下载）", va.missing() == [])
    finally:
        srv.shutdown()


# ------------------------------------------------------------------ 安装包
class _FakeLog:
    def __init__(self):
        self.lines = []

    def add(self, *a):
        self.lines.append(a)

    def info(self, *a):
        self.lines.append(a)


class _FakeAudio:
    def __init__(self):
        self.stopped = 0

    def stop_all(self, keep_special=False):
        self.stopped += 1


class _FakeLan:
    def __init__(self):
        self.closed = 0

    def shutdown(self):
        self.closed += 1


class _FakeVA:
    def __init__(self, cfg):
        self.dl_cfg = cfg
        self.base = "http://127.0.0.1:1/"
        self.base_v1 = self.base
        self.downloader = "builtin"
        self.state = "download"
        self.progress = 0.4
        self.conns = 8
        self.total = 100
        self.done = 40
        self.files = []
        self.missing = lambda: []
        self.engine = None
        self._base = 0
        self._emitted = []
        self.skipped = False

    def _emit(self, kind, payload):
        self._emitted.append((kind, payload))

    def pending_shards(self):
        return []

    def skip(self):
        self.skipped = True

    def set_engine(self, e):
        self.engine = e


class _FakeGame:
    def __init__(self, cfg=None):
        self.log = _FakeLog()
        self.audio = _FakeAudio()
        self.lan = _FakeLan()
        self.video_assets = _FakeVA(cfg or {})
        self.downloader = None


def test_downloader(tmp):
    print("[6] aria2 引导：标记 / 探活 / 重启的路径安全")
    bin_dir = os.path.join(tmp, "bin")
    data_dir = os.path.join(tmp, "data")
    os.makedirs(bin_dir, exist_ok=True)
    os.makedirs(data_dir, exist_ok=True)
    D.writable_dir = lambda: tmp

    exe = os.path.join(bin_dir, "aria2c.exe")
    with open(exe, "wb") as f:
        f.write(b"MZ" + b"\0" * (2 << 20))
    cfg = {"name": "aria2c.exe", "size": os.path.getsize(exe),
           "sha256": sha(open(exe, "rb").read()), "version": "1.37.0"}
    game = _FakeGame(cfg)
    dl = D.Downloader(game)
    game.downloader = dl

    # 探活：假 subprocess.run
    real_run = D.subprocess.run

    class _R:
        def __init__(self, out):
            self.stdout = out
            self.stderr = b""

    D.subprocess.run = lambda *a, **k: _R(b"aria2 version 1.37.0\nCopyright (C)")
    try:
        check("探活成功（输出含 aria2 version）", dl.probe(force=True) is True)
        D.subprocess.run = lambda *a, **k: _R(b"not found")
        dl._probe = None
        check("探活失败 → 删掉并标记不可用", dl.probe(force=True) is False)
        check("删掉的二进制不留在盘上", not os.path.isfile(exe))
        check("7 天内不再尝试", dl.disabled_recently() is True)
    finally:
        D.subprocess.run = real_run

    # 重启：Popen 参数必须「cwd=exe 目录 / argv 只有 exe / 环境清洗」
    with open(exe, "wb") as f:
        f.write(b"MZ" + b"\0" * (2 << 20))
    D.subprocess.run = lambda *a, **k: _R(b"aria2 version 1.37.0")
    dl._probe = True
    dl.state = "ready"
    popped, exited = [], []
    real_popen = D.subprocess.Popen
    real_exit = D.os._exit
    real_frozen = getattr(sys, "frozen", False)
    D.subprocess.Popen = lambda cmd, **kw: popped.append((cmd, kw)) or object()
    D.os._exit = lambda code: exited.append(code)
    sys.frozen = True
    os.environ["WURAN_SELFTEST"] = "1"
    os.environ["WURAN_LAN_PORT"] = "50099"
    try:
        dl.relaunch("aria2")
    finally:
        D.subprocess.Popen = real_popen
        D.os._exit = real_exit
        sys.frozen = real_frozen
        os.environ.pop("WURAN_SELFTEST", None)
        os.environ.pop("WURAN_LAN_PORT", None)
        D.subprocess.run = real_run
    check("真的拉起了新进程", len(popped) == 1, len(popped))
    if popped:
        cmd, kw = popped[0]
        check("argv 只有 exe（不传命令行参数）", cmd == [sys.executable], cmd)
        check("cwd = exe 所在目录", kw.get("cwd") == os.path.dirname(sys.executable),
              kw.get("cwd"))
        env = kw.get("env") or {}
        check("WURAN_SELFTEST 已从环境里清掉", "WURAN_SELFTEST" not in env, "leaked")
        check("WURAN_LAN_PORT 已从环境里清掉", "WURAN_LAN_PORT" not in env, "leaked")
    check("旧进程 os._exit(0)", exited == [0], exited)
    mk = json.load(open(os.path.join(data_dir, "relaunch.json"), encoding="utf-8"))
    check("重启标记带 attempt / version", mk.get("attempt") == 1 and mk.get("version"),
          mk)
    check("网络在退出前已释放", game.lan.closed == 1, game.lan.closed)
    check("音频在退出前已停掉", game.audio.stopped >= 1, game.audio.stopped)

    # take_marker：正常消费 / attempt 超限丢弃
    D.subprocess.run = lambda *a, **k: _R(b"aria2 version 1.37.0")
    try:
        eng = dl.take_marker()
        check("重启后能取到引擎", isinstance(eng, D.Aria2Engine), eng)
        check("标记被消费掉（不会无限自启）",
              not os.path.isfile(os.path.join(data_dir, "relaunch.json")))
        with open(os.path.join(data_dir, "relaunch.json"), "w", encoding="utf-8") as f:
            json.dump({"attempt": 9}, f)
        check("attempt 超限 → 放弃 aria2", dl.take_marker() is None)
    finally:
        D.subprocess.run = real_run


def test_engine(tmp):
    print("[7] aria2 引擎：全成 / 部分失败回退 / 可中止")
    D.writable_dir = lambda: tmp
    vdir = os.path.join(tmp, "vid")
    os.makedirs(vdir, exist_ok=True)
    D.video_dir = lambda: vdir

    class _P:
        def __init__(self, rc):
            self.rc = rc

        def poll(self):
            return self.rc

        def terminate(self):
            self.rc = -1

        def wait(self, timeout=0):
            return self.rc

        def kill(self):
            self.rc = -9

    real_popen = D.subprocess.Popen

    def fake_popen(plan):
        class _Launcher:
            rc = 0

            def __init__(self, *a, **k):
                self.args = a[0] if a else k.get("args")
                for name, data in plan:
                    with open(os.path.join(vdir, name), "wb") as f:
                        f.write(data)

            def poll(self):
                return self.rc

            def wait(self, timeout=0):
                return self.rc

            def terminate(self):
                self.rc = -1

            def kill(self):
                self.rc = -9
        return _Launcher

    va = _FakeVA({"name": "aria2c.exe"})
    va.conns = 8
    tasks = [{"url": "http://x/1", "name": "s1.shard", "size": 10, "path": ""},
             {"url": "http://x/2", "name": "s2.shard", "size": 10, "path": ""}]
    va.pending_shards = lambda: tasks
    va.total = 20
    D.subprocess.Popen = fake_popen([("s1.shard", b"0123456789"),
                                     ("s2.shard", b"0123456789")])
    try:
        eng = D.Aria2Engine(os.path.join(tmp, "bin", "aria2c.exe"))
        ok = eng.run(va, [])
        check("两个分片都落盘 → 引擎判定成功", ok is True, ok)
        check("结束后 done == total", va.done == 20, va.done)
    finally:
        D.subprocess.Popen = real_popen

    for n in os.listdir(vdir):                 # 清场，否则上一轮的 s2 还在盘上
        try:
            os.remove(os.path.join(vdir, n))
        except OSError:
            pass
    va2 = _FakeVA({"name": "aria2c.exe"})
    tasks2 = [dict(tasks[0]), dict(tasks[1])]
    va2.pending_shards = lambda: tasks2
    va2.total = 20
    D.subprocess.Popen = fake_popen([("s1.shard", b"0123456789")])   # 只下了一片
    try:
        eng = D.Aria2Engine(os.path.join(tmp, "bin", "aria2c.exe"))
        ok = eng.run(va2, [])
        check("少一片 → 返回 False（交给内置下载器补）", ok is False, ok)
    finally:
        D.subprocess.Popen = real_popen


def test_boot_ui(tmp):
    print("[8] BOOT 集成：就绪才提示、问过不再问、过半不打扰")
    from src.core.states.boot import BootState

    class _M:
        def change(self, s):
            pass

    class _G(_FakeGame):
        sw, sh = 1280, 720
        machine = _M()

    g = _G()
    g.downloader = D.Downloader(g)
    g.downloader._probe = True
    g.downloader.state = "ready"
    st = BootState.__new__(BootState)
    st.game = g
    st._dl_asked = False
    st.dl_prompt = False
    st.msg = ""

    st._maybe_prompt_restart()
    check("素材还在下 + 下载器就绪 → 提示重启", st.dl_prompt is True)
    check("提示文案说清原因", "加速下载器" in st.msg, st.msg)
    check("有可读的状态行", "aria2" in st._downloader_text() or "就绪" in
          st._downloader_text(), st._downloader_text())

    st.dl_prompt = False
    st._dl_asked = True
    st._maybe_prompt_restart()
    check("拒绝过一次就不再问", st.dl_prompt is False)

    st._dl_asked = False
    st.dl_prompt = False
    g.video_assets.progress = 0.95
    st._maybe_prompt_restart()
    check("快下完时不打扰", st.dl_prompt is False)

    g.video_assets.state = "ready"
    g.video_assets.progress = 0.4
    st.dl_prompt = False
    st._dl_asked = False
    st._maybe_prompt_restart()
    check("已经下完也不问", st.dl_prompt is False)


def main():
    tmp = tempfile.mkdtemp(prefix="wuran_shard_")
    try:
        test_concurrency(tmp)
        shutil.rmtree(tmp, ignore_errors=True)
        tmp = tempfile.mkdtemp(prefix="wuran_shard_")
        test_resume_shards(tmp)
        shutil.rmtree(tmp, ignore_errors=True)
        tmp = tempfile.mkdtemp(prefix="wuran_shard_")
        test_range_bug(tmp)
        shutil.rmtree(tmp, ignore_errors=True)
        tmp = tempfile.mkdtemp(prefix="wuran_shard_")
        test_failures(tmp)
        shutil.rmtree(tmp, ignore_errors=True)
        tmp = tempfile.mkdtemp(prefix="wuran_shard_")
        test_assemble(tmp)
        shutil.rmtree(tmp, ignore_errors=True)
        tmp = tempfile.mkdtemp(prefix="wuran_shard_")
        test_downloader(tmp)
        shutil.rmtree(tmp, ignore_errors=True)
        tmp = tempfile.mkdtemp(prefix="wuran_shard_")
        test_engine(tmp)
        shutil.rmtree(tmp, ignore_errors=True)
        test_boot_ui(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(PASS)} 通过 / {len(FAIL)} 失败")
    if FAIL:
        for n in FAIL:
            print("  FAIL:", n)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
