"""关机演出截图（温度压到阈值后自动触发的绿激光对射）。

用法：
    .venv\\Scripts\\python.exe tools/capture_shutdown.py
输出：
    shots/74_shutdown_charge.png   蓄能（镜头发绿）
    shots/75_shutdown_fire.png     两道绿激光刚发射
    shots/76_shutdown_beam.png     对射中（光束打满）
    shots/77_shutdown_burst.png    核心小爆炸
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
    pygame.init()
    g = GameManager()
    g.start_new_game(tutorial=False, switch_state=True)
    r = g.reactor
    r.shield = 0.0
    r.phase = "blast"
    r.pl_destroyed = True
    r.blast_active = False
    r.sl_overloaded = True
    r.temperature = float(r.recover_temp) - 1.0
    g.update_world(1 / 60)
    for _ in range(120):
        if g.machine.current_name == GameState.SHUTDOWN_CINEMATIC:
            break
        g.machine.update(1 / 60)
    st = g.machine.states[GameState.SHUTDOWN_CINEMATIC]
    print("state =", g.machine.current_name, "| phase =", r.phase)

    def run_to(target, name):
        while st.t < target and g.machine.current_name == GameState.SHUTDOWN_CINEMATIC:
            g.machine.update(1 / 60)
            g.machine.draw(g.screen)
        pygame.image.save(g.screen, os.path.join(SHOTS, name))
        print(f"  {name}  t={st.t:.2f}s")

    run_to(5.60, "74_shutdown_charge.png")
    run_to(8.98, "75_shutdown_fire.png")
    run_to(11.20, "76_shutdown_beam.png")
    run_to(13.95, "77_shutdown_burst.png")
    print("结束状态 =", g.machine.current_name)


if __name__ == "__main__":
    main()
