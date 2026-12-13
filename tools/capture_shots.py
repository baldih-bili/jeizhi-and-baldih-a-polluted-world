"""为参赛提交拍摄游戏内截图（headless 摆拍，可重复生成）。

用法：
    .venv\\Scripts\\python.exe tools\\capture_shots.py

输出：shots/*.png（1280x720，游戏原生分辨率）
"""

import os
import sys
import traceback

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


# ------------------------------------------------------------------ 工具
def shot(name):
    g.draw()
    path = os.path.join(OUT, name + ".png")
    pygame.image.save(g.screen, path)
    print(f"  ✓ {name}.png")


def tick(n=2):
    for _ in range(n):
        g.time += 1 / 60
        g.update_world(1 / 60)
        g.machine.update(1 / 60)


def go_region(rid):
    g._load_region(rid)
    x, y = g.region_mgr.entry_pixel()
    g.player.x, g.player.y = float(x), float(y)
    g.camera.snap(g.player.x, g.player.y)


def place_player(x, y):
    g.player.x, g.player.y = float(x), float(y)
    g.camera.snap(x, y)


def aim_at(wx, wy):
    """把鼠标屏幕坐标指到世界坐标，让准星落在目标上。"""
    g.mouse_screen = tuple(int(v) for v in g.camera.world_to_screen(wx, wy))


def clear_toast():
    """清掉进区域时弹出的任务提示，避免压住画面主体。"""
    g.toast_text = ""
    g.toast_timer = 0.0


def center_spot():
    """地图中心附近第一个可站立格：构图居中，不会露出地图外的黑边。"""
    sc = g.scene
    cx, cy = sc.cols // 2, sc.rows // 2
    rad = g.player.radius
    for r in range(0, max(sc.cols, sc.rows)):
        for d in range(-r, r + 1):
            for tx, ty in ((cx + d, cy - r), (cx + d, cy + r),
                           (cx - r, cy + d), (cx + r, cy + d)):
                if 0 <= tx < sc.cols and 0 <= ty < sc.rows:
                    px, py = tx * 32 + 16, ty * 32 + 16
                    if not sc.blocked(px, py, rad):
                        return px, py
    return cx * 32 + 16, cy * 32 + 16


def fill_explored():
    """把当前区域的迷雾全部揭开，大地图缩略图才有内容。"""
    rid = g.region_mgr.current_id
    sc = g.scene
    g.region_mgr.explored[rid] = {(cx, cy) for cx in range(sc.cols) for cy in range(sc.rows)}


# ------------------------------------------------------------------ 01 主菜单
def s01():
    # 主菜单：只绘制不推进世界（此时场景尚未加载）
    shot("01_menu")


# ------------------------------------------------------------------ 02 探索（涡轮机房 · 高污染）
def s02():
    g.start_new_game(tutorial=False)
    go_region("turbine_hall")
    px, py = center_spot()
    place_player(px, py)
    clear_toast()
    tick(24)
    clear_toast()
    g.player.contamination = 1760.0     # 高污染：屏幕色偏 + 心跳红边 + 禁跑
    g.player.health = 64
    aim_at(px + 190, py - 80)
    tick(4)
    shot("02_explore")


# ------------------------------------------------------------------ 03 战斗（温室穹顶）
def s03():
    go_region("greenhouse_dome")
    px, py = center_spot()
    place_player(px, py)
    clear_toast()
    tick(10)
    clear_toast()
    g.player.contamination = 360.0
    g.player.health = 88
    live = [e for e in g.enemies if e.health > 0]
    for i, e in enumerate(live[:3]):
        e.x = px + 150 + i * 44
        e.y = py - 62 + i * 76
        if hasattr(e, "alert"):
            e.alert(px, py)
    if live:
        aim_at(live[0].x, live[0].y)
        ang = pygame.math.Vector2(live[0].x - px, live[0].y - py).as_polar()[1]
    else:
        aim_at(px + 200, py)
        ang = 0.0
    tick(3)
    g.weapon.try_fire(ang)              # 开火：枪口火花 + 子弹在飞
    for e in live[:2]:
        e.take_damage(9)                # 受击闪白
    tick(3)
    if live:
        aim_at(live[0].x, live[0].y)
    shot("03_combat")


# ------------------------------------------------------------------ 04 机关（生活区压力平衡）
def s04():
    go_region("abandoned_quarters")
    pz = next((p for p in g.puzzles.puzzles if p.type == "pressure"), None)
    if pz is None:
        pz = next((p for p in g.puzzles.puzzles if p.type in ("valve", "circuit")), None)
    if pz is None:
        print("  ! 本区无机关，跳过")
        return
    place_player(pz.x, pz.y + 96)
    clear_toast()
    g.machine.states[GameState.PUZZLE].open(pz)
    g.machine.change(GameState.PUZZLE)
    tick(8)
    clear_toast()
    shot("04_puzzle")


# ------------------------------------------------------------------ 05 工作台（改装）
def s05():
    g.machine.change(GameState.PLAYING)
    for mid in ("mod_compensator", "mod_silencer", "mod_long_barrel", "mod_scatter_barrel",
                "mod_red_dot", "mod_thermal", "mod_hi_cap", "mod_overload", "mod_quick_mag"):
        g.inventory.add(mid, 1)
    w = g.weapon.current_weapon()
    if w:
        g.mods.install(w, "mod_silencer")
        g.mods.install(w, "mod_red_dot")
    g.machine.change(GameState.PDA)
    tick(4)
    clear_toast()
    shot("05_workbench")


# ------------------------------------------------------------------ 06 大地图
def s06():
    fill_explored()
    g.machine.change(GameState.MAP)
    tick(4)
    clear_toast()
    shot("06_world_map")


# ------------------------------------------------------------------ 07 剧情对话
def s07():
    g.machine.change(GameState.PLAYING)
    go_region("substation")
    if not g.npcs:
        print("  ! 本区无 NPC，跳过")
        return
    npc = next((n for n in g.npcs if n.id == "echo7"), g.npcs[0])
    place_player(npc.x + 6, npc.y + 92)      # 站在 NPC 下方，NPC 露在画面里
    clear_toast()
    tick(6)
    clear_toast()
    g.start_dialog(npc)                      # 传 NPC 对象，不是 id
    tick(3)
    clear_toast()
    shot("07_dialog")


# ------------------------------------------------------------------ 08 反应堆控制台
def s08():
    go_region("reactor_core")
    r = g.reactor
    r.active = True
    r.temperature = 6820.0          # 过热警报段：观察窗高亮 + 警示灯加速
    r.shield = 72.0
    r.sls = [0.65, 0.4]
    r.fans = [1.0, 0.7, 0.3]
    if r.pl_controllable:
        for i, c in enumerate(r.pl_controllable):
            if c:
                r.pls[i] = 0.45
                break
    r.meltdown = False
    r.update(0.016, g)
    clear_toast()
    g.open_reactor_console()
    tick(26)
    clear_toast()
    shot("08_reactor")


# ------------------------------------------------------------------ 09 引爆特效
def s09():
    r = g.reactor
    st = g.machine.states[GameState.PUZZLE]
    r.shield = 8.0
    r.meltdown = True
    r.meltdown_timer = 240.0
    bak = dict(r.emergency)
    r.emergency.update({"base_chance": 1.0, "decay_per_second": 0.0, "min_chance": 1.0})
    try:
        st._try_emergency()
    finally:
        r.emergency.update(bak)
    t = 0.0
    while t < 0.62:                 # 连爆铺开、火花最密的一刻
        g.machine.update(1 / 60)
        t += 1 / 60
    clear_toast()
    shot("09_blast")


# ------------------------------------------------------------------ 10 结局
def s10():
    g.trigger_ending("rebirth")
    tick(30)
    clear_toast()
    shot("10_ending")


STEPS = [
    ("主菜单", s01),
    ("探索 · 涡轮机房", s02),
    ("战斗 · 温室穹顶", s03),
    ("机关 · 压力平衡", s04),
    ("工作台 · 武器改装", s05),
    ("大地图", s06),
    ("剧情对话", s07),
    ("反应堆控制台", s08),
    ("引爆特效", s09),
    ("结局", s10),
]


def main():
    ok, fail = 0, 0
    for name, fn in STEPS:
        print(f"[{name}]")
        try:
            fn()
            ok += 1
        except Exception as e:  # noqa: BLE001
            fail += 1
            print(f"  ✗ {e}")
            traceback.print_exc()
    print(f"\n结果：{ok} 张成功 / {fail} 张失败")
    print("目录：", OUT)
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
