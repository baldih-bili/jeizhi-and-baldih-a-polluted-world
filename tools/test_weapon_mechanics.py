"""四把新武器的机制自测：霰弹多弹丸 / 磁轨穿透 / 电弧反弹+链电 / 能量武器过热。

这些是「维度四」的手感底层：不靠数值堆，靠弹道行为拉开差异。
全部用真实 GameManager 跑（真实的场景碰撞、真实的子弹推进）。

输出：shots/36~39_weapon_*.png

用法：.venv\\Scripts\\python.exe tools/test_weapon_mechanics.py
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
from src.entities.enemy import Enemy  # noqa: E402

OUT = os.path.join(ROOT, "shots")
os.makedirs(OUT, exist_ok=True)

DT = 1.0 / 60.0
PASS = 0
FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ok] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}   {detail}")


def dummy(g, x, y, hp=100000.0, radius=13):
    """站桩靶子：detect_range=0，永远不会动，只用来挨打。"""
    data = {"id": "dummy", "name": "靶子", "type": "animal", "color": [190, 60, 60],
            "health": hp, "speed": 0.0, "chase_speed": 0.0, "damage": 0,
            "radius": radius, "detect_range": 0, "attack_range": 0,
            "attack_cooldown": 99.0}
    e = Enemy(data, x, y, g.assets)
    e.state = "idle"
    return e


class no_walls:
    """临时把墙体判定关掉：只验穿透/链电这类「子弹行为」，不受地图 geometry 干扰。"""

    def __init__(self, g):
        self.g = g

    def __enter__(self):
        self.orig = self.g._bullet_hits_wall
        self.g._bullet_hits_wall = lambda b: None
        return self.g

    def __exit__(self, *exc):
        self.g._bullet_hits_wall = self.orig
        return False


def clear_arena(g):
    g.enemies.clear()
    g.enemy_projectiles.clear()
    g.weapon.bullets.clear()
    g.particles.clear() if hasattr(g.particles, "clear") else None
    g.decals.clear()


def pick(g, wid):
    idx = next(i for i, w in enumerate(g.weapon.weapon_states) if w.id == wid)
    g.weapon.current = idx
    g.weapon.cooldown = 0.0
    g.weapon.reloading = 0.0
    g.weapon.heat = 0.0
    g.weapon.jam_timer = 0.0
    g.weapon.bloom = 0.0          # 逐项验证时清掉连射膨胀，否则散布会越打越开
    g.weapon.pump = 0.0           # 泵动 / 蓄力残留会挡住下一把枪开火
    g.weapon.charge = 0.0
    g.weapon.charging = False
    return g.weapon.current_weapon()


class no_crit:
    """把暴击关掉：验证穿透/链电/霰弹伤害时不希望 2 倍暴击打乱数值。"""

    def __init__(self, g):
        self.g = g

    def __enter__(self):
        self.orig = self.g._current_gunfeel

        def fake(*a, **k):
            d = dict(self.orig(*a, **k))
            d["crit"] = {"chance": 0.0, "mult": 1.0}
            return d

        self.g._current_gunfeel = fake
        return self.g

    def __exit__(self, *exc):
        self.g._current_gunfeel = self.orig
        return False


def step(g, n=30):
    for _ in range(n):
        g.weapon.update(DT)
        g.decals.update(DT)
        g._resolve_bullet_hits()


def find_open_run(g, need=420, ts=32):
    """找一条水平方向至少 need 像素无墙的通道，返回 (x0, y, 长度)。

    优先挑离地图中心最近的那条，截图时镜头不会贴在地图角落、角色也不会被 HUD 压住。
    """
    w, h = g.scene.world_width, g.scene.world_height
    cx, cy = w / 2.0, h / 2.0
    best = None
    best_d = 1e18
    y = 96
    while y < h - 96:
        x = 48
        while x < w - 48:
            if g.scene.blocked(x, y, 0):
                x += 16
                continue
            run = 0
            while run < need and not g.scene.blocked(x + run, y, 0):
                run += 8
            if run >= need:
                d = abs(x + run / 2.0 - cx) + abs(y - cy) * 1.5
                if d < best_d:
                    best_d = d
                    best = (float(x), float(y), run)
            x += run + 16
        y += 32
    return best


def find_wall_face(g, ts=32):
    """找一面「左边有两格空地、右边是墙」的竖直墙面，返回墙前空地的中心。"""
    for gy in range(3, g.scene.rows - 3):
        for gx in range(3, g.scene.cols - 3):
            cx, cy = gx * ts + ts // 2, gy * ts + ts // 2
            if g.scene.blocked(cx, cy, 0):
                continue
            if not g.scene.blocked((gx + 1) * ts + ts // 2, cy, 0):
                continue
            if g.scene.blocked((gx - 1) * ts + ts // 2, cy, 0):
                continue
            if g.scene.blocked((gx - 2) * ts + ts // 2, cy, 0):
                continue
            return float(cx), float(cy)
    return None


def charge_full(g):
    """把「长钉」的蓄力直接充满（跳过 0.5s 的手感等待）。"""
    w = g.weapon.current_weapon()
    g.weapon.charge = getattr(w, "charge_time", 0.0)
    g.weapon.charging = True


def _cancel_charge_keeps_ammo(g, w):
    """蓄力到一半松手：不应开火，也不该消耗弹药。"""
    g.weapon.cooldown = 0.0
    g.weapon.pump = 0.0
    before = w.ammo
    for _ in range(12):
        g.weapon.update_charge(DT, True)
        g.weapon.update(DT)
    for _ in range(3):
        g.weapon.update_charge(DT, False)
    return w.ammo == before and g.weapon.charge == 0.0


def main():
    print("[0] 启动游戏（涡轮机房：开阔、无水面）")
    g = GameManager()
    g.start_new_game(tutorial=False)
    g.machine.change(GameState.PLAYING)
    g._load_region("turbine_hall")
    g.player.max_health = 1e6
    g.player.health = 1e6
    g.reactor.active = False
    g.lan.in_game = False

    # ---------------------------------------------------------------- 1
    print("[1] 武器表与资源")
    ids = [w.id for w in g.weapon.weapon_states]
    check("武器共 10 把", len(ids) == 10, str(ids))
    check("新武器顺序为 破碎者/磁轨/电弧/霜牙/蜂群/裁决/崩解",
          ids[3:] == ["breaker", "railgun", "arc", "frost", "swarm", "verdict",
                      "quake"], str(ids[3:]))
    for wid in ("breaker", "railgun", "arc", "frost", "swarm", "verdict", "quake"):
        check(f"{wid} 贴图已加载", g.assets.has_weapon(wid))
    check("磁轨枪口比步枪更远", g.assets.weapon_muzzle_len("railgun") > g.assets.weapon_muzzle_len("storm"),
          f"{g.assets.weapon_muzzle_len('railgun')} vs {g.assets.weapon_muzzle_len('storm')}")
    for snd in ("fire_shotgun", "fire_rail", "fire_arc"):
        check(f"{snd} 音效已加载", snd in g.audio.file_sfx)

    # ---------------------------------------------------------------- 2
    print("[2] 等离子霰弹「裂变」：一次扳机泼 7 颗弹丸 + 泵动")
    clear_arena(g)
    g.player.x, g.player.y = 400.0, 400.0
    g.player.aim_angle = 0.0
    w = pick(g, "breaker")
    w.ammo = w.magazine
    fired = g.weapon.try_fire(0.0)
    check("霰弹枪能开火", fired)
    check("一次射出 7 颗弹丸", len(g.weapon.bullets) == 7, len(g.weapon.bullets))
    check("泵动计时已启动", abs(g.weapon.pump - w.pump_time) < 1e-6, g.weapon.pump)
    check("泵动期间打不出第二发", g.weapon.try_fire(0.0) is False)
    check("弹匣只掉 1 发", w.ammo == w.magazine - 1, w.ammo)
    spreads = []
    for _ in range(6):
        if not g.weapon.bullets:
            g.weapon.cooldown = 0.0
            g.weapon.pump = 0.0            # 泵动挡着，采样散布要先放开
            g.weapon.try_fire(0.0)
        ang = [math.degrees(math.atan2(b.vy, b.vx)) for b in g.weapon.bullets]
        if ang:
            spreads.append(max(ang) - min(ang))
        g.weapon.bullets.clear()
        g.weapon.cooldown = 0.0
        g.weapon.pump = 0.0
        w.ammo = w.magazine
        g.weapon.try_fire(0.0)
    spread = max(spreads) if spreads else 0.0
    check("弹丸确实散开了（最宽一枪 >12°）", spread > 12.0, round(spread, 2))
    check("弹丸没有散到离谱（<26°）", spread < 26.0, round(spread, 2))
    check("单颗伤害 12", abs(g.weapon.bullets[0].damage - 12) < 0.01, g.weapon.bullets[0].damage)
    check("霰弹不穿透", g.weapon.bullets[0].pierce == 0)

    # 贴脸打一只靶子：8 颗里应该有大部分命中
    clear_arena(g)
    lane0 = find_open_run(g, need=420) or (400.0, 400.0, 420)
    g.player.x, g.player.y = lane0[0] + 24.0, lane0[1]
    g.player.aim_angle = 0.0
    target = dummy(g, lane0[0] + 24.0 + 80.0, lane0[1])   # 贴脸 80px，9 颗基本全中
    g.enemies.append(target)
    w.ammo = w.magazine
    g.weapon.cooldown = 0.0
    with no_crit(g):
        g.weapon.cooldown = 0.0
        g.weapon.pump = 0.0
        g.weapon.bloom = 0.0        # 前面的散布样本把 bloom 打满了，这里要清零
        g.weapon.try_fire(0.0)
        step(g, 30)
    lost = 100000.0 - target.health
    check("贴脸命中造成明显伤害（>25）", lost > 25.0, round(lost, 1))
    check("伤害不超过全弹丸满伤（7×12=84）", lost <= 84.0 + 0.1, round(lost, 1))

    # 距离衰减：同样一发打在远处，伤害应明显变低
    clear_arena(g)
    g.player.x, g.player.y = 400.0, 400.0
    g.player.aim_angle = 0.0
    far_target = dummy(g, 400.0 + 400.0, 400.0, radius=80)   # 靶子放大，杜绝散布随机性
    g.enemies.append(far_target)
    w.ammo = w.magazine
    with no_crit(g), no_walls(g):
        g.weapon.cooldown = 0.0
        g.weapon.pump = 0.0
        g.weapon.bloom = 0.0
        g.weapon.try_fire(0.0)
        step(g, 30)
    lost_far = 100000.0 - far_target.health
    # 400px 处衰减系数约 0.42：7 颗全中也不该超过满伤 84 的 60%
    check("距离越远伤害越低（400px 处 ≤ 满伤的 60%）",
          0.0 < lost_far <= 84.0 * 0.6 + 0.1, (round(lost, 1), round(lost_far, 1)))

    # ---------------------------------------------------------------- 3
    print("[3] 电磁狙击「长钉」：蓄力 0.5s + 弹匣 5/20")
    clear_arena(g)
    w = pick(g, "railgun")
    check("不再是能量武器（改为弹匣供弹）", w.heat_only is False)
    check("弹匣 5 发", w.magazine == 5, w.magazine)
    check("备弹 20 发", w.reserve == 20, w.reserve)
    check("蓄力时间 0.5 秒", abs(w.charge_time - 0.5) < 1e-6, w.charge_time)
    check("没蓄力打不出去", g.weapon.try_fire(0.0) is False)
    fired = False
    for _ in range(60):
        if g.weapon.update_charge(DT, True):
            fired = g.weapon.try_fire(0.0)
            break
        g.weapon.update(DT)
    check("蓄满 0.5s 后自动可开火", fired)
    check("开火消耗 1 发弹匣", w.ammo == 4, w.ammo)
    check("开火后蓄力清零", g.weapon.charge == 0.0, g.weapon.charge)
    check("松开左键会取消蓄力且不耗弹", _cancel_charge_keeps_ammo(g, w))

    # ---------------------------------------------------------------- 4
    print("[4] 长钉：一发打穿 3 个")
    clear_arena(g)
    lane = find_open_run(g, need=460)
    check("找到足够长的空旷通道", lane is not None, lane)
    lx, ly = (lane[0], lane[1]) if lane else (400.0, 400.0)
    g.player.x, g.player.y = lx + 24.0, ly
    g.player.aim_angle = 0.0
    line = [dummy(g, lx + 150.0 + i * 40.0, ly) for i in range(5)]
    g.enemies.extend(line)
    w = pick(g, "railgun")
    with no_walls(g):
        charge_full(g)
        g.weapon.try_fire(0.0)
    check("只发出 1 颗弹", len(g.weapon.bullets) == 1, len(g.weapon.bullets))
    check("弹体带 2 次穿透额度", g.weapon.bullets[0].pierce == 2, g.weapon.bullets[0].pierce)
    with no_walls(g), no_crit(g):
        step(g, 40)
    hit = [100000.0 - e.health for e in line]
    # pierce=2 表示「额外穿过 2 个」，所以一共打中 3 个，第 4 个吃不到
    check("前 3 个目标都掉血", all(h > 1.0 for h in hit[:3]),
          [round(h, 1) for h in hit])
    check("第 4 个目标没被打到", hit[3] < 1.0, round(hit[3], 1))
    check("穿透后子弹消失", not any(b.active for b in g.weapon.bullets))

    # ---------------------------------------------------------------- 5
    print("[5] 电弧枪：撞墙反弹")
    face = find_wall_face(g)
    check("场景里找到了测试用墙面", face is not None, face)
    if face:
        clear_arena(g)
        wx, wy = face
        g.player.x, g.player.y = wx - 70.0, wy
        g.player.aim_angle = 0.0
        w = pick(g, "arc")
        g.weapon.try_fire(0.0)
        b = g.weapon.bullets[0] if g.weapon.bullets else None
        check("电弧弹出去了", b is not None and b.vx > 0)
        bounced = False
        for _ in range(60):
            g.weapon.update(DT)
            g.decals.update(DT)
            g._resolve_bullet_hits()
            if b is not None and b.vx < 0:
                bounced = True
                break
        check("撞墙后横向速度反向", bounced)
        check("反弹消耗了一次额度", b is not None and b.bounces == 2, getattr(b, "bounces", None))
        check("撞墙时留下了电弧贴花", len(g.decals.arcs) > 0, len(g.decals.arcs))

    # ---------------------------------------------------------------- 6
    print("[6] 电弧枪：命中后跳电")
    clear_arena(g)
    g.player.x, g.player.y = 400.0, 400.0
    g.player.aim_angle = 0.0
    primary = dummy(g, 520.0, 400.0)
    neighbour = dummy(g, 560.0, 460.0)     # 与主目标距离 ~72px，在 170px 链电半径内
    far_away = dummy(g, 520.0, 400.0 + 420.0)   # 远超链电半径
    g.enemies.extend([primary, neighbour, far_away])
    w = pick(g, "arc")
    arcs_seen = 0
    with no_walls(g), no_crit(g):
        g.weapon.try_fire(0.0)
        if g.weapon.bullets:
            g.weapon.bullets[0].bounces = 0   # 只验链电，别让子弹反弹回来补刀
        for _ in range(20):
            g.weapon.update(DT)
            g.decals.update(DT)
            g._resolve_bullet_hits()
            arcs_seen = max(arcs_seen, len(g.decals.arcs))
            if 100000.0 - neighbour.health > 1.0:
                break
    g.camera.snap(g.player.x, g.player.y)
    g.draw()
    pygame.image.save(g.screen, os.path.join(OUT, "39_weapon_arc_chain.png"))
    check("链电瞬间截图已保存", True)
    d_primary = 100000.0 - primary.health
    d_neighbour = 100000.0 - neighbour.health
    d_far = 100000.0 - far_away.health
    check("主目标受到伤害", d_primary > 1.0, round(d_primary, 1))
    check("邻近目标被跳电打中", d_neighbour > 1.0, round(d_neighbour, 1))
    check("跳电伤害有衰减（约 60%）", abs(d_neighbour / max(1e-6, d_primary) - 0.6) < 0.12,
          round(d_neighbour / max(1e-6, d_primary), 2))
    check("远处目标不受影响", d_far < 1.0, round(d_far, 1))
    check("链电画出了电弧", arcs_seen > 0, arcs_seen)

    # ---------------------------------------------------------------- 7
    print("[7] 能量武器「电弧」：热量打满会锁死")
    clear_arena(g)
    w = pick(g, "arc")
    # 当前电弧的基础热量收支是负的（每发 +5.1、冷却 -5.7），光靠连射不会过热；
    # 这里模拟「过载核心」改装把 heat_gain 拉高，验证过热→锁死这条链路本身是通的。
    w.mods = {"bonus": {"heat_gain": 6.0}}
    shots = 0
    while shots < 30 and g.weapon.jam_timer <= 0:
        g.weapon.cooldown = 0.0
        if g.weapon.try_fire(0.0):
            shots += 1
        else:
            break
    check("连打若干发后进入强制冷却", g.weapon.jam_timer > 0, round(g.weapon.jam_timer, 2))
    check("高热量下 2~8 发锁死", 2 <= shots <= 8, shots)
    check("锁死时无法继续开火", g.weapon.try_fire(0.0) is False)
    w.mods = {}
    check("长钉改为弹匣供弹后不再过热锁死",
          pick(g, "railgun").heat_only is False)

    # ---------------------------------------------------------------- 8
    print("[8] 切枪：4 / 5 / 6 三个槽位")
    for slot, wid in ((4, "breaker"), (5, "railgun"), (6, "arc")):
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_0 + slot))
        g.handle_events()
        cur = g.weapon.current_weapon()
        check(f"数字键 {slot} 切到 {wid}", cur is not None and cur.id == wid,
              getattr(cur, "id", None))

    # ---------------------------------------------------------------- 9
    print("[9] 整帧渲染（HUD 能量显示 / 武器精灵）")
    for wid, name in (("breaker", "36_weapon_breaker.png"),
                      ("railgun", "37_weapon_railgun.png"),
                      ("arc", "38_weapon_arc.png")):
        clear_arena(g)
        w = pick(g, wid)
        w.ammo = w.magazine
        g.player.x, g.player.y = lane[0] + 40.0, lane[1] if lane else (400.0, 400.0)
        g.player.aim_angle = 0.0
        g.weapon.heat = 46.0
        g.weapon.try_fire(0.0)          # 只开一枪：避免多帧叠枪口焰
        for _ in range(3):
            g.weapon.update(DT)
            g.decals.update(DT)
            g._resolve_bullet_hits()
        g.camera.snap(g.player.x, g.player.y)
        g.draw()
        pygame.image.save(g.screen, os.path.join(OUT, name))
        check(f"{wid} 整帧渲染未崩", True)

    # 能量武器（电弧）没有弹匣，HUD 走热量条；长钉现在是有弹匣的
    w = pick(g, "arc")
    g.draw()
    check("能量武器 HUD 正常绘制", g.weapon.ammo == 1)
    w = pick(g, "railgun")
    g.draw()
    check("长钉 HUD 走弹匣（5/20）", g.weapon.magazine == 5 and w.reserve == 20)

    # ---------------------------------------------------------------- 10
    # ---------------------------------------------------------------- 10
    print("[10] 三把新武器：霜牙减速 / 蜂群三连 / 裁决穿透")
    clear_arena(g)
    g.player.x, g.player.y = 400.0, 400.0
    g.player.aim_angle = 0.0
    wf = pick(g, "frost")
    wf.ammo = wf.magazine
    fired = g.weapon.try_fire(0.0)
    check("霜牙能开火", fired)
    check("一次喷 8 束冷凝流", len(g.weapon.bullets) == 8, len(g.weapon.bullets))
    check("单束伤害 4", abs(g.weapon.bullets[0].damage - 4) < 0.01, g.weapon.bullets[0].damage)
    check("子弹带减速参数",
          g.weapon.bullets[0].slow_mult < 1.0 and g.weapon.bullets[0].slow_time > 0,
          (g.weapon.bullets[0].slow_mult, g.weapon.bullets[0].slow_time))

    # 站桩靶：打一枪看减速是否挂上、移速是否下降
    clear_arena(g)
    target = dummy(g, 520.0, 400.0)
    g.enemies.append(target)
    g.weapon.bullets.clear()
    g.weapon.cooldown = 0.0
    wf.ammo = wf.magazine
    g.weapon.try_fire(0.0)
    with no_crit(g), no_walls(g):
        step(g, 20)
    check("命中后挂上减速", target.slow_timer > 0.0, target.slow_timer)
    check("减速倍率 0.55", abs(target.slow_mult - 0.55) < 1e-6, target.slow_mult)
    check("move_scale 生效", abs(target.move_scale() - 0.55) < 1e-6, target.move_scale())
    target.update(3.0, g.player, g)          # 时间跨过 2.5s
    check("减速到期自动恢复", abs(target.move_scale() - 1.0) < 1e-6, target.move_scale())

    # 蜂群：一次扳机 3 颗、方向几乎一致
    clear_arena(g)
    wsw = pick(g, "swarm")
    wsw.ammo = wsw.magazine
    check("蜂群能开火", g.weapon.try_fire(0.0))
    check("一次打出 3 颗", len(g.weapon.bullets) == 3, len(g.weapon.bullets))
    angs = [math.degrees(math.atan2(b.vy, b.vx)) for b in g.weapon.bullets]
    check("三颗几乎同向（<6°）", (max(angs) - min(angs)) < 6.0,
          round(max(angs) - min(angs), 2))
    check("只掉 1 发弹", wsw.ammo == wsw.magazine - 1, wsw.ammo)

    # 裁决：单发 120 + 穿透 1（能串两个靶）
    clear_arena(g)
    wv = pick(g, "verdict")
    wv.ammo = wv.magazine
    a = dummy(g, 520.0, 400.0, hp=100000.0, radius=16)
    b2 = dummy(g, 620.0, 400.0, hp=100000.0, radius=16)
    g.enemies.extend([a, b2])
    g.weapon.try_fire(0.0)
    check("裁决一次只 1 颗弹", len(g.weapon.bullets) == 1, len(g.weapon.bullets))
    check("单发伤害 120", abs(g.weapon.bullets[0].damage - 120) < 0.01,
          g.weapon.bullets[0].damage)
    check("穿透 1 个", g.weapon.bullets[0].pierce == 1)
    with no_crit(g), no_walls(g):
        step(g, 40)
    check("第一个靶被打中", a.health < 100000.0, a.health)
    check("第二个靶也被打中（穿透）", b2.health < 100000.0, b2.health)
    clear_arena(g)

    print("[10] 数值平衡速查")
    ws = {w.id: w for w in g.weapon.weapon_states}
    dps = {k: ws[k].stat("damage") * ws[k].stat("pellets") / max(0.04, ws[k].stat("fire_rate"))
           for k in ws}
    print("   理论 DPS：" + "  ".join(f"{k}={v:.0f}" for k, v in dps.items()))
    burst = {k: ws[k].stat("damage") * ws[k].stat("pellets") for k in ws}
    print("   单发爆发：" + "  ".join(f"{k}={v:.0f}" for k, v in burst.items()))
    check("霰弹贴脸爆发高于步枪、低于长钉",
          burst["storm"] < burst["breaker"] < burst["railgun"], burst["breaker"])
    # 持续输出要把「泵动 + 换弹」算进去，单看 fire_rate 会高估霰弹
    def sustained(k):
        w = ws[k]
        cycle = max(w.stat("fire_rate"), getattr(w, "pump_time", 0.0))
        mag = max(1, w.stat("magazine_size"))
        total = w.stat("damage") * w.stat("pellets") * mag
        return total / (mag * cycle + w.stat("reload_time"))

    sus = {k: sustained(k) for k in ("storm", "breaker", "railgun")}
    print("   持续 DPS（含泵动/换弹）：" +
          "  ".join(f"{k}={v:.0f}" for k, v in sus.items()))
    check("霰弹持续输出低于步枪（泵动 + 换弹是代价）",
          sus["breaker"] < sus["storm"], round(sus["breaker"], 1))
    check("长钉持续输出同样低于步枪（靠爆发与穿透，不靠持续）",
          sus["railgun"] < sus["storm"], round(sus["railgun"], 1))
    check("磁轨单发最高（穿透补偿低射速）", ws["railgun"].stat("damage") > 60)
    check("电弧单发低于磁轨但可连发", ws["arc"].stat("damage") < ws["railgun"].stat("damage")
          and ws["arc"].stat("fire_rate") < ws["railgun"].stat("fire_rate"))
    check("持磁轨移速有惩罚", ws["railgun"].move_mult < 1.0, ws["railgun"].move_mult)

    print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
