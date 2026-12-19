"""打包 Windows exe（M14）。

用 PyInstaller 把游戏打成一个单文件 exe，自动附带 data/ 与 assets/。
输出：dist/RBMK显示屏.exe

用法：
    .venv\\Scripts\\python.exe tools\\build_exe.py
"""

import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 对外发行名：RBMK显示屏-临界值班-<对外版本>版.exe（如 -1.7版.exe）
sys.path.insert(0, ROOT)
from src.core.version import PUBLIC_VERSION
NAME = f"RBMK显示屏-临界值班-{PUBLIC_VERSION}版"
PROFILE = os.path.join(ROOT, "data", "player_profile.json")
PROFILE_DEFAULT = '{"nickname": "", "last_room": "", "last_host": "", "created": 0}\n'


def _swap_profile_out():
    """打包前把本机联机档案（昵称 / 上次房间）换成空白默认值。

    player_profile.json 是**玩家自己的档案**，绝不能跟着发行版发出去
    （否则别人解包 exe 就能看到作者本机的昵称）。构建期间临时替换，
    结束后原样恢复本机档案。
    """
    if not os.path.isfile(PROFILE):
        return None
    bak = PROFILE + ".devbak"
    shutil.move(PROFILE, bak)
    with open(PROFILE, "w", encoding="utf-8") as f:
        f.write(PROFILE_DEFAULT)
    return bak


def _restore_profile(bak):
    if bak is None:
        return
    try:
        os.remove(PROFILE)
        shutil.move(bak, PROFILE)
    except OSError as e:                        # noqa: PERF203
        print(f"[Build] 恢复本机联机档案失败：{e}（备份在 {bak}）")


# 这两块是「外置资源」：视频过场 + 独立解码器。
# `--add-data assets` 会把整棵目录塞进 exe，所以构建期间临时挪走，结束后原样放回。
HEAVY_DIRS = ("video", "bin")


def _hide_videos():
    stash = []
    base = os.path.join(ROOT, ".build_stash")
    if os.path.isdir(base):
        shutil.rmtree(base, ignore_errors=True)
    os.makedirs(base, exist_ok=True)
    for name in HEAVY_DIRS:
        src = os.path.join(ROOT, "assets", name)
        if not os.path.isdir(src):
            continue
        dst = os.path.join(base, name)
        shutil.move(src, dst)
        n = len(os.listdir(dst))
        size = sum(os.path.getsize(os.path.join(dst, f))
                   for f in os.listdir(dst)) / 1048576.0
        print(f"[Build] 外置资源 assets/{name} 已暂时移出（{n} 个文件 / {size:.0f}MB）")
        stash.append((src, dst))
    return stash


def _restore_videos(stash):
    for src, dst in stash or []:
        try:
            if os.path.isdir(src):
                shutil.rmtree(src, ignore_errors=True)
            shutil.move(dst, src)
        except OSError as e:                    # noqa: PERF203
            print(f"[Build] 恢复 assets 目录失败：{e}（备份在 {dst}）")
    base = os.path.join(ROOT, ".build_stash")
    shutil.rmtree(base, ignore_errors=True)


def _stage_ffmpeg():
    """把解码器放进 assets/bin/，跟着 --add-data assets 一起进包。

    没有它，联机视频演出就播不了（游戏会优雅回退到原演出）。
    """
    try:
        import imageio_ffmpeg
        src = imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as e:                      # noqa: BLE001
        print(f"[Build] 找不到 ffmpeg，跳过：{e}")
        return None
    d = os.path.join(ROOT, "assets", "bin")
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, "ffmpeg.exe")
    if not os.path.isfile(dst) or os.path.getsize(dst) != os.path.getsize(src):
        shutil.copy2(src, dst)
        print(f"[Build] 已内置解码器 → {os.path.relpath(dst, ROOT)}")
    return dst


def main():
    os.chdir(ROOT)
    bak = _swap_profile_out()
    stash = _hide_videos()
    try:
        # 解码器不内置：ffmpeg.exe 有 77MB，塞进 onefile 会让 exe 从 31MB 涨到 105MB
        # （超过 Release 附件上限，且每次启动都要解压）。它跟视频一起走首次下载。
        rc = _run_pyinstaller()
    finally:
        _restore_videos(stash)
        _restore_profile(bak)
    return rc


def _run_pyinstaller():
    # 优先用当前解释器自带的 PyInstaller（sys.executable -m PyInstaller）。
    # 本机没有 .venv，PATH 里的 python 也没装 PyInstaller，只有 Python314 有；
    # 用 -m 方式可以让「用哪个 python 跑本脚本，就用哪个的 PyInstaller」。
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", NAME,
        "--add-data", f"data{os.pathsep}data",
        "--add-data", f"assets{os.pathsep}assets",
        # 仅打包游戏运行所需：排除仅在美术/音频生成脚本里用到的库
        "--exclude-module", "PIL",
        "--exclude-module", "numpy",
        "--exclude-module", "tkinter",
        "--exclude-module", "unittest",
        # imageio_ffmpeg 自带 100MB 的 ffmpeg.exe：只在开发机当兜底，
        # 发行包里由玩家首次启动下载（ffmpeg.zip），不能跟着 exe 走
        "--exclude-module", "imageio_ffmpeg",
        "--exclude-module", "imageio",
        "main.py",
    ]
    print("[Build] PyInstaller 命令：\n  " + " ".join(cmd))
    rc = subprocess.call(cmd)
    if rc != 0:
        print(f"[Build] 失败，退出码 {rc}")
        return rc
    out = os.path.join(ROOT, "dist", f"{NAME}.exe")
    if os.path.exists(out):
        size = os.path.getsize(out) / (1024 * 1024)
        print(f"[Build] 完成 → {out}  ({size:.1f} MB)")
    else:
        print("[Build] 未找到输出 exe，请检查 dist/")
    # 清理中间产物
    for d in ("build", f"{NAME}.spec"):
        p = os.path.join(ROOT, d)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
