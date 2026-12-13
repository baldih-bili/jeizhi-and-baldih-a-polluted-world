"""拍摄枪械手感：开火瞬间 / 弹壳 / 命中墙弹孔 / 命中敌人暴击。

用法：
    .venv\\Scripts\\python.exe tools\\capture_gunfeel.py

输出到 shots/2x_*.png。
"""

import math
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
g.start_new_game(tutorial=False)
# 管道入口没有敌人，切到涡轮机房（6 个）方便拍命中反馈
g._load_region("turbine_hall")
g._place_player_at_spawn()


def frame(n=1, dt=1 / 60):
    for _ in range(n):
        g.time += dt
        g.update_world(dt)
        g.lan.update(dt)
        g.draw()


def shot(name, crop=None, zoom=2):
    """整屏截图；crop=(cx, cy, w, h) 时额外存一张放大特写。"""
    pygame.image.save(g.screen, os.path.join(OUT, name))
    print("  ✓", name)
    if crop:
        cx, cy, cw, ch = crop
        rect = pygame.Rect(cx - cw // 2, cy - ch // 2, cw, ch).clip(g.screen.get_rect())
        sub = g.screen.subsurface(rect).copy()
        big = pygame.transform.scale(sub, (rect.width * zoom, rect.height * zoom))
        name2 = name.replace(".png", "_zoom.png")
        pygame.image.save(big, os.path.join(OUT, name2))
        print("  ✓", name2)


def aim_at(wx, wy):
    """把鼠标指到世界坐标，并同步玩家瞄准角。"""
    g.player.aim_angle = math.atan2(wy - g.player.y, wx - g.player.x)
    g.mouse_screen = tuple(int(v) for v in g.camera.world_to_screen(wx, wy))


def main():
    w = g.weapon.current_weapon()
    print("[1] 开火瞬间：枪口焰 + 火花")
    g.player.x, g.player.y = g.player.x, g.player.y
    g.camera.snap(g.player.x, g.player.y)
    frame(3)
    aim_at(g.player.x + 200, g.player.y - 40)
    g.weapon.try_fire(g.player.aim_angle)
    g._on_shot_fired(w)
    # 只推进极短时间，让枪口焰仍在寿命内
    g.decals.update(1 / 120)
    g.particles.update(1 / 120)
    g.draw()
    px = int(g.camera.world_to_screen(g.player.x, g.player.y)[0])
    py = int(g.camera.world_to_screen(g.player.x, g.player.y)[1])
    shot("20_muzzle_flash.png", crop=(px + 40, py, 280, 200))

    print("[2] 弹壳飞散 + 连射散布")
    for i in range(3):
        g.weapon.cooldown = 0.0
        g.weapon.try_fire(g.player.aim_angle)
        g._on_shot_fired(w)
        frame(2)
    frame(6)
    px = int(g.camera.world_to_screen(g.player.x, g.player.y)[0])
    py = int(g.camera.world_to_screen(g.player.x, g.player.y)[1])
    shot("21_shells.png", crop=(px + 30, py, 300, 220))
    print("    bloom =", round(g.weapon.bloom, 2), " spread =",
          round(g.weapon.current_spread(w), 2))

    print("[3] 命中墙：火花 + 弹孔")
    # 朝左侧墙壁连打几发，制造弹孔
    wall_x = g.player.x - 120
    for i in range(4):
        aim_at(wall_x, g.player.y - 30 + i * 18)
        g.weapon.cooldown = 0.0
        g.weapon.try_fire(g.player.aim_angle)
        g._on_shot_fired(w)
        frame(4)
    frame(4)
    print("    墙弹孔数 =", len(g.decals.holes))
    shot("22_bullet_holes.png", crop=(px - 100, py, 320, 240))

    print("[4] 命中敌人：血花 + 暴击飘字")
    if g.enemies:
        e = g.enemies[0]
        e.x, e.y = g.player.x + 150, g.player.y - 8
        aim_at(e.x, e.y)
        for _ in range(3):
            g.weapon.cooldown = 0.0
            g.weapon.try_fire(g.player.aim_angle)
            g._on_shot_fired(w)
            frame(8)
        # 强制一次暴击：真实链路 + 手动补足特效，保证画面里一定有黄字
        class _B:
            x = y = 0.0
            damage = 22.0
        b = _B()
        b.x, b.y = e.x, e.y
        g._on_hit_enemy(e, b)
        g.particles.emit("crit", e.x, e.y)
        g.decals.add_text(e.x, e.y - 22, "44!", (255, 216, 92), 0.9, 22)
        frame(4)
        print("    飘字 =", [t.text for t in g.decals.texts])
        ex = int(g.camera.world_to_screen(e.x, e.y)[0])
        ey = int(g.camera.world_to_screen(e.x, e.y)[1])
        shot("23_hit_crit.png", crop=(ex, ey, 300, 220))
    else:
        print("  ! 本区无敌人，跳过")

    print("[5] 实弹武器抛壳（切到风暴）")
    if len(g.weapon.weapon_states) > 1:
        g.weapon.current = 1
        w2 = g.weapon.current_weapon()
        aim_at(g.player.x + 200, g.player.y - 30)
        for _ in range(2):
            g.weapon.cooldown = 0.0
            g.weapon.try_fire(g.player.aim_angle)
            g._on_shot_fired(w2)
            frame(4)
        frame(8)
        px = int(g.camera.world_to_screen(g.player.x, g.player.y)[0])
        py = int(g.camera.world_to_screen(g.player.x, g.player.y)[1])
        print("    壳粒子 =", sum(1 for p in g.particles.active if p.bounces or p.shape == "rect"))
        shot("25_shell_eject.png", crop=(px + 20, py - 20, 320, 240))

    print("[6] 换弹：准星进度环")
    g.weapon.start_reload()
    frame(20)
    g.draw()
    shot("24_reloading.png")

    return 0


if __name__ == "__main__":
    sys.exit(main())
