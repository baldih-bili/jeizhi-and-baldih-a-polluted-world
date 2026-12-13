#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 GitHub contents API 批量推送本地 git 仓库全部文件。

git push 在本机对 github.com 不通（代理 502），contents API 可用。
token 从环境变量 GH_TOKEN 读取，不写入文件。

用法：GH_TOKEN=xxx python tools/push_github_api.py
"""
from __future__ import annotations
import base64
import concurrent.futures
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OWNER = "baldih-bili"
REPO = "jeizhi-and-baldih-a-polluted-world"
BRANCH = "main"
API = f"https://api.github.com/repos/{OWNER}/{REPO}"


def token():
    t = os.environ.get("GH_TOKEN", "").strip()
    if not t:
        sys.exit("缺少 GH_TOKEN")
    return t


def auth_req(url, method="GET", data=None, tok=None):
    h = {"Authorization": "Bearer " + tok, "Accept": "application/vnd.github+json"}
    if data is not None:
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=data, method=method, headers=h)
    return urllib.request.urlopen(r, timeout=60)


def upload(tok, path):
    full = os.path.join(ROOT, path)
    if not os.path.isfile(full):
        return path, "skip-dir"
    try:
        data = open(full, "rb").read()
    except Exception as e:
        return path, f"read-err:{e}"
    url = f"{API}/contents/{urllib.parse.quote(path)}"
    def fresh_sha():
        try:
            with auth_req(url + f"?ref={BRANCH}", tok=tok) as r:
                info = json.load(r)
                return info.get("sha") if isinstance(info, dict) else None
        except Exception:
            return None

    sha = fresh_sha()
    payload = {"message": "import from local repo",
               "content": base64.b64encode(data).decode(), "branch": BRANCH}
    for attempt in range(5):
        p = dict(payload)
        if sha:
            p["sha"] = sha
        body = json.dumps(p).encode()
        try:
            with auth_req(url, method="PUT", data=body, tok=tok) as r:
                return path, "updated" if sha else "ok"
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")
            if e.code == 409:      # sha 过期：重新获取后再试
                sha = fresh_sha()
                if attempt == 4:
                    return path, f"conflict:{msg[:60]}"
                time.sleep(1 + attempt)
                continue
            if attempt == 4:
                return path, f"fail:{e.code}:{msg[:80]}"
            time.sleep(1 + attempt)
        except Exception as e:
            if attempt == 4:
                return path, f"err:{str(e)[:80]}"
            time.sleep(1 + attempt)
    return path, "unknown"


def main():
    tok = token()
    list_path = os.environ.get("FILE_LIST", "_gh_files.txt")
    if os.path.isfile(list_path):
        files = [f.strip() for f in open(list_path, encoding="utf-8") if f.strip()]
    else:
        files = [f for f in os.popen(
            'git -c core.quotepath=false ls-files').read().splitlines() if f]
    print(f"待上传 {len(files)} 个文件", flush=True)
    ok = fail = 0
    workers = int(os.environ.get("WORKERS", "5"))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(upload, tok, f): f for f in files}
        for i, fut in enumerate(concurrent.futures.as_completed(futures), 1):
            path, status = fut.result()
            if status in ("ok", "updated", "skip-dir"):
                ok += 1
            else:
                fail += 1
                print(f"  [{status}] {path}", flush=True)
            if i % 50 == 0:
                print(f"进度 {i}/{len(files)} ok={ok} fail={fail}", flush=True)
    print(f"完成: ok={ok} fail={fail}", flush=True)


if __name__ == "__main__":
    main()
