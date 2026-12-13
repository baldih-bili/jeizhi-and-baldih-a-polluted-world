"""第五阶段截图：集结区试枪 / 对局菜单 / 旁观等待 / 机关占用提示。

用法： .venv\\Scripts\\python.exe tools\\capture_match2.py
产出： shots/43~46_*.png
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


def pump(games, frames, dt=1 / 60):
    for _ in range(frames):
        for g in games:
            g.update_world(dt)
        for g in games:
            g.lan.update(dt)
        time.sleep(0.0015)


def shot(g, name):
    g.draw()
    pygame.image.save(g.screen, os.path.join(OUT, name))
    print("  保存", name)


def main():
    tcp = int(os.environ.get("WURAN_LAN_PORT", "58821"))
    host, cli = GameManager(), GameManager()
    for g in (host, cli):
        g.config._data["net.json"]["room"]["port"] = tcp
        g.lan.room_port = tcp
    host.lan.nickname_override = "渡鸦"
    cli.lan.nickname_override = "艾拉"
    host.lan.create_room("第五阶段演示", "")
    cli.lan.join_room({"ip": "127.0.0.1", "port": tcp, "name": "第五阶段演示"}, "")
    for _ in range(400):
        host.lan.update(1 / 60)
        cli.lan.update(1 / 60)
        if cli.lan.client.is_joined:
            break
        time.sleep(0.01)
    for g in (host, cli):
        g.start_new_game(tutorial=False, switch_state=False, warmup_region="arena")
        g.machine.change(GameState.PLAYING)
        g.log.visible = True
    host.lan.enter_match()
    cli.lan.enter_match()

    print("[1] 集结区：两人对峙")
    cli.player.x = host.player.x + 150
    cli.player.y = host.player.y - 40
    pump([host, cli], 40)
    host.player.aim_angle = 0.0
    host.weapon.current = 1
    host.weapon.cooldown = 0.0
    host.weapon.bloom = 0.0
    host.weapon.try_fire(0.0)
    for _ in range(3):
        host.weapon.update(1 / 60)
        host._resolve_bullet_hits()
        host.lan.update(1 / 60)
        cli.lan.update(1 / 60)
        cli.update_world(1 / 60)
    host.draw()
    pygame.image.save(host.screen, os.path.join(OUT, "43_arena_pvp.png"))
    print("  保存 43_arena_pvp.png")

    print("[2] 对局菜单（世界仍在跑）")
    host.machine.change(GameState.MATCH_MENU)
    host.draw()
    pygame.image.save(host.screen, os.path.join(OUT, "44_match_menu.png"))
    host.machine.change(GameState.PLAYING)

    print("[3] 困难难度下的旁观等待")
    host.lan.begin_real_match()
    pump([host, cli], 50)
    host.lan.set_difficulty("hard")
    pump([host, cli], 20)
    cli.lan.request_advance()
    pump([host, cli], 30)
    cli.draw()
    pygame.image.save(cli.screen, os.path.join(OUT, "45_spectate.png"))
    print("  保存 45_spectate.png（客户端视角）")

    print("[4] 机关被队友占用")
    host.lan.request_advance()
    pump([host, cli], 50)
    # 现在在冷却水渠（阀门），客户端占用，房主站在机关旁看提示
    pz = cli.puzzles.puzzles[0] if cli.puzzles.puzzles else None
    if pz is not None:
        cli.lan.puzzle_busy_set(pz.id, True)
        host_pz = next((p for p in host.puzzles.puzzles if p.id == pz.id), None)
        if host_pz is not None:
            host.player.x, host.player.y = host_pz.x + 20, host_pz.y + 10
            host.camera.snap(host.player.x, host.player.y)
        pump([host, cli], 30)
        host.player.x, host.player.y = host_pz.x + 20, host_pz.y + 10 if host_pz else 0
        host.update_world(1 / 60)
        host.draw()
        pygame.image.save(host.screen, os.path.join(OUT, "46_puzzle_busy.png"))
        print("  保存 46_puzzle_busy.png")

    host.lan.shutdown()
    cli.lan.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
