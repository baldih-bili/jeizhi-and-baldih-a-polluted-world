"""视频素材下载器自测（v7.8）。

本地起一个 http 服务当「更新源」，把 assets/video 里的真素材暴露出去，
验证：缺文件识别 → 断点续传 → 大小/sha256 校验 → zip 解出解码器 → 完成状态。

用例故意把目标目录指到临时目录（WURAN_VIDEO_DIR），不碰真实用户数据。

用法：
    .venv\\Scripts\\python.exe tools/test_video_assets.py
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from src.core import video_assets as VA          # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve(directory):
    handler = partial(Quiet, directory=directory)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def make_cfg(files, base):
    return {"video.json": {
        "enabled": True,
        "manifest": {"enabled": True, "base": base, "files": files},
        "videos": {"mt_start": {"file": "assets/video/mt_start.mp4",
                                "audio": "assets/video/mt_start.wav",
                                "duration": 105.19, "size": [1280, 590]}},
    }}


class FakeConfig:
    def __init__(self, d):
        self._d = d

    def get(self, name):
        return self._d.get(name, {})


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def build_shards(src_dir, names, srv_dir, shard=4 << 20, orig=None):
    """把本地整文件切成分片清单（v2），分片写进 srv_dir 供本地服务器分发。"""
    orig = orig or {}
    rows = []
    for n in names:
        data = open(os.path.join(src_dir, n), "rb").read()
        row = {"name": n, "size": len(data), "sha256": _sha(data),
               "shard": shard, "shards": []}
        if orig.get(n, {}).get("unzip"):
            row["unzip"] = orig[n]["unzip"]
        for i in range(0, len(data), shard):
            blk = data[i:i + shard]
            fn = f"{n}.{i // shard:04d}.shard"
            with open(os.path.join(srv_dir, fn), "wb") as f:
                f.write(blk)
            row["shards"].append({"i": i // shard, "name": fn,
                                  "size": len(blk), "sha256": _sha(blk)})
        rows.append(row)
    return rows


def wait(va, seconds=30.0):
    end = time.time() + seconds
    while time.time() < end:
        va.tick(0.0)
        if va.state in (VA.STATE_READY, VA.STATE_ERROR):
            return va.state
        time.sleep(0.01)
    return va.state


def main():
    src_dir = os.path.join(ROOT, "assets", "video")
    if not os.path.isdir(src_dir):
        print("跳过：assets/video 不存在（素材未生成）")
        return 0
    names = ["ffmpeg.zip", "mt_start.mp4", "mt_start.wav",
             "mt_shutdown.mp4", "mt_shutdown.wav"]
    missing = [n for n in names if not os.path.isfile(os.path.join(src_dir, n))]
    if missing:
        print("跳过：素材不全", missing)
        return 0

    tmp = tempfile.mkdtemp(prefix="wuran_va_")
    real_dir = VA.video_dir
    VA.video_dir = lambda: tmp
    srv_dir = tempfile.mkdtemp(prefix="wuran_srv_")
    srv = serve(srv_dir)
    base = f"http://127.0.0.1:{srv.server_address[1]}/"
    try:
        print("[1] 清单解析（v2 分片）")
        cfg = json.load(open(os.path.join(ROOT, "data", "video.json"), encoding="utf-8"))
        orig = {r["name"]: r for r in cfg["manifest"]["files"]}
        files = build_shards(src_dir, names, srv_dir, orig=orig)
        check("清单里有解码器 zip 且有视频/音频",
              any(r["name"] == "ffmpeg.zip" for r in files) and len(files) >= 5,
              [r["name"] for r in files])
        va = VA.VideoAssets(FakeConfig(make_cfg(files, base)))
        check("总大小 > 100MB（体积真实）", sum(r["size"] for r in va.files) > 100 * 1048576,
              sum(r["size"] for r in va.files) / 1048576)
        check("全部缺失", len(va.missing()) == len(files), (len(va.missing()), len(files)))

        print("[2] 全量下载（约 141MB，本地回环很快）")
        t0 = time.time()
        va.ensure_async()
        state = wait(va, 180)
        check("下载完成", state == VA.STATE_READY, f"{state} {va.error}")
        check("耗时合理", time.time() - t0 < 170, round(time.time() - t0, 1))
        for n in names:
            p = os.path.join(tmp, n)
            check(f"{n} 已落盘且大小正确",
                  os.path.isfile(p) and os.path.getsize(p) == os.path.getsize(
                      os.path.join(src_dir, n)))
        check("解码器已从 zip 解出", os.path.isfile(os.path.join(tmp, "ffmpeg.exe")),
              os.listdir(tmp))
        check("没有残留 .part", not any(n.endswith(".part") for n in os.listdir(tmp)),
              os.listdir(tmp))
        check("complete() 为真", va.complete())

        print("[3] 损坏文件会被识别成「缺」")
        p = os.path.join(tmp, "mt_start.mp4")
        with open(p, "r+b") as f:
            f.truncate(os.path.getsize(p) - 1024)
        check("截断后重新计入缺失", len(va.missing()) == 1, va.missing())

        print("[4] 断点续传：补齐缺失的那一个")
        va2 = VA.VideoAssets(FakeConfig(make_cfg(files, base)))
        va2.ensure_async()
        state = wait(va2, 120)
        check("续传后完成", state == VA.STATE_READY, f"{state} {va2.error}")
        check("文件大小恢复", os.path.getsize(p) == os.path.getsize(
            os.path.join(src_dir, "mt_start.mp4")))

        print("[5] sha256 不符要拒绝")
        bad = [dict(r) for r in va2.files]
        for r in bad:
            if r["name"] == "mt_start.wav":
                r["sha256"] = "0" * 64      # 大小对、哈希错：必须拒绝
        os.remove(os.path.join(tmp, "mt_start.wav"))
        va3 = VA.VideoAssets(FakeConfig(make_cfg(bad, base)))
        va3.ensure_async()
        state = wait(va3, 60)
        check("哈希错误被判失败", state == VA.STATE_ERROR, state)
        check("错误信息提到 sha256", "sha256" in va3.error.lower()
              or "校验" in va3.error, va3.error)
        check("不留坏文件", not os.path.isfile(os.path.join(tmp, "mt_start.wav")),
              os.listdir(tmp))
    finally:
        srv.shutdown()
        shutil.rmtree(srv_dir, ignore_errors=True)
        VA.video_dir = real_dir
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
