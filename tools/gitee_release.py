"""Gitee 发行版发布助手：建 release → 上传附件（ASCII 文件名）。

用法：
    set GITEE_TOKEN=xxxx
    python tools/gitee_release.py --version 7.4 --exe dist/wuran-7.4.exe --notes notes.md

凭据只从环境变量 GITEE_TOKEN 读取，不写入任何文件。
"""

import argparse
import json
import mimetypes
import os
import sys
import time
import urllib.parse
import urllib.request

OWNER = "jiezhi-bililbli"
REPO = "a-polluted-world"
API = f"https://gitee.com/api/v5/repos/{OWNER}/{REPO}"


def _token():
    t = os.environ.get("GITEE_TOKEN", "").strip()
    if not t:
        sys.exit("缺少环境变量 GITEE_TOKEN")
    return t


def _request(method, url, data=None, headers=None, timeout=120):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read().decode("utf-8", "replace")
            return r.status, body
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def find_release(tag):
    tok = _token()
    url = f"{API}/releases/tags/{urllib.parse.quote(tag)}?access_token={tok}"
    st, body = _request("GET", url)
    if st == 200:
        return json.loads(body)
    return None


def create_release(tag, name, body):
    tok = _token()
    payload = urllib.parse.urlencode({
        "access_token": tok,
        "tag_name": tag,
        "name": name,
        "body": body,
        "target_commitish": "master",
        "prerelease": "false",
    }).encode()
    st, resp = _request("POST", f"{API}/releases",
                        data=payload,
                        headers={"Content-Type": "application/x-www-form-urlencoded"})
    if st not in (200, 201):
        sys.exit(f"建 release 失败 {st}: {resp}")
    return json.loads(resp)


def upload_asset(release_id, path, filename):
    tok = _token()
    boundary = "----wuran" + str(int(time.time()))
    ctype = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    with open(path, "rb") as f:
        content = f.read()
    parts = []
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"access_token\"\r\n\r\n{tok}\r\n".encode())
    parts.append(
        (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
         f"Content-Type: {ctype}\r\n\r\n").encode())
    parts.append(content)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    data = b"".join(parts)
    url = f"{API}/releases/{release_id}/attach_files"
    st, resp = _request("POST", url, data=data, headers={
        "Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=600)
    if st not in (200, 201):
        sys.exit(f"上传附件失败 {st}: {resp[:400]}")
    return json.loads(resp)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--tag", default="")
    ap.add_argument("--exe", required=True)
    ap.add_argument("--notes", default="")
    ap.add_argument("--name", default="")
    args = ap.parse_args()

    tag = args.tag or f"v{args.version}"
    name = args.name or tag
    notes = ""
    if args.notes and os.path.isfile(args.notes):
        notes = open(args.notes, encoding="utf-8").read()
    elif args.notes:
        notes = args.notes

    rel = find_release(tag)
    if rel is None:
        print(f"[release] 新建 {tag}")
        rel = create_release(tag, name, notes)
    else:
        print(f"[release] 已存在 {tag} (id={rel.get('id')})，复用")
    rid = rel["id"]
    print(f"[release] id={rid}")

    exe = os.path.abspath(args.exe)
    fname = os.path.basename(exe)
    size = os.path.getsize(exe)
    print(f"[upload] {fname} {size/1048576:.2f} MB")
    asset = upload_asset(rid, exe, fname)
    print(f"[upload] ok → {asset.get('browser_download_url')}")
    print("RELEASE_ID", rid)


if __name__ == "__main__":
    main()
