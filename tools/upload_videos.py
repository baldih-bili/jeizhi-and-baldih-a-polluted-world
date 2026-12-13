"""把视频素材 + 解码器上传到 Gitee Release（tag 默认 `videos-1`）。

素材文件不进 git 仓库（141MB），单独挂在一个长期不变的 Release 上，
玩家首次启动时由 `src/core/video_assets.py` 按 `data/video.json` 的 manifest 下载。
这份 Release **不随游戏版本变化**，所以只传一次，后续版本继续引用。

用法：
    export GITEE_TOKEN=xxxx
    python tools/upload_videos.py            # 传缺的
    python tools/upload_videos.py --force    # 全部重传
"""

import argparse
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tools"))

import gitee_release as G          # noqa: E402

TAG = "videos-1"
DIR = os.path.join(ROOT, "assets", "video")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default=TAG)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--out", default="", help="把上传后的直链写到这个 json")
    args = ap.parse_args()

    cfg = json.load(open(os.path.join(ROOT, "data", "video.json"), encoding="utf-8"))
    names = [r["name"] for r in cfg["manifest"]["files"]]
    missing = [n for n in names if not os.path.isfile(os.path.join(DIR, n))]
    if missing:
        sys.exit(f"素材不全，先跑 tools/prepare_videos.py：{missing}")

    rel = G.find_release(args.tag)
    if rel is None:
        print(f"[release] 新建 {args.tag}")
        rel = G.create_release(args.tag, args.tag,
                               "联机过场视频与解码器（游戏内首次启动自动下载，勿手动删除）")
    else:
        print(f"[release] 复用 {args.tag} (id={rel['id']})")
    rid = rel["id"]
    have = {a.get("name") for a in (rel.get("assets") or [])}

    urls = {}
    for name in names:
        path = os.path.join(DIR, name)
        if name in have and not args.force:
            print(f"[skip] {name} 已存在")
        else:
            size = os.path.getsize(path) / 1048576.0
            print(f"[upload] {name} {size:.2f} MB")
            asset = G.upload_asset(rid, path, name)
            print(f"[upload] ok → {asset.get('browser_download_url')}")
        urls[name] = (f"https://gitee.com/{G.OWNER}/{G.REPO}"
                      f"/releases/download/{args.tag}/{name}")

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(urls, f, ensure_ascii=False, indent=2)
        print(f"[out] {args.out}")
    print("RELEASE_ID", rid)


if __name__ == "__main__":
    main()
