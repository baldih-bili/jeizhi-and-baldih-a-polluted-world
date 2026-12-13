"""视频素材准备：转码 → 提音频 → 回填清单（size / sha256）。

为什么要有这个脚本
------------------
素材源是 2510×1156 的 HEVC 录屏（105s 111MB + 45s 91MB），直接塞进 exe 或
git 仓库都太重。这里统一转成 **1280×590 H.264 + 独立 wav**（窗口只有 1280 宽，
视觉上不丢细节），再把大小与 sha256 写进 `data/video.json` 的 manifest，
由 `src/core/video_assets.py` 在玩家机器上按需下载。

用法：
    # 完整重建（转码 + 音频 + 回填清单）
    python tools/prepare_videos.py --rebuild

    # 只回填清单（已经转好，换了文件想更新哈希）
    python tools/prepare_videos.py

    # 只打印当前素材信息
    python tools/prepare_videos.py --info
"""

import argparse
import hashlib
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "assets", "video")
CFG = os.path.join(ROOT, "data", "video.json")

# 源文件（本机路径，不入仓）
SRC = {
    "mt_start": r"D:\下载\MT启动.mp4",
    "mt_start2": r"D:\下载\Screenrecorder-2026-12-05-15-37-58-636.mp4",
    "mt_shutdown": r"D:\下载\MT进入关机.mp4",
}
# 每段的编码参数：启动动画静态画面多，给更高 CRF；护盾破裂爆炸多，码率留足
CRF = {"mt_start": 18, "mt_start2": 18, "mt_shutdown": 20}
WIDTH = 1280


def ffmpeg():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def run(cmd):
    print("  $", " ".join(os.path.basename(c) if i == 0 else c
                          for i, c in enumerate(cmd)))
    subprocess.run(cmd, check=True)


def probe_duration(path):
    """用 ffmpeg -i 的输出解析总时长（没有 ffprobe 也能用）。"""
    try:
        p = subprocess.run([ffmpeg(), "-hide_banner", "-i", path],
                           capture_output=True, text=True, errors="replace")
        for line in p.stderr.splitlines():
            if "Duration:" in line:
                t = line.split("Duration:")[1].split(",")[0].strip()
                h, m, s = t.split(":")
                return round(int(h) * 3600 + int(m) * 60 + float(s), 2)
    except Exception:
        pass
    return 0.0


def build_one(key):
    src = SRC[key]
    if not os.path.isfile(src):
        print(f"[跳过] 源文件不存在：{src}")
        return False
    mp4 = os.path.join(OUT_DIR, key + ".mp4")
    wav = os.path.join(OUT_DIR, key + ".wav")
    print(f"[{key}] 转码 → {os.path.relpath(mp4, ROOT)}")
    run([ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-i", src,
         "-vf", f"scale={WIDTH}:-2:flags=lanczos",
         "-c:v", "libx264", "-preset", "slow", "-crf", str(CRF[key]),
         "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "128k", "-ac", "1",
         "-movflags", "+faststart", mp4])
    print(f"[{key}] 提取音频 → {os.path.relpath(wav, ROOT)}")
    run([ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-i", src,
         "-vn", "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le", wav])
    return True


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def update_manifest():
    with open(CFG, encoding="utf-8") as f:
        cfg = json.load(f)
    man = cfg.setdefault("manifest", {})
    rows = {r.get("name"): r for r in man.get("files", [])}
    # 非视频附件（ffmpeg.zip）原样靠前，其余按 SRC 顺序重排
    order = [r.get("name") for r in man.get("files", [])
             if str(r.get("name", "")).endswith(".zip")]
    order += [k + ext for k in SRC for ext in (".mp4", ".wav")]
    out = []
    for name in order:
        path = os.path.join(OUT_DIR, name)
        row = dict(rows.get(name) or {"name": name})
        if os.path.isfile(path):
            row["size"] = os.path.getsize(path)
            row["sha256"] = sha256(path)
            # 让玩家知道大概要等多久：字节数由下载器自己算，这里只留大小
        out.append(row)
    man["files"] = out

    for key in SRC:
        mp4 = os.path.join(OUT_DIR, key + ".mp4")
        if os.path.isfile(mp4):
            cfg["videos"][key]["duration"] = probe_duration(mp4)
            cfg["videos"][key]["size"] = [WIDTH, int(round(WIDTH * 590 / 1280))]
    with open(CFG, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print("[清单] data/video.json 已更新")
    for r in out:
        print(f"  {r['name']:20s} {r.get('size', 0)/1048576:7.2f} MB  "
              f"{str(r.get('sha256',''))[:16]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rebuild", action="store_true", help="重新转码（会覆盖）")
    ap.add_argument("--info", action="store_true", help="只打印信息")
    args = ap.parse_args()
    os.makedirs(OUT_DIR, exist_ok=True)

    if args.info:
        for name in sorted(os.listdir(OUT_DIR)):
            p = os.path.join(OUT_DIR, name)
            print(f"{name:22s} {os.path.getsize(p)/1048576:7.2f} MB")
        return 0

    if args.rebuild:
        for key in SRC:
            build_one(key)
    update_manifest()
    return 0


if __name__ == "__main__":
    sys.exit(main())
