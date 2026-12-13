"""把 `video/` 里的整文件素材切成 4 MiB 分片，并生成清单 v2。

**为什么要分片**：Gitee Release 附件直链（`foruda.gitee.com`）
①按 TCP 连接限速 ~1.95 MB/s，②**完全不支持 Range**（永远 200 + 全量）。
所以「单文件多线程」「IDM 式字节分片」在这个源上都无效——最后一个流总要读完整文件。
把大文件切成独立小文件，每个分片各占一条连接，就能线性叠加吞吐（实测 16 连接 31 MB/s）。

产物：
    shards/<原名>.<0000>.shard   （不进仓，由 .gitignore 排除）
    data/video.json 的 manifest 改写为 v2：
        base      → videos-2（分片源）
        base_v1   → videos-1（整文件源，兜底）
        files[].shards[] = [{i, name, size, sha256}]

用法：
    python tools/shard_videos.py                 # 4 MiB 分片
    python tools/shard_videos.py --shard-mb 6
"""

import argparse
import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VIDEO = os.path.join(ROOT, "video")
OUT = os.path.join(ROOT, "shards")
CFG = os.path.join(ROOT, "data", "video.json")

BASE_V2 = "https://gitee.com/jiezhi-bililbli/a-polluted-world/releases/download/videos-2/"
BASE_V1 = "https://gitee.com/jiezhi-bililbli/a-polluted-world/releases/download/videos-1/"


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def shard_name(name, i):
    return f"{name}.{i:04d}.shard"


def cut(path, name, size_mb):
    """切一个文件 → 返回分片行列表（含每片 sha256）。"""
    step = int(size_mb * 1048576)
    rows = []
    total = os.path.getsize(path)
    with open(path, "rb") as f:
        i = 0
        while True:
            blk = f.read(step)
            if not blk:
                break
            fn = shard_name(name, i)
            with open(os.path.join(OUT, fn), "wb") as o:
                o.write(blk)
            rows.append({"i": i, "name": fn, "size": len(blk),
                         "sha256": sha256_bytes(blk)})
            i += 1
    got = sum(r["size"] for r in rows)
    if got != total:
        raise SystemExit(f"{name} 切片后大小不符 {got} != {total}")
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shard-mb", type=float, default=4.0)
    args = ap.parse_args()

    cfg = json.load(open(CFG, encoding="utf-8"))
    files = cfg["manifest"]["files"]
    os.makedirs(OUT, exist_ok=True)

    total_shards = 0
    total_bytes = 0
    for row in files:
        name = row["name"]
        src = os.path.join(VIDEO, name)
        if not os.path.isfile(src):
            raise SystemExit(f"缺少源文件 {src}（先跑 tools/fetch_videos.py）")
        want = int(row["size"])
        if os.path.getsize(src) != want:
            raise SystemExit(f"{name} 本地大小 {os.path.getsize(src)} != 清单 {want}")
        whole = sha256_file(src)
        if str(row.get("sha256", "")) and whole != row["sha256"]:
            raise SystemExit(f"{name} 本地哈希与清单不符，拒绝切片")
        row["sha256"] = whole
        row["shard"] = int(args.shard_mb * 1048576)
        row["shards"] = cut(src, name, args.shard_mb)
        total_shards += len(row["shards"])
        total_bytes += want
        print(f"  {name:16s} {want/1048576:7.2f}MB -> {len(row['shards']):2d} 片")

    cfg["manifest"]["base"] = BASE_V2
    cfg["manifest"]["base_v1"] = BASE_V1
    cfg["manifest"]["shard"] = int(args.shard_mb * 1048576)
    # 分片源就位后，L3 引导用的第三方下载器信息
    exe = os.path.join(ROOT, "bin", "aria2c.exe")
    if os.path.isfile(exe):
        cfg["manifest"]["downloader"] = {
            "name": "aria2c.exe",
            "size": os.path.getsize(exe),
            "sha256": sha256_file(exe),
            "version": "1.37.0",
            "license": "GPLv2",
        }
    with open(CFG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"[done] {len(files)} 个文件 / {total_shards} 片 / {total_bytes/1048576:.1f}MB")


if __name__ == "__main__":
    sys.exit(main())
