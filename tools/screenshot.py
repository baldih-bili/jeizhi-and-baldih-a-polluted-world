"""生成地图展示截图：游戏视角帧 + 全区域地形图。

用法：python tools/screenshot.py [region_id ...]
输出：assets/screenshots/
"""

import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402
from src.world.region_builder import TILE  # noqa: E402

OUT = os.path.join(BASE, "assets", "screenshots")


def pick_center(game):
    """在当前区域找一个靠近中心的自由格作为观察点。"""
    tm = game.region_mgr.current
    coll = tm["collision"]
    rows, cols = tm["rows"], tm["cols"]
    cx, cy = cols // 2, rows // 2
    for r in range(0, max(rows, cols)):
        for (dx, dy) in ((0, 0), (r, 0), (-r, 0), (0, r), (0, -r), (r, r), (-r, -r)):
            x, y = cx + dx, cy + dy
            if 0 <= x < cols and 0 <= y < rows and not coll[y][x]:
                return x * TILE + TILE // 2, y * TILE + TILE // 2
    return cx * TILE, cy * TILE


def shoot(game, region_id):
    game._load_region(region_id)
    px, py = pick_center(game)
    game.player.x, game.player.y = float(px), float(py)
    game.camera.snap(px, py)

    # 1) 游戏视角帧（多跑几帧让敌人/NPC 进入位置）
    for _ in range(30):
        game.time += 1 / 60
        game.update_world(1 / 60)
        game.machine.update(1 / 60)
        game.draw()
    game.toast_timer = 0.0  # 清掉提示，避免盖住画面
    game.draw()
    path1 = os.path.join(OUT, f"gameplay_{region_id}.png")
    pygame.image.save(game.screen, path1)

    # 2) 全区域地形图
    tm = game.region_mgr.current
    w, h = tm["cols"] * TILE, tm["rows"] * TILE
    full = pygame.Surface((w, h))
    game.scene.puzzles = game.puzzles.puzzles
    game.scene.draw(full, 0, 0)
    # 叠加实体（敌人红点 / NPC 绿点 / 掉落）
    for e in game.enemies:
        c = (200, 40, 40) if e.type != "boss" else (140, 0, 60)
        pygame.draw.circle(full, c, (int(e.x), int(e.y)), 6)
    for n in game.npcs:
        pygame.draw.circle(full, (60, 220, 90), (int(n.x), int(n.y)), 6)
    for d in game.items:
        pygame.draw.circle(full, (255, 220, 90), (int(d.x), int(d.y)), 5)
    pygame.draw.circle(full, (255, 255, 255), (int(game.player.x), int(game.player.y)), 7)
    path2 = os.path.join(OUT, f"map_{region_id}.png")
    pygame.image.save(full, path2)
    print(f"[Shot] {region_id}: {path1}  |  {path2}  ({w}x{h})")


def main():
    os.makedirs(OUT, exist_ok=True)
    game = GameManager()
    game.start_new_game(tutorial=False)
    regions = sys.argv[1:] or ["pipe_entrance", "turbine_hall", "greenhouse_dome", "reactor_core"]
    for rid in regions:
        shoot(game, rid)
    pygame.quit()


if __name__ == "__main__":
    main()
