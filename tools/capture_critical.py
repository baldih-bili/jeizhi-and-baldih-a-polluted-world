"""临界阶段演出截图（320 秒紧急关机窗口耗尽后的「核心膨胀 + 小范围爆炸」）。

用法：
    .venv\\Scripts\\python.exe tools/capture_critical.py
输出：
    shots/70_critical_swell.png   堆芯膨胀
    shots/71_critical_burst.png   小范围爆炸
    shots/72_critical_text.png    临界状态字幕
    shots/73_critical_escape.png  回到对局后的逃生指引（HUD）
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
    r.shield = 0.05
    r.temperature = 7600.0
    while r.phase == "normal":
        r.update(1 / 60, g)
    while r.phase == "emergency":
        r.update(0.1, g)

    st = g.machine.states[GameState.CRITICAL_CINEMATIC]
    print("state =", g.machine.current_name)

    def run_to(target, name):
        while st.t < target and g.machine.current_name == GameState.CRITICAL_CINEMATIC:
            g.machine.update(1 / 60)
            g.machine.draw(g.screen)
        pygame.image.save(g.screen, os.path.join(SHOTS, name))
        print(f"  {name}  t={st.t:.2f}s")

    run_to(1.10, "70_critical_swell.png")
    run_to(1.63, "71_critical_burst.png")
    run_to(3.20, "72_critical_text.png")

    for _ in range(240):
        g.machine.update(1 / 60)
        g.machine.draw(g.screen)
        if g.machine.current_name != GameState.CRITICAL_CINEMATIC:
            break
    print("结束状态 =", g.machine.current_name)
    g.draw()
    pygame.image.save(g.screen, os.path.join(SHOTS, "73_critical_escape.png"))
    print("  73_critical_escape.png  剩余", round(r.critical_timer, 1), "秒")


if __name__ == "__main__":
    main()
