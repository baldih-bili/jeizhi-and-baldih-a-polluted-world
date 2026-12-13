"""把分片素材 + aria2 引导包传到新 Release（默认 `videos-2`）。

素材不进仓、不进 exe，只在 Release 里；这个脚本是「一次性重传」用的，
换素材时重跑 `shard_videos.py` 再来一遍。已存在的同名附件会跳过，所以
中途断了可以续传。

用法：
    set GITEE_TOKEN=xxxx
    python tools/upload_shards.py --tag videos-2
    python tools/upload_shards.py --tag videos-2 --dry   # 只看要传什么
"""

import argparse
import json
import mimetypes
import os
import queue
import sys
import threading
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from gitee_release import API, _request  # noqa: E402

SHARDS = os.path.join(ROOT, "shards")
CFG = os.path.join(ROOT, "data", "video.json")
THREADS = 4

BODY = """## 分片素材包（v7.22 起使用）

Gitee 的附件直链（`foruda.gitee.com`）**按 TCP 连接限速约 1.95 MB/s**，且
**不支持 HTTP Range**，所以单文件无论怎么多线程都上不去。把每个素材切成
4 MiB 的独立分片后，分片之间天然可以并发（16~24 连接 ≈ 30~47 MB/s）。

* 每片都有独立 sha256；拼装后再按整文件 sha256 校验一次；
* 断点续传变成「已完成分片数」，比 Range 靠谱；
* `aria2c.exe` 是引导下载的第三方下载器（GPLv2，随附 COPYING）。

旧版整文件仍在 `videos-1`，作为兜底源保留。
"""


def token():
    t = os.environ.get("GITEE_TOKEN", "").strip()
    if not t:
        sys.exit("缺少环境变量 GITEE_TOKEN")
    return t


def find_release(tag, tok):
    st, body = _request("GET", f"{API}/releases/tags/{urllib.parse.quote(tag)}"
                               f"?access_token={tok}")
    return json.loads(body) if st == 200 else None


def create_release(tag, tok, body):
    payload = urllib.parse.urlencode({
        "access_token": tok, "tag_name": tag, "name": tag,
        "body": body, "target_commitish": "master", "prerelease": "false",
    }).encode()
    st, resp = _request("POST", f"{API}/releases", data=payload,
                        headers={"Content-Type": "application/x-www-form-urlencoded"})
    if st not in (200, 201):
        sys.exit(f"建 release 失败 {st}: {resp[:300]}")
    return json.loads(resp)


def existing(rid, tok):
    names, page = set(), 1
    while page <= 10:
        st, body = _request(
            "GET", f"{API}/releases/{rid}/attach_files?access_token={tok}"
                   f"&per_page=100&page={page}")
        if st != 200:
            break
        rows = json.loads(body)
        if not rows:
            break
        for r in rows:
            names.add(r.get("name", ""))
        if len(rows) < 100:
            break
        page += 1
    return names


def upload(rid, path, filename, tok):
    boundary = "----wuran" + str(int(time.time() * 1000))
    ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    with open(path, "rb") as f:
        content = f.read()
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="access_token"\r\n\r\n'
        f"{tok}\r\n".encode(),
        (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
         f'filename="{filename}"\r\nContent-Type: {ctype}\r\n\r\n').encode(),
        content,
        f"\r\n--{boundary}--\r\n".encode(),
    ]
    data = b"".join(parts)
    st, resp = _request("POST", f"{API}/releases/{rid}/attach_files", data=data,
                        headers={"Content-Type":
                                 f"multipart/form-data; boundary={boundary}"},
                        timeout=600)
    return st in (200, 201), f"{st}: {resp[:200]}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="videos-2")
    ap.add_argument("--dry", action="store_true")
    args = ap.parse_args()
    tok = token()

    cfg = json.load(open(CFG, encoding="utf-8"))["manifest"]
    want = []
    for row in cfg["files"]:
        for s in row.get("shards") or []:
            p = os.path.join(SHARDS, s["name"])
            if not os.path.isfile(p):
                sys.exit(f"缺少分片 {p}（先跑 tools/shard_videos.py）")
            want.append((p, s["name"]))
    for extra in ("aria2c.exe", "aria2-LICENSE.txt"):
        p = os.path.join(ROOT, "bin", extra)
        if not os.path.isfile(p):
            sys.exit(f"缺少 {p}")
        want.append((p, extra))

    total = sum(os.path.getsize(p) for p, _n in want)
    print(f"[plan] {len(want)} 个附件 / {total / 1048576:.1f}MB")
    if args.dry:
        return 0

    rel = find_release(args.tag, tok)
    if rel is None:
        print(f"[release] 新建 {args.tag}")
        rel = create_release(args.tag, tok, BODY)
    else:
        print(f"[release] 复用 {args.tag} (id={rel['id']})")
    rid = rel["id"]
    have = existing(rid, tok)
    todo = [(p, n) for p, n in want if n not in have]
    print(f"[plan] 已存在 {len(want) - len(todo)} / 待传 {len(todo)}")

    q = queue.Queue()
    for item in todo:
        q.put(item)
    lock = threading.Lock()
    stat = {"ok": 0, "fail": 0, "bytes": 0}
    t0 = time.time()

    def work():
        while True:
            try:
                p, n = q.get_nowait()
            except queue.Empty:
                return
            ok, msg = False, ""
            for attempt in range(3):
                ok, msg = upload(rid, p, n, tok)
                if ok:
                    break
                time.sleep(1.5 * (attempt + 1))
            with lock:
                if ok:
                    stat["ok"] += 1
                    stat["bytes"] += os.path.getsize(p)
                    print(f"  ok   {n:28s} {os.path.getsize(p) / 1048576:5.1f}MB", flush=True)
                else:
                    stat["fail"] += 1
                    print(f"  FAIL {n:28s} {msg}", flush=True)

    ts = [threading.Thread(target=work, daemon=True) for _ in range(THREADS)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    dt = max(0.1, time.time() - t0)
    print(f"[done] ok={stat['ok']} fail={stat['fail']} "
          f"{stat['bytes'] / 1048576:.1f}MB / {dt:.1f}s "
          f"-> {stat['bytes'] / dt / 1048576:.2f} MB/s")
    print("RELEASE_ID", rid)
    return 0 if stat["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
