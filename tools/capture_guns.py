"""两把新枪的实机截图：蓄力环、开火蓝光、霰弹扇面。

用法：
    .venv\\Scripts\\python.exe tools/capture_guns.py
输出：shots/66_rail_charge.png / 67_rail_fire.png / 68_plasma_spread.png
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402

SHOTS = os.path.join(ROOT, "shots")


def main():
    pygame.init()
    g = GameManager()
    g.start_new_game(tutorial=False, switch_state=True)
    idx = {w.id: i for i, w in enumerate(g.weapon.weapon_states)}

    # 准星放在玩家右侧，画面里有东西可打
    def aim_center():
        sx, sy = g.camera.world_to_screen(g.player.x, g.player.y)
        g.mouse_screen = (sx + 150, sy - 20)
        g.player.aim_angle = 0.0

    # ---------------- 长钉：蓄力中
    g.weapon.set_index(idx["railgun"])
    g.weapon.cooldown = 0.0
    aim_center()
    for _ in range(22):                       # 蓄到约 0.37s（未满）
        g.weapon.update_charge(1 / 60, True)
        g.weapon.update(1 / 60)
    g.draw()
    pygame.image.save(g.screen, os.path.join(SHOTS, "66_rail_charge.png"))
    print("  66_rail_charge.png  蓄力", round(g.weapon.charge_progress, 2))

    # ---------------- 长钉：开火瞬间（蓝光 + 满屏闪光）
    for _ in range(12):
        g.weapon.update_charge(1 / 60, True)
        g.weapon.update(1 / 60)
    w = g.weapon.current_weapon()
    if g.weapon.try_fire(g.player.aim_angle, 1.0):
        g._on_shot_fired(w)
    g.draw()
    pygame.image.save(g.screen, os.path.join(SHOTS, "67_rail_fire.png"))
    print("  67_rail_fire.png  弹药", w.ammo, "闪光", round(g._flash_t, 3))

    # ---------------- 裂变：一枪 7 颗弹丸的扇面
    g.weapon.set_index(idx["breaker"])
    g._flash_t = 0.0                       # 清掉上一枪的整屏蓝光
    g.weapon.cooldown = 0.0
    g.weapon.pump = 0.0
    g.weapon.bullets.clear()
    aim_center()
    for _ in range(6):
        g.weapon.update(1 / 60)
        g._resolve_bullet_hits()
    g.weapon.try_fire(g.player.aim_angle, 1.0)
    g._on_shot_fired(g.weapon.current_weapon())
    for _ in range(5):
        g.weapon.update(1 / 60)
        g._resolve_bullet_hits()
        g.particles.update(1 / 60)
    g.draw()
    pygame.image.save(g.screen, os.path.join(SHOTS, "68_plasma_spread.png"))
    print("  68_plasma_spread.png  弹丸", len(g.weapon.bullets),
          "泵动", round(g.weapon.pump, 2))


if __name__ == "__main__":
    main()
