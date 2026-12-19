# -*- coding: utf-8 -*-
"""一次性发版脚本：游戏 v1.4（内部 7.25）bug 修复版 → GitHub Release。

token 从环境变量 GH_TOKEN 读取，不写入任何文件。
用法：GH_TOKEN=xxx python tools/release_v12.py
"""
import json, os, sys, urllib.request, urllib.error

TAG = "v1.4"
NAME = "RBMK显示屏-临界值班 v1.4"
REPO = "baldih-bili/jeizhi-and-baldih-a-polluted-world"
API = f"https://api.github.com/repos/{REPO}"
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
    t = os.environ.get("GH_TOKEN", "").strip()
    if not t:
        sys.exit("缺少环境变量 GH_TOKEN")
    return t


def req(method, url, data=None, headers=None, timeout=120):
    h = {"Authorization": "Bearer " + tok(), "Accept": "application/vnd.github+json"}
    h.update(headers or {})
    r = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def main():
    # 1. 建 release（若已存在则复用）
    st, body = req("GET", f"{API}/releases/tags/{TAG}")
    if st == 200:
        rel = json.loads(body)
        print(f"[release] 已存在 tag={TAG} id={rel['id']}")
    else:
        payload = json.dumps({"tag_name": TAG, "name": NAME, "body": NOTES,
                              "target_commitish": "main", "draft": False,
                              "prerelease": False}).encode()
        st, body = req("POST", f"{API}/releases", payload,
                       {"Content-Type": "application/json"})
        if st != 201:
            sys.exit(f"[release] 创建失败 HTTP {st}: {body[:300]}")
        rel = json.loads(body)
        print(f"[release] 已创建 tag={TAG} id={rel['id']}")

    upload_url = rel["upload_url"].split("{", 1)[0]
    # 2. 上传两个附件（文件名统一 ASCII，沿用 v1.1 命名）
    files = [
        (os.path.join(ROOT, "dist", "RBMK显示屏.exe"), "RBMK-Monitor-v1.4.exe"),
        (os.path.join(ROOT, "RBMK显示屏-源码.zip"), "RBMK-Monitor-v1.4-source.zip"),
    ]
    for path, label in files:
        if not os.path.isfile(path):
            sys.exit(f"[附件] 文件不存在: {path}")
        size = os.path.getsize(path)
        # 已存在同名资产则跳过（避免重复上传）
        st, body = req("GET", f"{API}/releases/{rel['id']}/assets")
        existing = json.loads(body) if st == 200 else []
        if any(a.get("name") == label for a in existing):
            print(f"[附件] 已存在，跳过: {label}")
            continue
        with open(path, "rb") as f:
            data = f.read()
        st, body = req("POST", f"{upload_url}?name={label}", data,
                       {"Content-Type": "application/octet-stream"}, timeout=300)
        if st != 201:
            sys.exit(f"[附件] 上传失败 {label} HTTP {st}: {body[:300]}")
        print(f"[附件] 已上传 {label} ({size/1048576:.1f} MB)")

    print(f"[完成] https://github.com/{REPO}/releases/tag/{TAG}")


if __name__ == "__main__":
    main()
