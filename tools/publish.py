#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一键发布：建远程仓库 → push 源码 → 建 Release → 上传 exe + 源码 zip。

支持 GitHub 与 Gitee，凭据只从环境变量读取，不写入任何文件：
  GitHub : GH_TOKEN       （需要 repo 权限）
  Gitee  : GITEE_TOKEN    （需要 projects + releases 权限）

用法：
  # GitHub
  GH_TOKEN=xxx python tools/publish.py --platform github --owner <你的用户名> --repo rbmk-monitor --version 18.6.2
  # Gitee
  GITEE_TOKEN=xxx python tools/publish.py --platform gitee --owner <你的用户名> --repo rbmk-monitor --version 18.6.2

说明：
  - 仓库默认公开；首次运行会创建仓库并 push 当前分支。
  - Release 附件：dist/RBMK显示屏-临界值班.exe + RBMK显示屏-源码.zip。
  - 若仓库已存在会跳过创建；若 release 已存在会复用。
"""
from __future__ import annotations
import argparse
import json
import mimetypes
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(ROOT, "dist", "RBMK显示屏-临界值班.exe")
SRC_ZIP = os.path.join(ROOT, "RBMK显示屏-源码.zip")


def req(method, url, data=None, headers=None, token=None, timeout=120, json_body=False):
    h = dict(headers or {})
    if token:
        h["Authorization"] = "Bearer " + token
    if data is not None and isinstance(data, dict):
        if json_body:
            data = json.dumps(data).encode()
            h["Content-Type"] = "application/json"
        else:
            data = urllib.parse.urlencode(data).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
    r = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(body) if body.strip().startswith(("{", "[")) else body)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


# ---------------------------------------------------------------- GitHub
def gh_repo(owner, repo, token, private=False):
    st, b = req("GET", f"https://api.github.com/repos/{owner}/{repo}", token=token)
    if st == 200:
        print(f"[github] 仓库已存在")
        return
    st, b = req("POST", "https://api.github.com/user/repos",
                {"name": repo, "private": private, "description":
                 "RBMK-1000 反应堆临界值班模拟（HBM NTM 深度模拟 + 三层授权）"},
                token=token, json_body=True)
    if st not in (200, 201):
        sys.exit(f"[github] 建仓库失败 {st}: {str(b)[:300]}")
    print("[github] 仓库已创建")


def gh_release(owner, repo, tag, name, notes, token, assets):
    st, rel = req("GET", f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}", token=token)
    if st != 200:
        st, rel = req("POST", f"https://api.github.com/repos/{owner}/{repo}/releases",
                      {"tag_name": tag, "name": name, "body": notes, "draft": False,
                       "prerelease": False}, token=token, json_body=True)
        if st not in (200, 201):
            sys.exit(f"[github] 建 release 失败 {st}: {str(rel)[:300]}")
    print(f"[github] release id={rel['id']}")
    upload_url = rel["upload_url"].split("{")[0]
    for path in assets:
        if not os.path.isfile(path):
            print(f"[github] 跳过不存在的文件 {path}")
            continue
        fname = urllib.parse.quote(os.path.basename(path))
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        with open(path, "rb") as f:
            content = f.read()
        st, r = req("POST", f"{upload_url}?name={fname}", content,
                    {"Content-Type": ctype}, token=token, timeout=600)
        if st not in (200, 201):
            print(f"[github] 上传失败 {fname} {st}: {str(r)[:200]}")
        else:
            print(f"[github] 上传 ok: {fname} ({len(content)/1048576:.1f} MB)")


# ---------------------------------------------------------------- Gitee
def gitee_repo(owner, repo, token, private=False):
    st, b = req("GET", f"https://gitee.com/api/v5/repos/{owner}/{repo}", token=None)
    if st == 200:
        print("[gitee] 仓库已存在")
        return
    st, b = req("POST", "https://gitee.com/api/v5/user/repos",
                {"access_token": token, "name": repo, "private": private,
                 "description": "RBMK-1000 反应堆临界值班模拟（HBM NTM 深度模拟 + 三层授权）"},
                token=None)
    if st not in (200, 201):
        sys.exit(f"[gitee] 建仓库失败 {st}: {str(b)[:300]}")
    print("[gitee] 仓库已创建")


def gitee_release(owner, repo, tag, name, notes, token, assets):
    api = f"https://gitee.com/api/v5/repos/{owner}/{repo}"
    st, rel = req("GET", f"{api}/releases/tags/{tag}?access_token={token}")
    if st != 200:
        st, rel = req("POST", f"{api}/releases",
                      {"access_token": token, "tag_name": tag, "name": name,
                       "body": notes, "target_commitish": "master", "prerelease": False})
        if st not in (200, 201):
            sys.exit(f"[gitee] 建 release 失败 {st}: {str(rel)[:300]}")
    print(f"[gitee] release id={rel['id']}")
    for path in assets:
        if not os.path.isfile(path):
            print(f"[gitee] 跳过不存在的文件 {path}")
            continue
        fname = os.path.basename(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        boundary = "----rbmk" + str(int(time.time()))
        with open(path, "rb") as f:
            content = f.read()
        parts = [
            (f"--{boundary}\r\nContent-Disposition: form-data; name=\"access_token\"\r\n\r\n{token}\r\n").encode(),
            (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{fname}\"\r\nContent-Type: {ctype}\r\n\r\n").encode(),
            content,
            f"\r\n--{boundary}--\r\n".encode(),
        ]
        st, r = req("POST", f"{api}/releases/{rel['id']}/attach_files", b"".join(parts),
                    {"Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=600)
        if st not in (200, 201):
            print(f"[gitee] 上传失败 {fname} {st}: {str(r)[:200]}")
        else:
            print(f"[gitee] 上传 ok: {fname} ({len(content)/1048576:.1f} MB)")


def git(args):
    cmd = ["git", "-C", ROOT] + args
    r = subprocess.run(cmd, text=True, capture_output=True)
    if r.returncode != 0:
        sys.exit(f"git 失败: {' '.join(cmd)}\n{r.stderr[:400]}")
    return r.stdout.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", choices=("github", "gitee"), required=True)
    ap.add_argument("--owner", required=True, help="用户名/组织名")
    ap.add_argument("--repo", required=True, help="仓库名")
    ap.add_argument("--version", required=True, help="版本号，如 18.6.2")
    ap.add_argument("--private", action="store_true", help="私有仓库（默认公开）")
    ap.add_argument("--notes", default="", help="Release 说明文本")
    args = ap.parse_args()

    token = os.environ.get("GH_TOKEN" if args.platform == "github" else "GITEE_TOKEN", "").strip()
    if not token:
        sys.exit(f"缺少环境变量 {'GH_TOKEN' if args.platform == 'github' else 'GITEE_TOKEN'}")

    tag = "v" + args.version.lstrip("v")
    notes = args.notes or (
        "RBMK-1000 反应堆临界值班模拟\n\n"
        "- HBM RBMK 深度模拟（中子通量/反应性曲线/氙毒/热工/蒸汽通道）\n"
        "- 真实 HBM 贴图 + 15x15 通道图 + AЗ-5 紧急停堆\n"
        "- 余影式角色头顶引导、boss 精简、升温放缓\n"
        "- 三层授权：原作自定义协议 / HBM LGPL-3.0 / 原创 MIT\n\n"
        "署名：基于《被污染的世界》修改 · 原作者 树上的节枝jiezhi\n"
        "HBM 素材来源：github.com/HbmMods/Hbm-s-Nuclear-Tech-GIT (LGPL-3.0)")

    print(f"=== 1/3 建仓库 {args.platform}:{args.owner}/{args.repo} ===")
    if args.platform == "github":
        gh_repo(args.owner, args.repo, token, args.private)
        remote = f"https://{token}@github.com/{args.owner}/{args.repo}.git"
    else:
        gitee_repo(args.owner, args.repo, token, args.private)
        remote = f"https://{token}@gitee.com/{args.owner}/{args.repo}.git"

    print("=== 2/3 push 源码 ===")
    try:
        git(["remote", "remove", args.platform])
    except SystemExit:
        pass
    git(["remote", "add", args.platform, remote])
    branch = git(["branch", "--show-current"]) or "master"
    git(["push", "-u", args.platform, branch])
    # 移除带 token 的 remote，避免明文写进 .git/config
    git(["remote", "set-url", args.platform,
         f"https://{'github.com' if args.platform == 'github' else 'gitee.com'}/{args.owner}/{args.repo}.git"])

    print("=== 3/3 建发行版并上传附件 ===")
    assets = [EXE, SRC_ZIP]
    if args.platform == "github":
        gh_release(args.owner, args.repo, tag, tag, notes, token, assets)
    else:
        gitee_release(args.owner, args.repo, tag, tag, notes, token, assets)
    print("=== 完成 ===")


if __name__ == "__main__":
    main()
