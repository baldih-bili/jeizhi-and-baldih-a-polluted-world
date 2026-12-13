#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# 本文件为原创新增代码，许可见 LICENSE.MIT.txt；项目其余部分见 LICENSE / HBM_LICENSE。
"""把残留的 DFC（暗核聚变堆）术语换成 RBMK 术语。
只替换玩家可见的显示文案（字符串字面量里的文字），不动内部变量名，
以免破坏玩法逻辑。署名/URL 保护。
"""
import io, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 玩家可见文案映射（长词优先）
REPL = [
    # PL 能源激光（发热源）-> 控制棒功率；引爆 -> 紧急停堆
    ("PL 能源激光", "控制棒功率"),
    ("PL 阵列已引爆（热源清零）", "控制棒已全插入（紧急停堆，热源清零）"),
    ("PL 阵列已引爆", "控制棒已全插入（紧急停堆）"),
    ("PL 无法手动关闭", "控制棒手动释放失效"),
    ("紧急窗口内按 E 引爆 PL", "紧急窗口内按 E 紧急停堆"),
    ("按 E 引爆 PL", "按 E 紧急停堆"),
    ("引爆 PL", "紧急停堆"),
    ("PL 发热", "功率发热"),
    ("PL 可控", "控制棒可控"),
    ("PL ×4", "控制棒 ×4"),
    ("PL×4", "控制棒×4"),
    ("PL 激光", "控制棒"),
    ("PL 阵列", "控制棒阵列"),
    ("PL 每台", "控制棒每台"),
    ("PL 锁死", "控制棒锁死"),
    ("（PL", "（控制棒"),
    ("、PL", "、控制棒"),
    ("SL / PL", "冷却 / 控制棒"),
    ("SL×2", "冷却×2"),
    ("SL ×2", "冷却 ×2"),
    # SL 稳定激光（散热）-> 冷却回路
    ("SL 稳定激光", "冷却回路"),
    ("SL 稳定器", "冷却回路"),
    ("SL 激光", "冷却回路"),
    ("SL 稳定", "冷却回路"),
    ("SL 过载", "冷却过载"),
    ("SL 拉杆", "冷却拉杆"),
    ("SL×", "冷却×"),
    ("SL ", "冷却 "),
    # 英文面板标题
    ("LASER · 激光 SL / PL", "RODS · 控制棒/冷却"),
    ("② LASER", "② RODS"),
    # 发射器/稳定器/核聚变
    ("红色 PL", "红色控制棒"),
    ("蓝色 SL", "蓝色冷却"),
    ("4 台 PL", "4 组控制棒"),
    ("4 道红色 PL", "4 路红色控制棒驱动"),
    ("2 道蓝色 SL", "2 路蓝色冷却"),
    ("发射器", "控制棒驱动机构"),
    ("稳定激光", "冷却回路"),
    ("稳定笼", "冷却笼"),
    ("暗核聚变", "RBMK 石墨慢化"),
    ("聚变", "裂变"),
]
PROTECT = [
    "https://gitee.com/jiezhi-bililbli/a-polluted-world",
    "树上的节枝jiezhi",
    "基于《被污染的世界》修改",
]
EXTS = (".py", ".json", ".txt")
SKIP_DIRS = ("tools", "__pycache__")

nfiles = 0
nrep = 0
for dp, dn, fn in os.walk(ROOT):
    if any(s in dp for s in SKIP_DIRS) or ".git" in dp:
        continue
    for name in fn:
        if not name.endswith(EXTS):
            continue
        path = os.path.join(dp, name)
        try:
            text = io.open(path, encoding="utf-8").read()
        except Exception:
            continue
        orig = text
        marks = []
        for i, p in enumerate(PROTECT):
            ph = "@@P%d@@" % i
            if p in text:
                text = text.replace(p, ph); marks.append((ph, p))
        for a, b in REPL:
            if a in text:
                nrep += text.count(a)
                text = text.replace(a, b)
        for ph, p in marks:
            text = text.replace(ph, p)
        if text != orig:
            io.open(path, "w", encoding="utf-8", newline="").write(text)
            nfiles += 1

print("RBMK术语替换：%d 处 / %d 文件" % (nrep, nfiles))
