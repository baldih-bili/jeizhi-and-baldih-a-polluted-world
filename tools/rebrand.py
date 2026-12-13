#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""换皮脚本：把《被污染的世界》的显示文案改为 RBMK 题材。
遵守原协议：保留 LICENSE、原作者署名、原项目链接（URL 中的 a-polluted-world 不动）。
只改「显示文案」里的游戏名/地点名，不改玩法逻辑。
"""
import io, os, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 保护段：这些片段绝不替换（署名与链接）
PROTECT = [
    "https://gitee.com/jiezhi-bililbli/a-polluted-world",
    "树上的节枝jiezhi",
]

# 显示文案替换表（长词优先）
REPL = [
    ("被污染的世界", "RBMK显示屏"),
    ("赫利俄斯-9", "RBMK-4号机组"),
    ("赫利俄斯9", "RBMK-4号机组"),
    ("赫利俄斯", "RBMK"),
    ("HELIOS-9", "RBMK-4"),
    ("Helios-9", "RBMK-4"),
]

# 要处理的文件后缀
EXTS = (".py", ".json", ".txt", ".md", ".bat", ".spec", ".yaml", ".yml", ".cfg")

def protect(text, token, marks):
    """把受保护片段替换成占位符，返回 (新文本, 还原表)。"""
    repls = []
    for i, t in enumerate(token):
        ph = "@@PROTECT_%d@@" % i
        if t in text:
            text = text.replace(t, ph)
            repls.append((ph, t))
    return text, repls

def restore(text, repls):
    for ph, t in repls:
        text = text.replace(ph, t)
    return text

changed_files = 0
changed_count = 0
for dp, dn, fn in os.walk(ROOT):
    if ".git" in dp or "tools" in dp.split(os.sep):
        continue
    for name in fn:
        if not name.endswith(EXTS):
            continue
        # README/LICENSE 含署名义务文案，跳过自动替换（单独手工处理）
        if name in ("README.md", "LICENSE"):
            continue
        path = os.path.join(dp, name)
        try:
            text = io.open(path, encoding="utf-8").read()
        except Exception:
            continue
        orig = text
        text, marks = protect(text, PROTECT, None)
        for a, b in REPL:
            if a in text:
                changed_count += text.count(a)
                text = text.replace(a, b)
        text = restore(text, marks)
        if text != orig:
            try:
                io.open(path, "w", encoding="utf-8", newline="").write(text)
                changed_files += 1
            except Exception as e:
                print("写入失败", path, e)

print("替换完成：%d 处，%d 个文件" % (changed_count, changed_files))
