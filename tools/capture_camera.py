"""拍摄摄像机缩放 + 重机枪。

输出：
    shots/22_zoom_view.png     默认 1.6x 下的常规视野（玩家居中）
    shots/23_zoom_wide.png     1.0x 对照
    shots/24_mg_firing.png     持火神连射：枪口焰 + 散布张开 + 屏幕震动
    shots/25_mg_aim.png        重机枪准星特写

用法：.venv\\Scripts\\python.exe tools/capture_camera.py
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


def shot(name, crop=None, zoom=2):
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


g = GameManager()
g.start_new_game(tutorial=False)
g.machine.change(GameState.PLAYING)
g._load_region("turbine_hall")


def frame(n=1, dt=1 / 60):
    for _ in range(n):
        g.time += dt
        g.update_world(dt)
        g.machine.update(dt)
        g.draw()


def place(x, y, aim_deg=0.0):
    g.player.x, g.player.y = float(x), float(y)
    g.camera.snap(g.player.x, g.player.y)
    g.player.aim_angle = math.radians(aim_deg)
    g.mouse_screen = tuple(int(v) for v in g.camera.world_to_screen(
        g.player.x + math.cos(g.player.aim_angle) * 260,
        g.player.y + math.sin(g.player.aim_angle) * 260))


def main():
    ids = [w.id for w in g.weapon.weapon_states]
    mg = g.weapon.weapon_states[ids.index("vulcan")]

    print("[1] 默认 1.6x 视野")
    place(960, 736, 0)
    frame(8)
    shot("22_zoom_view.png")

    print("[2] 1.0x 对照")
    g.camera.set_zoom(1.0)
    g.apply_options = lambda: None
    g.config._data["player_config.json"]["options"]["camera_zoom"] = 1.0
    g.camera.set_zoom(1.0)
    frame(4)
    shot("23_zoom_wide.png")

    print("[3] 重机枪连射")
    g.config._data["player_config.json"]["options"]["camera_zoom"] = 1.6
    g.camera.set_zoom(1.6)
    g.weapon.set_index(ids.index("vulcan"))
    mg.ammo, mg.reserve = 100, 300
    g.weapon.cooldown = 0.0
    place(960, 736, -6)
    for _ in range(14):
        g.weapon.cooldown = 0.0
        if g.weapon.try_fire(g.player.aim_angle):
            g._on_shot_fired(g.weapon.current_weapon())
        frame(1)
    g.weapon.cooldown = 0.0
    g.weapon.try_fire(g.player.aim_angle)
    g._on_shot_fired(g.weapon.current_weapon())
    g.decals.update(1 / 120)
    g.particles.update(1 / 120)
    g.draw()
    px, py = g.camera.world_to_screen(g.player.x, g.player.y)
    shot("24_mg_firing.png", crop=(int(px) + 30, int(py) - 10, 340, 240))
    print("    ammo =", mg.ammo, " bloom =", round(g.weapon.bloom, 2),
          " spread =", round(g.weapon.current_spread(mg), 2))

    print("[4] 准星特写")
    frame(3)
    shot("25_mg_aim.png", crop=(int(px), int(py), 200, 160))

    print("[5] 设置界面：镜头缩放")
    g.machine.change(GameState.SETTINGS)
    st = g.machine.states[GameState.SETTINGS]
    st.index = 2                       # options.json 第 3 行 = 镜头缩放
    for _ in range(3):
        g.machine.update(1 / 60)
        g.draw()
    shot("26_settings_zoom.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
