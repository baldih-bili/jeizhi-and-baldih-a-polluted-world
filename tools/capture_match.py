"""拍摄第三阶段：房间准备 → 加载场景 → 3 秒倒计时 → 进入游戏。

用法：
    .venv\\Scripts\\python.exe tools\\capture_match.py

用独立端口（51121/51120），不会和正在运行的游戏抢 50020/50021。
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, ROOT)

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402
from src.core.game_state import GameState  # noqa: E402

OUT = os.path.join(ROOT, "shots")
os.makedirs(OUT, exist_ok=True)

g = GameManager()
# 换端口：主控可能正开着游戏实例占着 50021
g.config._data["net.json"]["room"]["port"] = 51121
g.config._data["net.json"]["discovery"]["port"] = 51120
g.lan.set_nickname("玩家")


def frame(n=1, dt=1 / 60):
    for _ in range(n):
        g.time += dt
        g.machine.update(dt)
        g.lan.update(dt)
        g.draw()


def shot(name):
    pygame.image.save(g.screen, os.path.join(OUT, name))
    print("  ✓", name)


def main():
    print("[1] 房间准备（单人已准备）")
    ok, err = g.lan.create_room("第三阶段演示", "")
    if not ok:
        print("  ! 开房失败:", err)
        return 1
    g.lan.host.set_self_ready(True)
    g.machine.change(GameState.ROOM)
    frame(20)
    shot("14_room_ready.png")

    print("[2] 加载场景")
    g.lan.host.start_match()      # 默认 3 秒（data/net.json::net.countdown）
    g.machine.change(GameState.LOADING)
    frame(6)                      # 停在进场动画（假进度 ~30%）
    shot("15_loading.png")

    print("[3] 加载完成 → 3 秒倒计时")
    frame(60)                     # 跨过 0.55s 触发真实加载 + 进倒计时
    frame(30)
    mv = g.lan.match_view()
    print("    phase =", mv.get("phase"), " seconds =", round(mv.get("seconds", 0), 2))
    shot("16_countdown.png")

    print("[4] 倒计时结束 → 进入游戏")
    frame(int(4.0 * 60))
    print("    当前状态 =", g.machine.current_name)
    frame(30)
    shot("17_ingame.png")

    g.lan.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
