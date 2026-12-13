"""第六阶段聊天截图：左侧消息区 / 打开输入框（含输入法待上屏区）。

用法： .venv\\Scripts\\python.exe tools/capture_chat.py
产出： shots/51~52_*.png
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402
from src.core.game_state import GameState  # noqa: E402

OUT = os.path.join(ROOT, "shots")


def frame(games, n, dt=1 / 60):
    for _ in range(n):
        for g in games:
            if g.machine.update_world:
                g.time += dt
                g.update_world(dt)
        for g in games:
            g.machine.update(dt)
            g.lan.update(dt)
            if g.toast_timer > 0:
                g.toast_timer = max(0.0, g.toast_timer - dt)
        time.sleep(0.0015)


def shot(g, name):
    g.draw()
    pygame.image.save(g.screen, os.path.join(OUT, name))
    print("  保存", name)


def main():
    os.makedirs(OUT, exist_ok=True)
    tcp = int(os.environ.get("WURAN_LAN_PORT", "58951"))
    disc = int(os.environ.get("WURAN_LAN_DISC_PORT", "0") or 0)

    host, cli = GameManager(), GameManager()
    for g in (host, cli):
        g.config._data["net.json"]["room"]["port"] = tcp
        if disc:
            g.config._data["net.json"]["discovery"]["port"] = disc
        g.lan.room_port = tcp
    host.lan.nickname_override = "渡鸦"
    cli.lan.nickname_override = "艾拉"
    host.lan.create_room("聊天演示", "")
    cli.lan.join_room({"ip": "127.0.0.1", "port": tcp, "name": "聊天演示"}, "")
    for _ in range(400):
        host.lan.update(1 / 60)
        cli.lan.update(1 / 60)
        if cli.lan.client.is_joined:
            break
        time.sleep(0.01)
    for g in (host, cli):
        g.start_new_game(tutorial=False, switch_state=False, warmup_region="arena")
        g.machine.change(GameState.PLAYING)
    host.lan.enter_match()
    cli.lan.enter_match()
    frame([host, cli], 20)
    host.lan.begin_real_match()
    frame([host, cli], 60)

    host.lan.chat_send("我在控制室，PL 阵列锁定 3 台，别乱碰拉杆")
    frame([host, cli], 10)
    time.sleep(0.2)          # 让过房主的限频窗口（真人打字远慢于此）
    cli.lan.chat_send("收到，我先去冷却液室开泵")
    frame([host, cli], 10)
    host.lan.chat_send("冷却通道还没恢复，先去把阀门打开")
    frame([host, cli], 10)
    time.sleep(0.2)
    cli.lan.chat_send("门锁着，机关在右手边，马上好")
    frame([host, cli], 40)

    # 51：只显示消息列表（聊天框关着）
    shot(cli, "51_chat_list.png")

    # 52：打开输入框 + 输入法组字中（待上屏区必须看得见）
    cli.open_chat()
    cli.chat_input.handle_event(pygame.event.Event(
        pygame.TEXTINPUT, text="来了，我从左边绕"))
    cli.chat_input.handle_event(pygame.event.Event(
        pygame.TEXTEDITING, text="jiguan", start=6, length=0))
    frame([host, cli], 6)
    shot(cli, "52_chat_ime.png")

    # 53：已经打满一整行中文，再组字 —— 组字框不能被裁掉（旧 bug 回归图）
    cli.chat_input.text = "我先把冷却液室的泵全部打开，然后再回控制室看温度"
    cli.chat_input.preedit = "机关"
    cli.chat_input.preedit_caret = 2
    cli.chat_input.ime_source = "imm"
    frame([host, cli], 6)
    shot(cli, "53_chat_ime_long.png")

    # 54：超长组字串放不进输入框 —— 完整内容弹在输入框上方
    long_pre = "jiguanjiguanjiguanjiguanjiguanjiguan"
    cli.chat_input.preedit = long_pre
    cli.chat_input.preedit_caret = len(long_pre)
    frame([host, cli], 6)
    shot(cli, "54_chat_ime_popup.png")

    for g in (host, cli):
        try:
            g.lan.shutdown()
        except Exception:
            pass


if __name__ == "__main__":
    pygame.init()
    main()
