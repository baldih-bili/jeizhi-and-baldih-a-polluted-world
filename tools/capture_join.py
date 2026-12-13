"""第六阶段截图：房间设置（两项）/ 阵亡等待 / 中途加入大厅标记 / 界面不暂停。

用法： .venv\\Scripts\\python.exe tools\\capture_join.py
产出： shots/47~50_*.png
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
            if g.toast_timer > 0:        # 主循环里这一句在 run() 里，别忘了同步
                g.toast_timer = max(0.0, g.toast_timer - dt)
        time.sleep(0.0015)


def shot(g, name):
    g.draw()
    pygame.image.save(g.screen, os.path.join(OUT, name))
    print("  保存", name)


def main():
    os.makedirs(OUT, exist_ok=True)
    tcp = int(os.environ.get("WURAN_LAN_PORT", "58921"))
    disc = int(os.environ.get("WURAN_LAN_DISC_PORT", "0") or 0)

    host, cli = GameManager(), GameManager()
    for g in (host, cli):
        g.config._data["net.json"]["room"]["port"] = tcp
        if disc:
            g.config._data["net.json"]["discovery"]["port"] = disc
        g.lan.room_port = tcp
    host.lan.nickname_override = "渡鸦"
    cli.lan.nickname_override = "艾拉"
    host.lan.create_room("第六阶段演示", "")
    cli.lan.join_room({"ip": "127.0.0.1", "port": tcp, "name": "第六阶段演示"}, "")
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
    frame([host, cli], 40)

    # ---- 47 房间设置（难度 + 阵亡处理）
    host.lan.set_death_policy("next_region")
    host.machine.change(GameState.MATCH_MENU)
    host.machine.current.index = 1
    host.machine.current.sub = "settings"
    host.machine.current.set_row = 1
    frame([host, cli], 180)          # 等开场 toast 消失，别压住菜单标题
    shot(host, "47_room_settings.png")

    # ---- 48 阵亡等待（下一张地图复活）
    cli.machine.change(GameState.PLAYING)
    cli.player.health = 1.0
    cli.damage_player(999.0)
    frame([host, cli], 20)
    shot(cli, "48_downed_wait.png")

    # ---- 49 覆盖式界面不暂停世界（背包打开时世界照跑）
    cli.player.health = cli.player.max_health
    cli.lan_downed = False
    cli.machine.change(GameState.INVENTORY)
    frame([host, cli], 30)
    cli.damage_player(6.0)               # 模拟在界面里被打：边框变红
    frame([host, cli], 3)
    shot(cli, "49_overlay_live.png")

    # ---- 50 局域网列表：进行中 → 可中途加入
    lobby = GameManager()
    lobby.config._data["net.json"]["discovery"]["port"] = (
        disc or lobby.config.get("net.json").get("discovery", {}).get("port", 50020))
    lobby.lan.nickname_override = "新人"
    lobby.machine.change(GameState.LAN)
    frame([host, cli, lobby], 150)
    rooms = lobby.lan.rooms()
    print("  发现房间:", [(r.get("name"), r.get("playing")) for r in rooms])
    shot(lobby, "50_lobby_midjoin.png")

    for g in (host, cli, lobby):
        try:
            g.lan.shutdown()
        except Exception:
            pass


if __name__ == "__main__":
    pygame.init()
    main()
