"""更新清单生成 / 本地自测服务器 / 链接体检（三合一）。

自动更新需要两样东西：一份**清单 JSON**（版本号 + 直链）和一个**能下的 exe**。
这个脚本负责把这两样准备好，省得手算 sha256、手写 JSON 出错。

用法：

1) 生成清单（发版时用，把 URL 换成你 Gitee 附件的地址）：

    .venv\\Scripts\\python.exe tools\\make_manifest.py ^
        --exe dist\\RBMK显示屏6.0.exe ^
        --url https://gitee.com/me/wuran/releases/download/v6.0/wuran-6.0.exe ^
        --notes "修复了 xxx"

   输出 dist\\update.json（version / url / size / sha256 / name），
   把这个文件上传到 Gitee 仓库根目录，再把 raw 地址填进 data/update.json。

2) 本机 / 局域网自测（不用任何账号，先验证整条链路再折腾托管）：

    .venv\\Scripts\\python.exe tools\\make_manifest.py --serve --bump

   它会：起一个 http 服务把 dist/ 暴露出去、把清单里的版本号 +0.1（好让当前包
   认为有新版本）、打印要填进 data/update.json 的 manifest_url。
   **自测请先把 exe 复制到临时目录再跑，别拿正在用的包试替换。**

3) 链接体检（发版前必做，1 秒出结果）：

    .venv\\Scripts\\python.exe tools\\make_manifest.py --check https://gitee.com/...

   会跟着 302 走到真正的 CDN，报状态码 / 大小 / 类型 / 是不是 MZ 头 / 耗时。
"""

import argparse
import functools
import hashlib
import json
import os
import socket
import sys
import threading
import time
import urllib.request
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


# ------------------------------------------------------------------ 工具
def game_version():
    try:
        from src.core.version import VERSION
        return str(VERSION)
    except Exception:
        return "0.0"


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def bump(ver, step=0.1):
    """6.0 → 6.1（只动最后一段，够自测用了）。"""
    parts = [p for p in str(ver).replace("v", "").split(".") if p != ""]
    if not parts:
        return "0.1"
    try:
        parts[-1] = str(int(parts[-1]) + 1) if len(parts) > 1 else str(int(parts[0]))
    except ValueError:
        return ver
    return ".".join(parts)


def newest_exe(dist):
    cands = [f for f in os.listdir(dist)
             if f.lower().endswith(".exe") and not f.endswith(".old")]
    if not cands:
        return ""
    cands.sort(key=lambda f: os.path.getmtime(os.path.join(dist, f)), reverse=True)
    return os.path.join(dist, cands[0])


def lan_ip():
    """取本机在局域网里的地址（不会真的发包）。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


# ------------------------------------------------------------------ 生成清单
def write_manifest(exe, url, version=None, notes="", out="dist/update.json",
                   name=None, quiet=False):
    if not os.path.exists(exe):
        raise SystemExit(f"[清单] 找不到 exe：{exe}")
    version = version or game_version()
    size = os.path.getsize(exe)
    digest = sha256_of(exe)
    data = {
        "version": version,
        "url": url,
        "size": size,
        "sha256": digest,
        "name": name or f"wuran-{version}.exe",
        "notes": notes,
    }
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    if not quiet:
        print(f"[清单] 版本 {version} · {size / 1048576:.2f} MB")
        print(f"[清单] sha256 {digest[:16]}…")
        print(f"[清单] 已写 {out}")
        print(f"[清单] url    {url}")
    return data


# ------------------------------------------------------------------ 体检
def check_url(url, want_version=None):
    """体检一个地址：状态码 / 跳转 / 类型 / 大小 / 是 exe 还是清单 / 耗时。

    只读前 64KB 就够判断（清单很小；exe 只看 MZ 头）。
    """
    print(f"[体检] {url}")
    t0 = time.monotonic()
    from src.core.updater import encode_url
    req = urllib.request.Request(encode_url(url),
                                 headers={"User-Agent": UA,
                                          "Accept": "application/json, */*"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = r.read(65536)
            size = r.headers.get("Content-Length")
            ctype = r.headers.get("Content-Type")
            final = r.geturl()
            status = r.status
    except Exception as e:                      # noqa: BLE001
        print(f"[体检] 失败：{type(e).__name__} {e}")
        return False
    cost = time.monotonic() - t0
    print(f"[体检] 状态 {status} · 耗时 {cost:.2f}s")
    if final != url:
        print(f"[体检] 跟随跳转 → {final[:110]}…")
    print(f"[体检] Content-Type {ctype} · Content-Length {size}")

    body = raw.lstrip()
    if body[:1] == b"{":
        # 当成清单：把前 64KB 拼起来解析（清单不会超过这个大小）
        try:
            data = json.loads(raw.decode("utf-8", "ignore"))
        except ValueError:
            print("[体检] 像 JSON 但解析失败（可能被截断）")
            return False
        ver = str(data.get("version", ""))
        print(f"[体检] 这是更新清单：版本 {ver}"
              + (f"（本地 {want_version}）" if want_version else "")
              + f" · url {'有' if data.get('url') else '缺'}")
        if not data.get("url"):
            print("[体检] 清单缺 url 字段，自动更新会失败")
            return False
        if not data.get("sha256"):
            print("[体检] 提示：清单没有 sha256，只会校验 PE 头 + 大小")
        return True
    if raw[:2] == b"MZ":
        print("[体检] 这是 Windows 可执行文件（MZ 头）✔")
        return True
    print(f"[体检] 既不是清单也不是 exe，开头字节 {raw[:8]!r}"
          "（大概打开了错误页 / 需要登录）")
    return False


# ------------------------------------------------------------------ 本地服务
class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


def serve(dist, port=8765, seconds=0, bump_version=True, notes="本机自测"):
    exe = newest_exe(dist)
    if not exe:
        raise SystemExit(f"[自测] {dist} 里没有 exe")
    ip = lan_ip()
    base = f"http://{ip}:{port}"
    ver = game_version()
    if bump_version:
        ver = bump(ver)
    write_manifest(exe, f"{base}/{os.path.basename(exe)}", version=ver,
                   notes=notes, out=os.path.join(dist, "update.json"))
    srv = ThreadingHTTPServer(("0.0.0.0", port),
                              functools.partial(_Quiet, directory=dist))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print()
    print("=" * 68)
    print("[自测] 服务已起，把下面这行填进 data/update.json 的 manifest_url：")
    print(f"       {base}/update.json")
    print(f"[自测] 清单版本 {ver}（当前游戏 {game_version()}，所以会判定「有新版本」）")
    print("[自测] 先用另一台机器 / 另一个目录的副本试，别拿正在用的包试替换")
    print("=" * 68)
    if seconds:
        time.sleep(seconds)
        srv.shutdown()
        print("[自测] 已停止")
        return 0
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        srv.shutdown()
        print("\n[自测] 已停止")
    return 0


def main():
    ap = argparse.ArgumentParser(description="更新清单生成 / 自测服务器 / 链接体检")
    ap.add_argument("--exe", default="", help="要发布的 exe（默认 dist 里最新的那个）")
    ap.add_argument("--url", default="", help="exe 的下载直链")
    ap.add_argument("--version", default="", help="版本号（默认取 src/core/version.py）")
    ap.add_argument("--notes", default="", help="更新说明")
    ap.add_argument("--name", default="", help="保存到本地的文件名（默认 wuran-<版本>.exe）")
    ap.add_argument("--out", default=os.path.join(ROOT, "dist", "update.json"),
                    help="清单输出路径")
    ap.add_argument("--serve", action="store_true", help="起本地 http 供局域网自测")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--seconds", type=float, default=0, help="自测服务自动停止秒数")
    ap.add_argument("--no-bump", action="store_true", help="自测时不把版本号 +0.1")
    ap.add_argument("--check", default="", help="体检一个 URL（清单或 exe 直链）")
    args = ap.parse_args()

    dist = os.path.join(ROOT, "dist")
    if args.check:
        ok = check_url(args.check, want_version=game_version())
        return 0 if ok else 1
    if args.serve:
        return serve(dist, args.port, args.seconds, not args.no_bump,
                     args.notes or "本机自测")
    exe = args.exe or newest_exe(dist)
    if not args.url:
        raise SystemExit("缺少 --url（exe 的下载直链）；只想自测就用 --serve")
    write_manifest(exe, args.url, args.version or None, args.notes,
                   args.out, args.name or None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
