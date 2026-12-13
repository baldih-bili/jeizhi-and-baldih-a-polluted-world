"""拍摄联机相关界面（大厅 / 房主准备 / 客户端准备）。

用法：
    .venv\\Scripts\\python.exe tools\\capture_lan.py

会临时改写 data/player_profile.json 里的昵称，结束时原样恢复。
"""

import json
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
from src.net import discovery, profile  # noqa: E402
from src.net.host import LanHost  # noqa: E402

OUT = os.path.join(ROOT, "shots")
os.makedirs(OUT, exist_ok=True)

g = GameManager()
PROFILE_BAK = None
PROFILE_PATH = profile.profile_path()


def backup_profile():
    global PROFILE_BAK
    if os.path.isfile(PROFILE_PATH):
        with open(PROFILE_PATH, encoding="utf-8") as f:
            PROFILE_BAK = f.read()
    g.lan.set_nickname("玩家")


def restore_profile():
    if PROFILE_BAK is not None:
        with open(PROFILE_PATH, "w", encoding="utf-8") as f:
            f.write(PROFILE_BAK)
    elif os.path.isfile(PROFILE_PATH):
        os.remove(PROFILE_PATH)


def shot(name):
    g.draw()
    pygame.image.save(g.screen, os.path.join(OUT, name + ".png"))
    print("  ✓", name + ".png")


def pump(seconds, *extra):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        g.lan.update(1 / 60)
        for o in extra:
            try:
                o.update(1 / 60)
            except TypeError:
                o.update()
        g.machine.update(1 / 60)
        time.sleep(1 / 60)


def main():
    backup_profile()
    try:
        # ---------------- 1) 局域网大厅（列表里有别人开的房）
        print("[大厅]")
        other = LanHost(g.config, "老陈")
        other.start("老陈的机房", "8888")
        beacon = discovery.LanBeacon(g.config)
        beacon.start(lambda: {"name": other.room_name, "host": "老陈",
                              "port": other.port, "players": len(other.players),
                              "max": other.max_players,
                              "locked": bool(other.password_hash)})
        g.machine.change(GameState.LAN)
        pump(2.4, beacon, other)
        shot("11_lan_lobby")
        beacon.close()
        other.stop()

        # ---------------- 2) 房主准备界面
        print("[房主准备]")
        g.lan.close_lobby()
        ok, err = g.lan.create_room("渡鸦的房间", "")
        if not ok:
            print("  ! 开房失败：", err)
        g.machine.change(GameState.ROOM)
        g.lan.host.set_self_ready(True)
        pump(0.6)
        shot("12_room_host")
        g.lan.close_room()

        # ---------------- 3) 客户端准备界面（连一个临时房主，换端口避免冲突）
        print("[客户端准备]")
        room_cfg = g.config.get("net.json")["room"]
        old_port = room_cfg.get("port", 50021)
        room_cfg["port"] = 50031
        host2 = LanHost(g.config, "老陈")
        host2.start("老陈的机房", "")
        room_cfg["port"] = old_port

        g.lan.join_room({"ip": "127.0.0.1", "port": 50031, "name": "老陈的机房"})
        pump(1.8, host2)
        if g.lan.client is not None and g.lan.client.is_joined:
            g.machine.change(GameState.ROOM)
            g.lan.client.set_ready(True)
            pump(0.8, host2)
            shot("13_room_client")
        else:
            print("  ! 客户端未连上，跳过")
        g.lan.close_client()
        host2.stop()
    finally:
        g.lan.shutdown()
        restore_profile()
    return 0


if __name__ == "__main__":
    sys.exit(main())
