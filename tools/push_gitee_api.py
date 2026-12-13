#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用 Gitee contents API 批量推送本地 git 仓库的全部文件。

git push 在本机走 HTTPS 会挂死（代理/网络问题），contents API 稳定可用。
token 从环境变量 GITEE_TOKEN 读取，不写入文件。

用法：GITEE_TOKEN=xxx python tools/push_gitee_api.py
"""
from __future__ import annotations
import base64
import concurrent.futures
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OWNER = "baldih"
REPO = "jeizhi-and-baldih-a-polluted-world"
BRANCH = "master"
API = f"https://gitee.com/api/v5/repos/{OWNER}/{REPO}"
GIT = "/mingw64/bin/git"


def token():
    t = os.environ.get("GITEE_TOKEN", "").strip()
    if not t:
        sys.exit("缺少 GITEE_TOKEN")
    return t


def tracked_files():
    # 优先读外部生成的文件清单（git ls-files > /tmp/rbmk_files.txt），
    # 因为 Windows Python 里直接调 MSYS 的 git 路径会失败。
    list_path = os.environ.get("FILE_LIST", "/tmp/rbmk_files.txt")
    if os.path.isfile(list_path):
        return [f.strip() for f in open(list_path, encoding="utf-8") if f.strip()]
    out = subprocess.run(["git", "-C", ROOT, "ls-files"], capture_output=True, text=True, check=True).stdout
    return [f for f in out.splitlines() if f]


def upload(tok, path):
    full = os.path.join(ROOT, path)
    if not os.path.isfile(full):
        return path, "skip-dir"
    try:
        data = open(full, "rb").read()
    except Exception as e:
        return path, f"read-err:{e}"
    url = f"{API}/contents/{urllib.parse.quote(path)}"
    # 先 GET 判断文件是否已存在，并拿到 sha（PUT 更新必须带 sha）
    existing_sha = None
    try:
        with urllib.request.urlopen(f"{url}?access_token={tok}&ref={BRANCH}", timeout=30) as r:
            info = json.load(r)
            if isinstance(info, dict) and info.get("sha"):
                existing_sha = info["sha"]
    except urllib.error.HTTPError:
        pass  # 404 = 文件不存在，稍后 POST 创建
    except Exception:
        pass

    payload = {
        "access_token": tok,
        "content": base64.b64encode(data).decode(),
        "message": "import from local repo",
        "branch": BRANCH,
    }
    if existing_sha:
        payload["sha"] = existing_sha
    method = "PUT" if existing_sha else "POST"
    body = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Content-Type": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return path, "updated" if existing_sha else "ok"
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "replace")
            if attempt == 2:
                return path, f"fail:{e.code}:{msg[:80]}"
            time.sleep(1 + attempt)
        except Exception as e:
            if attempt == 2:
                return path, f"err:{str(e)[:80]}"
            time.sleep(1 + attempt)
    return path, "unknown"


def main():
    tok = token()
    files = tracked_files()
    print(f"待上传 {len(files)} 个文件", flush=True)
    ok = fail = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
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
