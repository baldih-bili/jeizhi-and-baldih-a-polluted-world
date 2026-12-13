"""特殊怪物截图：机关失误召唤的 10 只，以及 4 种怪物的贴图特写。

用法：
    .venv\\Scripts\\python.exe tools/capture_special_enemies.py
输出：
    shots/78_special_swarm.png   阀门房间里围上来的 10 只
    shots/79_special_sprites.png  4 种怪物 4× 放大对照（按游戏内实际缩放）
"""

import os
import sys
import math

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
    g._load_region("coolant_channel")
    p = g.puzzles.puzzles[0]
    g.puzzles.solve_failure(p, g)          # 正常路径：10 只环形刷出
    # 再按「四种都露面」重排一遍（截图用：随机池不一定每次都抽到猎犬）
    from src.entities.enemy import Enemy
    lineup = ["rust_hound"] * 3 + ["arc_wraith"] * 3 + ["slag_sentry"] * 2 + ["sludge_behemoth"] * 2
    g.enemies = [e for e in g.enemies if e.id not in lineup]
    for eid in lineup:
        g.enemies.append(Enemy(g.enemy_defs[eid], g.player.x, g.player.y, g.assets))
    live = g.enemies[-len(lineup):]
    for i, e in enumerate(live):
        a = math.tau * i / len(live) + 0.3
        e.x = g.player.x + math.cos(a) * 150
        e.y = g.player.y + math.sin(a) * 110
        e.facing = math.atan2(g.player.y - e.y, g.player.x - e.x)
        e.attack_anim = 0.2 if i % 3 == 0 else 0.0
        e.moving = i % 2 == 0
        if e.animator:
            e.animator.play("attack" if e.attack_anim > 0 else ("walk" if e.moving else "idle"))
            e.animator.update(0.5)
    for _ in range(6):
        g.update_world(1 / 60)
        g.draw_world()
        g.hud.draw(g.screen, g)
    pygame.image.save(g.screen, os.path.join(SHOTS, "78_special_swarm.png"))
    print("  78_special_swarm.png  场上", len(live), "只：",
          sorted({e.id for e in live}))

    # ---- 贴图特写：32px 原生 × 游戏内缩放，横向排一行 ----
    from src.entities.enemy import Enemy
    ids = ["rust_hound", "sludge_behemoth", "slag_sentry", "arc_wraith"]
    cells = []
    for eid in ids:
        e = Enemy(g.enemy_defs[eid], 0, 0, g.assets)
        anim = "walk" if e.animator and "walk" in (g.assets.sprites[eid]["anims"]) else "idle"
        if e.animator:
            e.animator.play(anim)
            e.animator.update(0.55)
        for facing in (0.0, math.pi * 0.5, math.pi):
            surf = e.animator.surface(facing, scale=e.sprite_scale) if e.animator else None
            if surf is not None:
                cells.append((eid, surf))
    CW = max(s.get_width() for _k, s in cells) + 6
    CH = max(s.get_height() for _k, s in cells) + 6
    sheet = pygame.Surface((CW * 3, CH * len(ids)))
    sheet.fill((18, 20, 24))
    for eid_i, eid in enumerate(ids):
        row = [s for k, s in cells if k == eid]
        for j, s in enumerate(row[:3]):
            sheet.blit(s, s.get_rect(center=(CW * j + CW // 2, CH * eid_i + CH // 2)))
    big = pygame.transform.scale(sheet, (sheet.get_width() * 3, sheet.get_height() * 3))
    pygame.image.save(big, os.path.join(SHOTS, "79_special_sprites.png"))
    print("  79_special_sprites.png ", big.get_size())


if __name__ == "__main__":
    main()
