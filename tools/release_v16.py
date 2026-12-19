# -*- coding: utf-8 -*-
"""一次性发版脚本：游戏 v1.6（内部 7.27）bug 修复版 → GitHub Release。

token 从环境变量 GH_TOKEN 读取，不写入任何文件。
用法：GH_TOKEN=xxx python tools/release_v12.py
"""
import json, os, sys, urllib.request, urllib.error

TAG = "v1.6"
NAME = "RBMK显示屏-临界值班 v1.6"
REPO = "baldih-bili/jeizhi-and-baldih-a-polluted-world"
API = f"https://api.github.com/repos/{REPO}"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

NOTES = """RBMK显示屏-临界值班 v1.6（内部版本 7.27）

修复主线卡关与指引：
- 冷却液室加返回核心室出口（此前 exit=None，开完泵后无路可走、温度还在涨，永久卡关）
- 主线任务从 8 步补全到 11 步：新增「进入核心室」「等待护盾归零」「执行引爆手续切断热源」「开泵降温至安全线」——此前只写「完成关停序列」，玩家不知道要先引爆
- 反应堆阶段变化转成任务 flag，任务日志能正确勾选引爆步骤
- HUD 加关机阶段指引：紧急关机时提示「回核心室终端执行引爆手续」，引爆后提示「去冷却液室开泵降温」
- 区域 BOSS 提示改为显示方位与距离（此前只写「Boss 未清」，玩家找不到）
- 注：BOSS 的 2/3 阶段需要打掉血量才会触发；v1.5 的防辐射钢门已解决打不到核心室 BOSS 的问题

附件：
- RBMK-Monitor-v1.6.exe（Windows 单文件）
- RBMK-Monitor-v1.6-source.zip（完整源码）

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
        (os.path.join(ROOT, "dist", "RBMK显示屏.exe"), "RBMK-Monitor-v1.6.exe"),
        (os.path.join(ROOT, "RBMK显示屏-源码.zip"), "RBMK-Monitor-v1.6-source.zip"),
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
