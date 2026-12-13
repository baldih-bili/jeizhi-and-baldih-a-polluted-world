"""自动更新自测：版本比较 / 清单检查 / 下载校验 / 替换与回滚 / 残留清理。

不联网：本地起一个 http.server 充当「更新源」，用假的 exe（MZ + 5MB 填充）
走完整条链路，包括「下回来的是 HTML 错误页」这种最常见的失败。

用法：
    .venv\\Scripts\\python.exe tools\\test_updater.py
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from src.core import updater as U          # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


# ------------------------------------------------------------------ 假更新源
class _Handler(BaseHTTPRequestHandler):
    routes = {}          # path -> (bytes, content_type, status)

    def do_GET(self):                                    # noqa: N802
        from urllib.parse import unquote
        # 客户端发的是百分号编码的路径，真实服务器会先解码再路由
        body, ctype, status = self.routes.get(
            unquote(self.path), (b"not found", "text/plain", 404))
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):                           # 静音
        pass


def start_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class FakeConfig:
    def __init__(self, update_cfg):
        self._d = {"update.json": update_cfg}

    def get(self, name):
        return self._d.get(name, {})


def make_updater(**kw):
    cfg = {"enabled": True, "check_on_start": False, "timeout": 5.0,
           "manifest_url": "", "download_page": "", "page_password": "",
           "auto_download": False}
    cfg.update(kw)
    return U.Updater(FakeConfig(cfg))


def wait_for(up, states, timeout=8.0):
    import time
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if up.state in states:
            return True
        time.sleep(0.02)
    return False


def fake_exe(size=5 * 1024 * 1024, tag=b"A"):
    return b"MZ" + tag * (size - 2)


# ------------------------------------------------------------------ 1 版本
def test_versions():
    print("[1] 版本号解析与比较")
    check("'5.1' → (5,1)", U.parse_version("5.1") == (5, 1))
    check("'v5.0.3' → (5,0,3)", U.parse_version("v5.0.3") == (5, 0, 3))
    check("从文件名取版本", U.parse_version("被染的世界4.0.exe") == (4, 0))
    check("乱字符串不炸", U.parse_version("abc") == () and U.parse_version("") == ())
    check("5.1 比 5.0 新", U.is_newer("5.1", "5.0") is True)
    check("5.0 不比 5.0 新", U.is_newer("5.0", "5.0") is False)
    check("4.0 不比 5.0 新", U.is_newer("4.0", "5.0") is False)
    check("4.10 比 4.9 新（按数字不比字符串）", U.is_newer("4.10", "4.9") is True)
    check("5.0.1 比 5.0 新", U.is_newer("5.0.1", "5.0") is True)


# ------------------------------------------------------------------ 2 检查
def test_check(srv):
    print("[2] 清单检查（本地 HTTP 充当更新源）")
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    exe = fake_exe()
    _Handler.routes = {
        "/new.json": (json.dumps({"version": "9.9", "url": f"{base}/new.exe",
                                  "size": len(exe), "notes": "测试"}).encode(),
                      "application/json", 200),
        "/old.json": (json.dumps({"version": "0.1", "url": f"{base}/new.exe"}).encode(),
                      "application/json", 200),
        "/bad.json": (b"<html>404</html>", "text/html", 200),
        "/new.exe": (exe, "application/octet-stream", 200),
        "/html.exe": (b"<html>403 forbidden</html>", "text/html", 200),
    }

    up = make_updater(manifest_url=f"{base}/old.json")
    up.check_async()
    check("旧版本 → 已是最新", wait_for(up, {"latest"}), up.state)
    check("文案带当前版本", U.VERSION in up.status_text(), up.status_text())

    up = make_updater(manifest_url=f"{base}/new.json")
    up.check_async()
    check("新版本 → available", wait_for(up, {"available"}), up.state)
    check("认识的版本号", up.info is not None and up.info.version == "9.9")
    check("状态文案给出下一步", "下载" in up.action_text(), up.action_text())

    up = make_updater(manifest_url=f"{base}/bad.json")
    up.check_async()
    check("坏清单 → error（不是崩溃）", wait_for(up, {"error"}), up.state)

    up = make_updater(manifest_url=f"{base}/nope.json")
    up.check_async()
    check("404 清单 → error", wait_for(up, {"error"}), up.state)

    up = make_updater(manifest_url="")
    up.check_async()
    check("没配更新源 → unconfigured", up.state == "unconfigured", up.state)
    check("没配源时提示指向下载页", "下载页" in up.action_text(), up.action_text())
    return base


# ------------------------------------------------------------------ 3 下载
def test_download(srv, base):
    print("[3] 下载与校验")
    exe = fake_exe()
    _Handler.routes["/new.json"] = (
        json.dumps({"version": "9.9", "url": f"{base}/new.exe",
                    "size": len(exe), "sha256": hashlib.sha256(exe).hexdigest()}).encode(),
        "application/json", 200)

    tmp = tempfile.mkdtemp(prefix="wuran_upd_")
    real_dir = U.writable_dir
    U.writable_dir = lambda: tmp          # 把 update/ 重定向到临时目录
    try:
        up = make_updater(manifest_url=f"{base}/new.json")
        up.check_async()
        check("准备：拿到 update info", wait_for(up, {"available"}) and up.info is not None)
        up.download_async()
        ok = wait_for(up, {"ready", "error"}, timeout=20)
        check("下载完成 → ready", ok and up.state == "ready", up.state)
        check("进度到 100%", up.progress >= 0.999, up.progress)
        check("文件落在 update/ 下", os.path.exists(up.downloaded), up.downloaded)
        check("文件大小正确", os.path.getsize(up.downloaded) == len(exe))
        check("没有残留 .part", not any(f.endswith(".part")
                                        for f in os.listdir(os.path.dirname(up.downloaded))))

        # 下回来是 HTML 错误页 → 必须拒绝
        up2 = make_updater(manifest_url=f"{base}/new.json")
        _Handler.routes["/new.json"] = (
            json.dumps({"version": "9.9", "url": f"{base}/html.exe"}).encode(),
            "application/json", 200)
        up2.check_async()
        wait_for(up2, {"available"})
        up2.download_async()
        check("错误页被拒绝", wait_for(up2, {"error"}), up2.state)
        check("拒绝后不留 .part", not any(f.endswith(".part")
                                          for f in os.listdir(os.path.dirname(up2.downloaded or tmp))))

        # sha256 不符 → 拒绝
        up3 = make_updater(manifest_url=f"{base}/new.json")
        _Handler.routes["/new.json"] = (
            json.dumps({"version": "9.9", "url": f"{base}/new.exe",
                        "sha256": "0" * 64}).encode(), "application/json", 200)
        up3.check_async()
        wait_for(up3, {"available"})
        up3.download_async()
        check("sha256 不符被拒绝", wait_for(up3, {"error"}), up3.state)

        # 4 替换与回滚
        print("[4] 替换（不真重启）与回滚")
        d = os.path.join(tmp, "install")
        os.makedirs(d, exist_ok=True)
        cur = os.path.join(d, "RBMK显示屏.exe")
        new = os.path.join(tmp, "update", "wuran-9.9.exe")
        target = os.path.join(d, "wuran-9.9.exe")      # 下载包名决定新位置
        pending = os.path.join(tmp, "update", "cleanup.json")
        old_content = fake_exe(tag=b"OLD")
        new_content = fake_exe(tag=b"NEW")
        with open(cur, "wb") as f:
            f.write(old_content)
        with open(new, "wb") as f:
            f.write(new_content)

        real_exe_path = U._exe_path
        U._exe_path = lambda: cur
        try:
            up4 = make_updater()
            up4.downloaded = new
            ok, msg = up4.apply_and_restart(restart=False)
            check("替换成功", ok, msg)
            check("新包落到下载包同名路径",
                  os.path.exists(target) and open(target, "rb").read() == new_content)
            check("旧包留成 .old", os.path.exists(cur + ".old")
                  and open(cur + ".old", "rb").read() == old_content)
            check("临时新包已清理", not os.path.exists(new))
            check("换名后旧包被记账", os.path.exists(pending)
                  and (cur + ".old") in (json.load(open(pending, encoding="utf-8")) or []))

            # 模拟重启：当前 exe 已经是新包，清理要按记账删掉改名前的那份
            U._exe_path = lambda: target
            up4.cleanup()
            check("启动清理删掉改名的旧包", not os.path.exists(cur + ".old"))
            check("清理后不留记账文件", not os.path.exists(pending))

            # 同名包：原地替换，不该再产生记账
            again = os.path.join(tmp, "update", "wuran-9.9.exe")
            newer = fake_exe(tag=b"NEWER")
            with open(again, "wb") as f:
                f.write(newer)
            up7 = make_updater()
            up7.downloaded = again
            ok, msg = up7.apply_and_restart(restart=False)
            check("同名包原地替换", ok and open(target, "rb").read() == newer, msg)
            check("同名包不写记账", not os.path.exists(pending))
        finally:
            U._exe_path = real_exe_path

        # 源码运行（非冻结）不允许自动替换
        up5 = make_updater()
        up5.downloaded = os.path.join(tmp, "update", "x.exe")
        ok, msg = up5.apply_and_restart(restart=False)
        check("源码运行拒绝自替换并给出说明", ok is False and "源码" in msg, msg)

        # 冻结环境但还没下载：必须先提示「没有包」，不能去动 exe
        U._exe_path = lambda: target
        try:
            up6 = make_updater()
            up6.downloaded = ""
            ok, msg = up6.apply_and_restart(restart=False)
            check("没有新包时拒绝替换", ok is False and "下载" in msg, msg)
            check("拒绝时没有动过 exe", open(target, "rb").read() == newer)
        finally:
            U._exe_path = real_exe_path
    finally:
        U.writable_dir = real_dir
        shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ 5 其它
def test_misc():
    print("[5] 其它")
    up = make_updater(download_page="")
    check("没有下载页时返回 False", up.open_page() is False)
    cfg = FakeConfig({"update.json": {"enabled": False}})
    off = U.Updater(cfg)
    off.tick(10.0)
    check("enabled=False 不自动检查", off.state in ("idle", "unconfigured"), off.state)


def test_cn_url(srv, base):
    """URL 里带中文文件名：urllib 会直接 UnicodeEncodeError，必须自己编码。"""
    print("[6] 中文文件名 / URL 编码")
    check("中文路径被百分号编码",
          "%E4%B8%AD" in U.encode_url("http://x/中文.exe"))
    check("已有的 %XX 不会被二次编码",
          U.encode_url("http://x/a%20b.exe") == "http://x/a%20b.exe",
          U.encode_url("http://x/a%20b.exe"))
    check("空格被编码", U.encode_url("http://x/a b.exe") == "http://x/a%20b.exe")
    check("查询串保留 = 号",
          "v=1" in U.encode_url("http://x/y?v=1") and "%3D" not in U.encode_url("http://x/y?v=1"))

    exe = fake_exe(tag=b"C")
    _Handler.routes["/中文.exe"] = (exe, "application/octet-stream", 200)
    _Handler.routes["/cn.json"] = (
        json.dumps({"version": "9.8", "url": f"{base}/中文.exe",
                    "size": len(exe)}).encode(), "application/json", 200)
    tmp = tempfile.mkdtemp(prefix="wuran_cn_")
    real_dir = U.writable_dir
    U.writable_dir = lambda: tmp
    try:
        up = make_updater(manifest_url=f"{base}/cn.json")
        up.check_async()
        wait_for(up, {"available"})
        up.download_async()
        ok = wait_for(up, {"ready", "error"}, timeout=25)
        check("中文文件名的包能下完", ok and up.state == "ready", up.state)
        check("大小正确", bool(up.downloaded)
              and os.path.getsize(up.downloaded) == len(exe))
    finally:
        U.writable_dir = real_dir
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    test_versions()
    srv = start_server()
    try:
        base = test_check(srv)
        test_download(srv, base)
        test_misc()
        test_cn_url(srv, base)
    finally:
        srv.shutdown()
    print()
    print(f"通过 {len(PASS)} / {len(PASS) + len(FAIL)}")
    if FAIL:
        print("失败：")
        for n in FAIL:
            print("  -", n)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
