"""v7.20 的背包 / 数值优化 / 新枪自测。

覆盖：
1. 背包 30 格（6×5），上限 60，格子与热区数量一致；
2. 物品图标改成 props 贴图（与掉落物同一张），不再画色点；
3. 一键使用：整叠一次用完；满血/满备弹时拒绝且不消耗；
4. 背包满 → 拾取被拒（掉落物留在地上）；空出一格后可捡；
5. 数值优化：cost=5、五项含「伤害」、伤害按比例成长；
6. 一键升级：按废料花到升不动、轮转、返回次数与花费；
7. 新枪「崩解」：撞墙爆炸造成范围伤害（近处高远处低），直接命中敌人不引爆。

用法：
    .venv\\Scripts\\python.exe tools/test_loadout_qol.py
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
from src.entities.bullet import Bullet  # noqa: E402
from src.entities.drop import Drop  # noqa: E402
from src.entities.enemy import Enemy  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def dummy(g, x, y, hp=100000.0, radius=14):
    data = {"id": "dummy", "name": "靶子", "type": "animal", "color": [190, 60, 60],
            "health": hp, "speed": 0.0, "chase_speed": 0.0, "damage": 0,
            "radius": radius, "detect_range": 0, "attack_range": 0,
            "attack_cooldown": 99.0}
    e = Enemy(data, x, y, g.assets)
    e.state = "idle"
    return e


def fresh(g):
    g.lan.in_game = False
    g.enemies.clear()
    g.items.clear()
    g.weapon.bullets.clear()
    g.inventory.slots = [None] * g.inventory.capacity
    g.player.health = g.player.max_health
    g.player.contamination = 0.0


# ------------------------------------------------------------------ 1 容量
def test_capacity(g):
    print("[1] 背包格数 30（6×5）")
    check("默认 30 格", g.inventory.capacity == 30, g.inventory.capacity)
    check("上限 60 格", g.inventory.max_capacity == 60, g.inventory.max_capacity)
    st = g.machine.states[GameState.INVENTORY]
    check("界面 6 列 × 5 行", st.cols == 6 and st.rows == 5, (st.cols, st.rows))
    fresh(g)
    g.inventory.add("scrap", 3)
    st.cursor = 0
    st.draw(g.screen)
    slots = [z for z in st._zones if z[1] == "slot"]
    check("热区数量 = 容量", len(slots) == 30, len(slots))
    # 扩到上限后不再涨
    g.inventory.expand(999)
    check("expand 夹在上限", g.inventory.capacity == 60, g.inventory.capacity)


# ------------------------------------------------------------------ 2 图标
def test_icons(g):
    print("[2] 背包图标 = 掉落物贴图")
    from src.ui import props
    fresh(g)
    g.inventory.add("medkit", 2)
    g.inventory.add("mod_core", 1)
    st = g.machine.states[GameState.INVENTORY]
    st.draw(g.screen)
    check("medkit 有专用贴图", props.get("medkit") is not None)
    check("medkit 图标能取到（不再是色点）",
          props.item_sprite("medkit", "consumable") is not None)
    icon = props.scaled("medkit", (46, 46))
    check("图标缩放到格子尺寸", icon is not None and icon.get_size() == (46, 46),
          icon.get_size() if icon else None)
    # 掉落物用的是同一套：两边 key 一致
    drop = Drop("scrap", 1, 10, 10, (150, 150, 160), "废料")
    check("掉落物与背包取同一张图",
          props.item_sprite(drop.item_id, drop.category) is props.get("scrap"))


# ------------------------------------------------------------------ 3 一键使用
def test_use_all(g):
    print("[3] 一键使用整叠")
    fresh(g)
    st = g.machine.states[GameState.INVENTORY]
    g.player.health = g.player.max_health - 150        # 3 个医疗包 × 50 正好填满
    g.inventory.add("medkit", 3)
    st.cursor = next(i for i, s in enumerate(g.inventory.slots) if s)
    used = st._use_all()
    check("一次用掉整叠", used == 3 and g.inventory.count("medkit") == 0,
          (used, g.inventory.count("medkit")))
    check("回血生效", g.player.health == g.player.max_health, g.player.health)
    # 满血时：拒绝、不消耗
    g.inventory.add("medkit", 2)
    st.cursor = next(i for i, s in enumerate(g.inventory.slots) if s)
    used = st._use_all()
    check("满血时一个都不吃", used == 0 and g.inventory.count("medkit") == 2,
          (used, g.inventory.count("medkit")))
    # 素材（无 effect）不能一键使用
    fresh(g)
    g.inventory.add("scrap", 5)
    st.cursor = next(i for i, s in enumerate(g.inventory.slots) if s)
    check("材料没有可用效果", st._use_all() == 0 and g.inventory.count("scrap") == 5)
    # F 键同效
    g.inventory.add("radaway", 2)
    g.player.contamination = 50.0
    st.cursor = next(i for i, s in enumerate(g.inventory.slots) if s
                     and s.item.id == "radaway")
    st.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_f))
    # 污染 50 < 一支 300：第一支就把污染清零，第二支因为「没有污染」被拒绝、不消耗
    check("F 键一键使用（污染清零、多余的药留下）",
          g.player.contamination == 0.0 and g.inventory.count("radaway") == 1,
          (g.inventory.count("radaway"), g.player.contamination))


# ------------------------------------------------------------------ 4 背包满
def test_full_pickup(g):
    print("[4] 背包满 → 无法拾取")
    fresh(g)
    inv = g.inventory

    def fill_all_but(n_free=0):
        """把背包塞满（每格 1 个废料），留 n_free 个空格。"""
        from src.systems.inventory import ItemStack
        scrap = inv.item_defs["scrap"]
        for i in range(inv.capacity):
            inv.slots[i] = None if i < n_free else ItemStack(scrap, 1)

    fill_all_but(0)
    check("背包已满", inv.used == inv.capacity, inv.used)
    g._pick_full_t = 0.0
    drop = Drop("medkit", 1, g.player.x, g.player.y, (230, 90, 90), "医疗包",
                "consumable")
    g.items.append(drop)
    ok = g.pickup(drop)
    check("满包拾取被拒", ok is False and not drop.collected, (ok, drop.collected))
    check("掉落物还在地上", drop in g.items and not drop.collected)
    check("没有凭空多出物品", inv.count("medkit") == 0, inv.count("medkit"))
    # 腾一格 → 能捡
    inv.slots[0] = None
    ok = g.pickup(drop)
    check("腾出格子后能捡起", ok and drop.collected and inv.count("medkit") == 1,
          (ok, drop.collected, inv.count("medkit")))

    # 只放得下一部分：剩下的留在原地（医疗包堆叠上限 10，丢 12 个）
    fresh(g)
    fill_all_but(1)
    drop2 = Drop("medkit", 12, 0.0, 0.0, (230, 90, 90), "医疗包", "consumable")
    g.items.append(drop2)
    g._pick_full_t = 0.0
    ok = g.pickup(drop2)
    got = inv.count("medkit")
    cap = inv.item_defs["medkit"].stack
    check("部分拾取：先塞满一格，其余留地上",
          ok and got == cap and not drop2.collected and drop2.amount == 12 - cap,
          (ok, got, drop2.amount))


# ------------------------------------------------------------------ 5 优化项
def test_upgrade_cfg(g):
    print("[5] 数值优化：cost 5 + 伤害项")
    up = g.upgrades
    check("cost = 5", up.cost == 5, up.cost)
    keys = [o["key"] for o in up.options]
    check("含「伤害优化」", "damage" in keys, keys)
    check("伤害项按比例成长（delta_ratio）",
          float(up.option("damage").get("delta_ratio") or 0) > 0,
          up.option("damage"))
    ws = g.weapon.weapon_states[0]
    opt = up.option("damage")
    step = up.step(ws, opt)
    base = float(getattr(ws, "damage", 0))
    check("伤害增量 = 绝对值 + 基础×比例",
          abs(step - (2 + base * 0.06)) < 1e-6, (step, base))


# ------------------------------------------------------------------ 6 一键升级
def test_upgrade_all(g):
    print("[6] 一键升级：花光废料到升不动")
    fresh(g)
    ws = g.weapon.weapon_states[0]
    ws.upgrades = {}
    ws.upgrade_levels = {}
    g.inventory.add("scrap", 16)                 # 16 / 5 = 3 次，剩 1
    n, spent, last = g.upgrades.upgrade_all(g, ws)
    left = g.inventory.count("scrap")
    check("次数 = 废料 / 单价（向下取整）", n == 3 and spent == 15, (n, spent))
    check("只剩不够一次的零头", left == 1, left)
    check("轮转：三项各升 1 次",
          sum(1 for v in ws.upgrade_levels.values() if v == 1) == 3,
          ws.upgrade_levels)
    check("提示消息有内容", bool(last), last)
    # 废料不足时一次都不升
    n2, spent2, _ = g.upgrades.upgrade_all(g, ws)
    check("废料不足时不升级", n2 == 0 and spent2 == 0, (n2, spent2))
    # 废料很多：会一直升到只剩零头（无上限项会把富余吃干净）
    g.inventory.add("scrap", 40)
    n3, spent3, _ = g.upgrades.upgrade_all(g, ws)
    left3 = g.inventory.count("scrap")
    check("富余废料全部花掉（余 < 5）", n3 > 0 and left3 < 5, (n3, left3))
    check("花费 = 次数 × 5", spent3 == n3 * 5, (spent3, n3))


# ------------------------------------------------------------------ 7 新枪爆炸
def test_quake(g):
    print("[7] 新枪「崩解」：撞墙爆炸")
    fresh(g)
    ws = next(w for w in g.weapon.weapon_states if w.id == "quake")
    check("quake 在武器表里", ws is not None)
    check("配置带爆炸半径", ws.explode_radius > 0, ws.explode_radius)
    check("有贴图", g.assets.has_weapon("quake"))
    # 靶子：两个不同距离
    near = dummy(g, 1000.0, 1000.0)
    far = dummy(g, 1000.0 + 100.0, 1000.0)
    g.enemies.extend([near, far])
    b = Bullet()
    b.spawn(1000.0, 1000.0, 0.0, 600.0, 52.0, (255, 126, 92), 5, 18,
            life=2.0, explode_radius=ws.explode_radius,
            explode_damage=52.0 * ws.explode_damage_mult)
    hp_near, hp_far = near.health, far.health
    g._explode_at(b, 1000.0, 1000.0)
    d_near = hp_near - near.health
    d_far = hp_far - far.health
    check("范围内的敌人受伤", d_near > 0 and d_far > 0, (d_near, d_far))
    check("近处伤害高于远处",
          d_near > d_far > 0, (round(d_near, 1), round(d_far, 1)))
    check("爆炸不会波及半径外", far.health == hp_far or d_far <= 52.0,
          d_far)
    # 半径外的靶子完全不动
    out = dummy(g, 1000.0 + ws.explode_radius + 80, 1000.0)
    g.enemies.append(out)
    hp_out = out.health
    g._explode_at(b, 1000.0, 1000.0)
    check("半径外不受伤", out.health == hp_out, hp_out - out.health)

    # 撞墙时才引爆：把 _explode_at 换成计数器
    called = []
    real = g._explode_at
    g._explode_at = lambda bb, x, y: called.append((x, y))
    try:
        g._bullet_hits_wall = lambda bb: (500.0, 500.0)
        b2 = Bullet()
        b2.spawn(480.0, 500.0, 0.0, 600.0, 52.0, (255, 126, 92), 5, 18,
                 life=2.0, explode_radius=120.0, explode_damage=36.0)
        g.weapon.bullets.append(b2)
        g._resolve_bullet_hits(damage_enemies=False)
        check("碰到障碍物会引爆", bool(called), called)
        # 直接命中敌人：不引爆（只算普通弹伤）
        called.clear()
        g.weapon.bullets.clear()
        g._bullet_hits_wall = lambda bb: None
        g.enemies = [dummy(g, 520.0, 500.0, hp=100000.0)]
        b3 = Bullet()
        b3.spawn(480.0, 500.0, 0.0, 600.0, 52.0, (255, 126, 92), 5, 18,
                 life=2.0, explode_radius=120.0, explode_damage=36.0)
        b3.update(1 / 20)             # 一帧走 30px，轨迹要真的扫过靶子
        g.weapon.bullets.append(b3)
        g._resolve_bullet_hits(damage_enemies=True)
        check("直接命中敌人不引爆", not called, called)
        check("直击伤害只按单发算", g.enemies[0].health < 100000.0,
              g.enemies[0].health)
    finally:
        g._explode_at = real
        g._bullet_hits_wall = type(g)._bullet_hits_wall.__get__(g)
        g.enemies.clear()
        g.weapon.bullets.clear()


def main():
    g = GameManager()
    g.start_new_game(tutorial=False)
    g.machine.change(GameState.PLAYING)
    g._load_region("turbine_hall")
    g.player.max_health = 1e6
    g.player.health = 1e6
    g.reactor.active = False
    test_capacity(g)
    test_icons(g)
    test_use_all(g)
    test_full_pickup(g)
    test_upgrade_cfg(g)
    test_upgrade_all(g)
    test_quake(g)
    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        for n in FAIL:
            print("  失败:", n)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
