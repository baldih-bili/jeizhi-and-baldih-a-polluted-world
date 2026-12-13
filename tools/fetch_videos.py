"""把 `videos-1` Release 上的整文件素材拉回本地 `video/`。

切分片（`tools/shard_videos.py`）需要源文件，而素材不进仓，所以重装/换机器
之后先跑这个脚本。7 个文件并发拉（源站按连接限速 ~1.95MB/s，并发才有速度）。

用法：
    python tools/fetch_videos.py            # 只补缺失/大小不符的
    python tools/fetch_videos.py --force    # 全部重下
"""

import hashlib
import os
import queue
import sys
import threading
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "video")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
WORKERS = 8
CHUNK = 1 << 16


def load():
    cfg = json.load(open(os.path.join(ROOT, "data", "video.json"), encoding="utf-8"))
    m = cfg["manifest"]
    base = m.get("base_v1") or m["base"]
    if not base.endswith("/"):
        base += "/"
    return base, [r for r in m["files"]]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def fetch(base, row, force, done_cb):
    name = row["name"]
    want = int(row["size"])
    dst = os.path.join(OUT, name)
    if not force and os.path.isfile(dst) and os.path.getsize(dst) == want:
        if sha256(dst) == str(row.get("sha256", "")).lower():
            done_cb(name, 0, "已有")
            return
    tmp = dst + ".part"
    req = urllib.request.Request(base + name, headers={"User-Agent": UA,
                                                       "Referer": "https://gitee.com/"})
    t0 = time.time()
    got = 0
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        while True:
            blk = r.read(CHUNK)
            if not blk:
                break
            f.write(blk)
            got += len(blk)
    if got != want:
        raise ValueError(f"{name} 大小不符 {got} != {want}")
    h = sha256(tmp)
    if str(row.get("sha256", "")) and h.lower() != str(row["sha256"]).lower():
        raise ValueError(f"{name} sha256 不符")
    os.replace(tmp, dst)
    done_cb(name, got / max(0.01, time.time() - t0), "下载")


def main():
    force = "--force" in sys.argv
    base, files = load()
    os.makedirs(OUT, exist_ok=True)
    q = queue.Queue()
    for r in files:
        q.put(r)
    lock = threading.Lock()
    t0 = time.time()

    def work():
        while True:
            try:
                row = q.get_nowait()
            except queue.Empty:
                return
            try:
                fetch(base, row, force, lambda n, bps, how: print(
                    f"  {n:16s} {how}  {bps/1048576:5.1f} MB/s" if bps else f"  {n:16s} {how}",
                    flush=True))
            except Exception as e:                                  # noqa: BLE001
                with lock:
                    print(f"  {row['name']:16s} 失败 {type(e).__name__}: {e}", flush=True)

    ts = [threading.Thread(target=work, daemon=True) for _ in range(WORKERS)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    total = sum(os.path.getsize(os.path.join(OUT, r["name"]))
                for r in files if os.path.isfile(os.path.join(OUT, r["name"])))
    print(f"[done] {total/1048576:.1f}MB / {time.time()-t0:.1f}s "
          f"-> {total/max(0.01,time.time()-t0)/1048576:.2f} MB/s")


if __name__ == "__main__":
    main()
