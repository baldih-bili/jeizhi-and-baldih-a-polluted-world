"""打一个干净的源码提交包（排除可再生成产物与本地环境）。

用法：
    .venv\\Scripts\\python.exe tools\\make_source_zip.py

产物：项目根目录 `RBMK显示屏-源码.zip`，内部顶层目录同名。
包内额外生成「运行说明.txt」与「启动游戏.bat」，方便评委机器直接开跑。
"""

import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "RBMK显示屏-源码.zip")
TOP = "RBMK显示屏-源码"

# 顶层条目：文件直接收，目录递归收
INCLUDE_FILES = [
    "main.py",
    "requirements.txt",
    "run.bat",
    "README.md",
    "RBMK显示屏.spec",
    # 三层授权全文：分发源码必须附带（原作协议 / LGPL / MIT）
    "LICENSE.txt",
    "HBM_LICENSE.txt",
    "HBM_LICENSE.LESSER.txt",
    "LICENSE.MIT.txt",
]
INCLUDE_DIRS = ["src", "data", "assets", "tools", "docs"]

# 任意层级都跳过的目录名
SKIP_DIRS = {
    "__pycache__", ".venv", "venv", ".git", ".idea", ".vscode",
    "dist", "build", "saves", "smoke_out", ".workbuddy", ".pytest_cache",
}
# 任意层级都跳过的后缀
SKIP_EXT = {".pyc", ".pyo", ".zip", ".log", ".tmp"}
# 按文件名跳过：本地个人数据（昵称、存档、自检报告），交付时不该带上
SKIP_NAMES = {"player_profile.json", "selftest_report.txt"}

RUN_TXT = """《RBMK显示屏》· 源码运行说明
=====================================

【环境】
Python 3.12（务必 3.12：3.13 的 pygame 预编译包在部分 Windows 上会报
"import pygame.base → DLL load failed"）
Windows 10 / 11，64 位。

【安装依赖】（国内建议用清华源）
    pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

【启动】
    python main.py
也可以直接双击「启动游戏.bat」。

【操作】
WASD 移动 / 鼠标瞄准 / 左键射击 / R 换弹 / 1 2 3 切枪
E 交互（NPC、机关、门；附近有多个目标时用滚轮切换）
N 工作台（武器改装）  I 背包  J 日志  M 大地图  Z 小地图缩放  Q 扫描
F3 调试面板  F5 热重载数值  F9 快速存档  F10 快速读档

【目录】
main.py            入口
src/core           主循环、相机、场景、状态机、存档
src/entities       玩家、敌人、Boss、子弹、掉落物、NPC
src/systems        辐射、污染、武器、改装、机关、寻路、对话、任务、商店
src/ui             HUD、小地图、调试面板、贴图缓存
src/world          地图生成与区域管理
src/audio          程序化音效合成
src/net            局域网联机（协议 / 发现 / 房主 / 客户端，C-S 架构）
data/              全部数值与文本（JSON），改完游戏内按 F5 立即生效
assets/            贴图与音频（均由 tools/ 下的脚本程序化生成，无外部素材）
tools/             资源生成脚本 + headless 自动测试 + 打包脚本
docs/              演示讲解稿

【自检】
    python tools\\smoke_test.py
headless 跑完 15 张地图与全部界面，截图输出到 smoke_out/；
全部通过时退出码为 0，有失败会打印 FAIL 并以非 0 退出。

【说明】
本作为虚构科幻题材，游戏内的反应堆操作均为玩法设计，
不涉及任何现实核设施的参数、流程或可操作指导。
"""

BAT = """@echo off
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\\Scripts\\python.exe" (
    ".venv\\Scripts\\python.exe" main.py
) else (
    python main.py
)
if errorlevel 1 pause
"""


def skipped(name):
    if name in SKIP_NAMES:
        return True
    return os.path.splitext(name)[1].lower() in SKIP_EXT


def walk(base):
    """产出 (绝对路径, 包内相对路径)。"""
    for name in sorted(os.listdir(base)):
        full = os.path.join(base, name)
        if os.path.isdir(full):
            if name in SKIP_DIRS:
                continue
            for item in walk(full):
                yield item
        else:
            if skipped(name):
                continue
            yield full


def main():
    if os.path.exists(OUT):
        os.remove(OUT)

    entries = []  # (绝对路径, 包内路径)
    for f in INCLUDE_FILES:
        p = os.path.join(ROOT, f)
        if os.path.isfile(p):
            entries.append((p, f))
        else:
            print("  [跳过] 缺失顶层文件:", f)
    for d in INCLUDE_DIRS:
        p = os.path.join(ROOT, d)
        if not os.path.isdir(p):
            print("  [跳过] 缺失目录:", d)
            continue
        for full in walk(p):
            rel = os.path.relpath(full, ROOT).replace("\\", "/")
            entries.append((full, rel))

    raw = sum(os.path.getsize(p) for p, _ in entries)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for full, rel in entries:
            z.write(full, f"{TOP}/{rel}")
        # 两个便利文件直接写字符串
        z.writestr(f"{TOP}/运行说明.txt", "\ufeff" + RUN_TXT.replace("\n", "\r\n"))
        z.writestr(f"{TOP}/启动游戏.bat", BAT.replace("\n", "\r\n"))

    size = os.path.getsize(OUT)
    n = len(entries) + 2
    print(f"已生成：{OUT}")
    print(f"  文件数 {n}  原始 {raw / 1048576:.1f} MB  →  压缩后 {size / 1048576:.1f} MB")
    # 分类统计
    kinds = {}
    for _, rel in entries:
        k = rel.split("/")[0] if "/" in rel else "(根目录)"
        kinds[k] = kinds.get(k, 0) + 1
    for k in sorted(kinds):
        print(f"    {k:12s} {kinds[k]:4d}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
