# -*- coding: utf-8 -*-
"""一次性发版脚本：游戏 v1.4（内部 7.25）→ Gitee Release。

token 从环境变量 GITEE_TOKEN 读取，不写入任何文件。
用法：GITEE_TOKEN=xxx python tools/release_v12_gitee.py
"""
import json, os, sys, urllib.parse, urllib.request, urllib.error

TAG = "v1.4"
NAME = "RBMK显示屏-临界值班 v1.4"
OWNER = "baldih"
REPO = "jeizhi-and-baldih-a-polluted-world"
API = f"https://gitee.com/api/v5/repos/{OWNER}/{REPO}"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

NOTES = """RBMK显示屏-临界值班 v1.4（内部版本 7.25）

修复：
- 主线BOSS未生成：turbine_hall / greenhouse_dome / reactor_ring 此前都没有 boss 字段，任务要求击败的涡轮藤蔓、孢子母体、辐射巨兽从未加载渲染；现已配好，进对应区域即出现
- 核心室最终门禁加 C 键刷卡通关：持有 A 级权限卡时按 C 直接开门（剧情设定「门禁认卡不认人」），密码 414709 仍是备用解法，界面已提示

附件：
- RBMK-Monitor-v1.4.exe（Windows 单文件）
- RBMK-Monitor-v1.4-source.zip（完整源码）

基于《被污染的世界》二次创作，原作者 树上的节枝jiezhi。仅供游戏娱乐。
"""


def tok():
    t = os.environ.get("GITEE_TOKEN", "").strip()
    if not t:
        sys.exit("缺少环境变量 GITEE_TOKEN")
    return t


def req(method, url, data=None, headers=None, timeout=120):
    r = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def main():
    t = tok()
    st, body = req("GET", f"{API}/releases/tags/{TAG}?access_token={t}")
    # Gitee 对不存在的 tag 返回 200 + 空 body / null（不是 404），必须判空
    rel = None
    if st == 200 and body.strip():
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict) and parsed.get("id"):
                rel = parsed
        except ValueError:
            pass
    if rel is not None:
        print(f"[release] 已存在 tag={TAG} id={rel['id']}")
    else:
        payload = urllib.parse.urlencode({
            "access_token": t, "tag_name": TAG, "name": NAME, "body": NOTES,
            "target_commitish": "master", "prerelease": "false",
        }).encode()
        st, body = req("POST", f"{API}/releases", payload,
                       {"Content-Type": "application/x-www-form-urlencoded"})
        if st != 201:
            sys.exit(f"[release] 创建失败 HTTP {st}: {body[:300]}")
        rel = json.loads(body)
        print(f"[release] 已创建 tag={TAG} id={rel['id']}")

    files = [
        (os.path.join(ROOT, "dist", "RBMK显示屏.exe"), "RBMK-Monitor-v1.4.exe"),
        (os.path.join(ROOT, "RBMK显示屏-源码.zip"), "RBMK-Monitor-v1.4-source.zip"),
    ]
    for path, label in files:
        if not os.path.isfile(path):
            sys.exit(f"[附件] 文件不存在: {path}")
        size = os.path.getsize(path)
        # Gitee release 对象里可能带 assets 列表，先查重
        st, body = req("GET", f"{API}/releases/{rel['id']}?access_token={t}")
        cur = json.loads(body) if st == 200 else {}
        if any((a.get("name") == label) for a in (cur.get("assets") or [])):
            print(f"[附件] 已存在，跳过: {label}")
            continue
        # Gitee 上传附件用 multipart/form-data
        boundary = "----rbmkboundary"
        with open(path, "rb") as f:
            content = f.read()
        part = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="access_token"\r\n\r\n{t}\r\n'
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{label}"\r\n'
            f"Content-Type: application/octet-stream\r\n\r\n"
        ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
        st, body = req("POST", f"{API}/releases/{rel['id']}/attach_files", part,
                       {"Content-Type": f"multipart/form-data; boundary={boundary}"},
                       timeout=600)
        if st not in (200, 201):
            sys.exit(f"[附件] 上传失败 {label} HTTP {st}: {body[:300]}")
        print(f"[附件] 已上传 {label} ({size/1048576:.1f} MB)")

    print(f"[完成] https://gitee.com/{OWNER}/{REPO}/releases/tag/{TAG}")


if __name__ == "__main__":
    main()
