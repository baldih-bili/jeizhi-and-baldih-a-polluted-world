# -*- coding: utf-8 -*-
"""一次性发版脚本：游戏 v1.6（内部 7.27）→ Gitee Release。

token 从环境变量 GITEE_TOKEN 读取，不写入任何文件。
用法：GITEE_TOKEN=xxx python tools/release_v12_gitee.py
"""
import json, os, sys, urllib.parse, urllib.request, urllib.error

TAG = "v1.6"
NAME = "RBMK显示屏-临界值班 v1.6"
OWNER = "baldih"
REPO = "jeizhi-and-baldih-a-polluted-world"
API = f"https://gitee.com/api/v5/repos/{OWNER}/{REPO}"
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
        (os.path.join(ROOT, "dist", "RBMK显示屏.exe"), "RBMK-Monitor-v1.6.exe"),
        (os.path.join(ROOT, "RBMK显示屏-源码.zip"), "RBMK-Monitor-v1.6-source.zip"),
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
