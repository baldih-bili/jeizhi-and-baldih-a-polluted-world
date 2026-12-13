"""拍摄第四阶段：双人同屏 —— 昵称 / 编号箭头 / 顶部状态面板 / 屏幕边缘追踪。

用法：
    .venv\\Scripts\\python.exe tools\\capture_sync.py

用独立端口（51621/51620），不会和正在运行的游戏抢 50021。
截图输出到 shots/ 目录。
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, ROOT)

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402
from src.core.game_state import GameState  # noqa: E402

OUT = os.path.join(ROOT, "shots")
os.makedirs(OUT, exist_ok=True)
DT = 1 / 60.0
TCP = 51621


def pump(games, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        for g in games:
            g.time += DT
            g.update_world(DT)
        for g in games:
            g.lan.update(DT)
        time.sleep(0.003)


def draw(g):
    g.draw()


def shot(g, name):
    pygame.image.save(g.screen, os.path.join(OUT, name))
    print("  ✓", name)


def main():
    print("[0] 起两个实例")
    host = GameManager()
    cli = GameManager()
    host.config._data["net.json"]["room"]["port"] = TCP
    host.lan.room_port = TCP
    host.lan.nickname_override = "玩家"
    cli.lan.nickname_override = "小满"

    ok, err = host.lan.create_room("联机演示", "")
    if not ok:
        print("  ! 开房失败:", err)
        return 1
    cli.lan.join_room({"ip": "127.0.0.1", "port": TCP, "name": "联机演示"}, "")
    for _ in range(240):
        host.lan.update(DT)
        cli.lan.update(DT)
        if cli.lan.client and cli.lan.client.is_joined:
            break
        time.sleep(0.01)
    print("  已加入:", cli.lan.client.is_joined)

    for g in (host, cli):
        g.start_new_game(tutorial=False, switch_state=False)
        g._load_region("turbine_hall")
    host.player.max_health = 100000.0
    host.player.health = 100000.0
    cli.player.max_health = 100000.0
    cli.player.health = 100000.0
    # 两人站在大厂房中央的空地上，保证都在视野里
    host.player.x, host.player.y = 760.0, 480.0
    cli.player.x, cli.player.y = 880.0, 500.0
    cli.player.aim_angle = 3.14
    host.camera.snap(host.player.x, host.player.y)
    cli.camera.snap(cli.player.x, cli.player.y)
    host.machine.change(GameState.PLAYING)
    cli.machine.change(GameState.PLAYING)
    host.lan.enter_match()
    cli.lan.enter_match()
    pump([host, cli], 1.2)

    print("[1] 房主视角：队友昵称 + P2 脚下箭头 + 顶部面板")
    host.player.aim_angle = 0.0
    draw(host)
    shot(host, "18_lan_teammate.png")

    print("[2] 客户端视角：看到房主的名字与编号")
    cli.player.aim_angle = 0.2
    draw(cli)
    shot(cli, "19_lan_teammate_client.png")

    print("[3] 房主视角：队友跑远 → 屏幕边缘追踪箭头")
    cli.player.x = host.player.x + 1500.0
    cli.player.y = host.player.y - 260.0
    pump([host, cli], 1.4)
    draw(host)
    shot(host, "20_lan_edge_arrow.png")

    print("[4] 队友阵亡 → 面板变灰")
    peer = host.lan.peers.get("p2")
    if peer is not None:
        peer.hp = 0.0
        peer.alive = False
    for rp in host.remote_players:
        rp.alive = False
    draw(host)
    shot(host, "21_lan_dead_panel.png")

    host.lan.shutdown()
    cli.lan.shutdown()
    pygame.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
