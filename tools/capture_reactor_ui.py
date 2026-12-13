"""反应堆界面截图（观察窗 / 控制台 / K 键只读视图）。

用法：
    .venv\\Scripts\\python.exe tools/capture_reactor_ui.py [前缀]
输出：
    shots/<前缀>_k.png         K 键只读视图
    shots/<前缀>_console.png   四段式长控制台
    shots/<前缀>_coolant.png   冷却液室面板
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402
from src.core.game_state import GameState  # noqa: E402

SHOTS = os.path.join(ROOT, "shots")


def main():
    prefix = sys.argv[1] if len(sys.argv) > 1 else "rx"
    pygame.init()
    g = GameManager()
    g.start_new_game(tutorial=False, switch_state=True)
    r = g.reactor
    r.pls = [1.0, 0.78, 0.9, 0.62]
    r.sls = [0.85, 0.7]
    r.temperature = 4200.0

    def snap(name):
        for _ in range(20):
            g.machine.update(1 / 60)
            g.machine.draw(g.screen)
        pygame.image.save(g.screen, os.path.join(SHOTS, name))
        print("  saved", name)

    g.open_reactor_panel()
    snap(f"{prefix}_k.png")

    g.machine.change(GameState.PLAYING)
    g.open_reactor_console()
    snap(f"{prefix}_console.png")

    g.machine.change(GameState.PLAYING)
    g.open_coolant_console()
    snap(f"{prefix}_coolant.png")


if __name__ == "__main__":
    main()
