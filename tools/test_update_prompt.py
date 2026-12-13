"""更新弹窗自测：启动检查 → 主菜单弹窗 → 下载 → 安装 → 退出（不重启）。

用法：
    .venv\\Scripts\\python.exe tools/test_update_prompt.py
"""

import base64
import inspect
import json
import os
import sys
import tempfile
from types import SimpleNamespace

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402
from src.core.game_state import GameState  # noqa: E402
from src.core import updater as U  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


class FakeUpdater:
    """只实现菜单会用到的接口，避免真去联网。"""

    def __init__(self, state="available"):
        self.enabled = True
        self.state = state
        self.info = SimpleNamespace(version="9.9", size=32 * 1024 * 1024,
                                    notes="这是一条测试更新说明，用来验证弹窗换行与进度显示。",
                                    name="wuran-9.9.exe")
        self.progress = 0.0
        self.calls = []

    @property
    def available(self):
        return self.state in ("available", "downloading", "ready")

    def download_async(self):
        self.calls.append("download")
        self.state = "downloading"
        return True

    def check_async(self):
        self.calls.append("check")
        return True

    def apply_update(self, restart=False):
        self.calls.append(("apply", restart))
        self.state = "latest"
        return True, "更新完成，请重新打开游戏"


def key_event(keycode):
    return pygame.event.Event(pygame.KEYDOWN, key=keycode, unicode="", mod=0)


def press(g, keycode):
    pygame.event.post(key_event(keycode))
    g.handle_events()


def make_game(state="available"):
    g = GameManager()
    g.updater = FakeUpdater(state)
    g.machine.change(GameState.MENU)
    return g, g.machine.states[GameState.MENU]


# ------------------------------------------------------------------ 弹窗出现
def test_auto_popup():
    print("\n[1] 启动查到新版本 → 主菜单自动弹窗")
    g, menu = make_game()
    check("初始未弹窗", not menu.update_modal)
    menu.update(1 / 60)
    check("available → 自动弹窗", menu.update_modal is True, str(menu.update_modal))
    check("焦点在主按钮", menu.update_index == 0)

    menu.update_modal = False          # 模拟点了「稍后」
    menu.update(1 / 60)
    check("本次启动不再自动弹", menu.update_modal is False)
    check("已记录弹过", menu.update_shown is True)

    g.running = False


def test_ready_popup():
    print("\n[2] 下载完成（ready）→ 同样自动弹窗")
    g, menu = make_game("ready")
    menu.update(1 / 60)
    check("ready → 自动弹窗", menu.update_modal is True)
    labels = menu._update_labels()
    check("主按钮文案为安装", "安装" in labels[0], labels[0])
    g.running = False


def test_manual_open():
    print("\n[3] U 键手动打开 / Esc 关闭")
    g, menu = make_game()
    menu.update(1 / 60)
    menu.update_modal = False
    press(g, pygame.K_u)
    check("U 重新打开弹窗", menu.update_modal is True)
    press(g, pygame.K_ESCAPE)
    check("Esc 关闭弹窗", menu.update_modal is False)
    check("Esc 不退出游戏", g.running is True)
    g.running = False


# ------------------------------------------------------------------ 按钮行为
def test_download_button():
    print("\n[4] available → 主按钮开始下载")
    g, menu = make_game("available")
    menu.update(1 / 60)
    press(g, pygame.K_RETURN)
    check("触发下载", "download" in g.updater.calls, str(g.updater.calls))
    check("弹窗保留（看进度）", menu.update_modal is True)
    check("状态转 downloading", g.updater.state == "downloading")
    check("有提示文案", bool(menu.update_msg))
    g.running = False


def test_background_download():
    print("\n[5] downloading → 主按钮「后台下载」关闭弹窗")
    g, menu = make_game("downloading")
    menu.update(1 / 60)
    g.updater.progress = 0.42
    press(g, pygame.K_RETURN)
    check("弹窗关闭", menu.update_modal is False)
    check("下载没被取消（状态仍 downloading）", g.updater.state == "downloading")
    g.running = False


def test_apply_and_quit():
    print("\n[6] ready → 安装后退出，不重启")
    g, menu = make_game("ready")
    menu.update(1 / 60)
    press(g, pygame.K_RETURN)
    check("调用 apply_update(restart=False)",
          ("apply", False) in g.updater.calls, str(g.updater.calls))
    check("进入退出倒计时", menu.update_exit > 0)
    check("倒计时中不接输入", menu._handle_update_event(key_event(pygame.K_RETURN)) is True)
    for _ in range(120):
        menu.update(1 / 60)
        if not g.running:
            break
    check("倒计时结束 → 退出游戏", g.running is False)
    check("退出时没有重启标记", getattr(g, "restart_requested", False) is False)


def test_draw():
    print("\n[7] 三种状态下绘制不崩溃")
    for st in ("available", "downloading", "ready"):
        g, menu = make_game(st)
        menu.update(1 / 60)
        g.updater.progress = 0.5
        try:
            menu._draw_update_modal(g.screen)
            ok = True
        except Exception as e:              # noqa: BLE001
            ok, menu.update_msg = False, repr(e)
        check(f"{st} 绘制正常", ok, menu.update_msg)
        g.running = False


# ------------------------------------------------------------------ 更新器本体
def test_updater_api():
    print("\n[8] apply_update 默认不重启")
    sig = inspect.signature(U.Updater.apply_update)
    check("restart 默认 False", sig.parameters["restart"].default is False,
          str(sig.parameters["restart"].default))
    sig2 = inspect.signature(U.Updater._spawn_helper)
    check("_spawn_helper restart 默认 False",
          sig2.parameters["restart"].default is False)

    src = inspect.getsource(U.Updater._spawn_helper)
    check("助手脚本的重启是条件拼装", "if restart else" in src)


def test_apply_no_restart():
    print("\n[9] 进程内替换：不 Popen、不启动新进程")
    tmp = tempfile.mkdtemp(prefix="wuran_upd_")
    exe = os.path.join(tmp, "RBMK显示屏7.3 - 副本.exe")
    updir = os.path.join(tmp, "update")
    os.makedirs(updir, exist_ok=True)
    new = os.path.join(updir, "wuran-9.9.exe")     # 与真实布局一致：先下到 update/
    with open(exe, "wb") as f:
        f.write(b"OLD" * 100)
    with open(new, "wb") as f:
        f.write(b"NEW" * 100)

    up, real_exe, real_wd = _fake_updater(tmp)
    up.downloaded = new
    U._exe_path = lambda: exe
    U.writable_dir = lambda: tmp
    popped = []
    real_popen = U.subprocess.Popen
    U.subprocess.Popen = lambda *a, **k: popped.append(a)
    try:
        ok, msg = up.apply_update(restart=False)
    finally:
        U.subprocess.Popen = real_popen
        U._exe_path = real_exe
        U.writable_dir = real_wd

    check("替换成功", ok, msg)
    check("没有启动新进程", not popped, str(popped))
    target = os.path.join(tmp, "wuran-9.9.exe")
    check("新包落到下载包同名文件", os.path.exists(target))
    if os.path.exists(target):
        with open(target, "rb") as f:
            check("新文件名里就是新内容", f.read(6) == b"NEWNEW")
    check("旧 exe 不再占用原文件名", not os.path.exists(exe))
    check("旧 exe 留成 .old", os.path.exists(exe + ".old"))
    with open(os.path.join(tmp, "update", "cleanup.json"), encoding="utf-8") as f:
        record = json.load(f)
    check("旧包已记账（下次启动删）", record == [exe + ".old"], str(record))
    check("提示让玩家自己重开", "重新打开" in msg, msg)
    check("状态为 latest", up.state == U.S_LATEST, up.state)

    # 下次启动：cleanup 把旧包删掉
    U.writable_dir = lambda: tmp
    U._exe_path = lambda: target
    try:
        up.cleanup()
    finally:
        U._exe_path = real_exe
        U.writable_dir = real_wd
    check("下次启动清掉了 .old", not os.path.exists(exe + ".old"))
    check("记账文件已删除", not os.path.exists(os.path.join(tmp, "update", "cleanup.json")))


def test_apply_same_name():
    print("\n[9b] 同名包：原地覆盖，不留记账")
    tmp = tempfile.mkdtemp(prefix="wuran_upd2_")
    exe = os.path.join(tmp, "wuran-9.9.exe")
    new = os.path.join(tmp, "wuran-9.9.exe")
    with open(exe, "wb") as f:
        f.write(b"OLD" * 100)
    up, real_exe, real_wd = _fake_updater(tmp)
    # 同名时下载目录不能和 exe 同路径，模拟「下载到 update/ 同名」
    updir = os.path.join(tmp, "update")
    os.makedirs(updir, exist_ok=True)
    new = os.path.join(updir, "wuran-9.9.exe")
    with open(new, "wb") as f:
        f.write(b"NEW" * 100)
    up.downloaded = new

    U._exe_path = lambda: exe
    U.writable_dir = lambda: tmp
    try:
        ok, _msg = up.apply_update(restart=False)
    finally:
        U._exe_path = real_exe
        U.writable_dir = real_wd
    check("同名替换成功", ok)
    with open(exe, "rb") as f:
        check("内容已更新", f.read(6) == b"NEWNEW")
    check("没有多余记账", not os.path.exists(os.path.join(updir, "cleanup.json")))


def _fake_updater(tmp):
    """构造一个不跑网络/配置的 Updater，返回 (实例, 原始 _exe_path, 原始 writable_dir)。"""
    up = U.Updater.__new__(U.Updater)
    up.downloaded = os.path.join(tmp, "wuran-9.9.exe")
    up.state = U.S_IDLE
    up.message = ""
    up.game = None
    return up, U._exe_path, U.writable_dir


def test_helper_script():
    print("\n[10] PowerShell 助手：restart=False 时不拉起游戏")
    up = U.Updater.__new__(U.Updater)
    up.game = None
    captured = []
    real_popen = U.subprocess.Popen
    U.subprocess.Popen = lambda *a, **k: captured.append(a)
    try:
        ok = up._spawn_helper("C:/x/game.exe", "C:/x/new.exe", "C:/x/game.exe.old", restart=False)
    finally:
        U.subprocess.Popen = real_popen
    check("助手可启动", ok is True)
    cmd = captured[0][0] if captured else []
    enc = cmd[cmd.index("-EncodedCommand") + 1] if "-EncodedCommand" in cmd else ""
    script = base64.b64decode(enc).decode("utf-16-le") if enc else ""
    check("脚本不含 Start-Process", "Start-Process" not in script, script[:120])
    check("脚本仍会替换文件", "Move-Item" in script)


def test_settings_row():
    print("\n[11] 设置界面「检查更新」也走不重启路径")
    g, _menu = make_game("ready")
    g.machine.change(GameState.SETTINGS)
    st = g.machine.states[GameState.SETTINGS]
    st.index = len(st._defs()) + 1
    check("定位到更新行", st._is_update_row())
    st._update_action()
    check("调用 apply_update(restart=False)",
          ("apply", False) in g.updater.calls, str(g.updater.calls))
    check("设置里也走延时退出", g.quit_after > 0, str(g.quit_after))
    check("没有立刻硬退", g.running is True)


def test_config_delay():
    print("\n[12] 启动检查延时已下调")
    import json
    with open(os.path.join(ROOT, "data", "update.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    check("check_delay ≤ 1.5s", float(cfg.get("check_delay", 99)) <= 1.5,
          str(cfg.get("check_delay")))
    check("启动检查已开启", bool(cfg.get("check_on_start")))


def main():
    print("=== 更新弹窗自测 ===")
    test_auto_popup()
    test_ready_popup()
    test_manual_open()
    test_download_button()
    test_background_download()
    test_apply_and_quit()
    test_draw()
    test_updater_api()
    test_apply_no_restart()
    test_apply_same_name()
    test_helper_script()
    test_settings_row()
    test_config_delay()
    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        for n in FAIL:
            print("  失败:", n)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
