"""开场演出截图：把时间轴卡在几个关键帧上，各存一张图。

用法：
    .venv\\Scripts\\python.exe tools/capture_intro.py
输出：
    shots/60_intro_charge.png   四台红色 PL 蓄力 + 两侧蓝色 SL
    shots/61_intro_fire.png     四道红激光射向中央
    shots/62_intro_impact.png   汇聚白屏
    shots/63_intro_core.png     核心成形 + SL 锁定
    shots/64_intro_text.png     结束提示（SL 稳定器已锁定）
    shots/65_intro_playing.png  溶解进真实地图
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
    g.start_intro()
    st = g.machine.states[GameState.INTRO_CINEMATIC]
    print("state =", g.machine.current_name)

    def run_to(t_target, name):
        while st.t < t_target and g.machine.current_name == GameState.INTRO_CINEMATIC:
            g.machine.update(1 / 60)
            g.machine.draw(g.screen)
        pygame.image.save(g.screen, os.path.join(SHOTS, name))
        print(f"  {name}  t={st.t:.2f}s  state={g.machine.current_name}")

    run_to(3.20, "60_intro_charge.png")
    run_to(8.92, "61_intro_fire.png")
    run_to(9.12, "62_intro_impact.png")
    run_to(11.80, "63_intro_core.png")
    run_to(12.60, "64_intro_text.png")
    run_to(13.70, "65_intro_playing.png")

    for _ in range(int(3 * 60)):
        g.machine.update(1 / 60)
        g.machine.draw(g.screen)
        if g.machine.current_name != GameState.INTRO_CINEMATIC:
            break
    print("结束状态 =", g.machine.current_name, "| toast =", g.toast_text)


if __name__ == "__main__":
    main()
