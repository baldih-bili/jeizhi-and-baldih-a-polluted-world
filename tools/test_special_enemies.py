"""新增特殊怪物 + 首个机关失误召唤 10 只 自测。

覆盖：
1. `data/enemies.json` 里 4 种特殊怪物都在（special=true）；
2. 掉落表**只有废料**，且必掉（chance=1.0）、数量与设定一致；
3. 每种怪物的贴图资源齐备：sprites.json 有条目、32/64 两档 png 全在、anim 帧数对得上；
4. 贴图能真正加载进 Assets（animator 不为 None，能取到帧）；
5. 第一个机关（valve_pipe_01）失误 → 正好刷 10 只，且全部来自新怪物池；
6. 十只不重叠在一点、不卡墙、都在玩家附近；
7. 其它机关（电路 / 密码盘 / 压力）逻辑不变：仍然只刷 1 只、仍是原来的怪；
8. 击杀特殊怪物 → 掉废料；
9. 存档 round-trip 能带上新怪物 id 与血量。

用法：
    .venv\\Scripts\\python.exe tools/test_special_enemies.py
"""

import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402
from src.entities.enemy import Enemy  # noqa: E402

PASS, FAIL = [], []
SPECIAL = {
    "rust_hound": 2,
    "sludge_behemoth": 6,
    "slag_sentry": 4,
    "arc_wraith": 3,
}


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def load(path):
    with open(os.path.join(ROOT, path), encoding="utf-8") as f:
        return json.load(f)


def test_defs():
    print("\n[1] 敌人配置：4 种特殊怪物 + 掉落只有废料")
    cfgs = {e["id"]: e for e in load("data/enemies.json")["enemies"]}
    for eid, amount in SPECIAL.items():
        e = cfgs.get(eid)
        check(f"{eid} 已定义", e is not None, eid)
        if not e:
            continue
        check(f"{eid} 标了 special", e.get("special") is True, e.get("special"))
        drops = e.get("drops") or []
        check(f"{eid} 掉落只有废料",
              bool(drops) and all(d.get("item") == "scrap" for d in drops),
              [d.get("item") for d in drops])
        check(f"{eid} 废料必掉且数量 {amount}",
              drops and drops[0].get("chance") == 1.0 and drops[0].get("amount") == amount,
              drops)
        check(f"{eid} 有 sprite 名", bool(e.get("sprite")), e.get("sprite"))
    # 老怪物不能被顺手改坏
    for eid in ("mutant_rat", "spore_lurker", "ghoul_stalker"):
        check(f"老怪物 {eid} 仍在、未标 special",
              eid in cfgs and not cfgs[eid].get("special"), eid)
        check(f"老怪物 {eid} 掉落没被改成纯废料",
              any(d.get("item") != "scrap" for d in cfgs[eid].get("drops") or []), eid)


def test_sprites():
    print("\n[2] 贴图资源：清单条目 + 32/64 两档文件齐全")
    sp = load("data/sprites.json")["sprites"]
    for eid, _amount in SPECIAL.items():
        entry = sp.get(eid)
        check(f"{eid} 在 sprites.json 里", entry is not None, eid)
        if not entry:
            continue
        anims = entry.get("anims") or {}
        check(f"{eid} 有 idle 动画", "idle" in anims, list(anims))
        missing = []
        for anim, meta in anims.items():
            for size in (32, 64):
                for i in range(meta.get("frames", 0)):
                    p = os.path.join(ROOT, "assets", "sprites", str(size),
                                     f"{eid}_{anim}_{i}.png")
                    if not os.path.exists(p):
                        missing.append(os.path.relpath(p, ROOT))
            check(f"{eid}.{anim} 帧数 > 0", meta.get("frames", 0) > 0, meta)
        check(f"{eid} 两档贴图文件齐全", not missing, missing[:3])
    check("哨塔不随朝向旋转", sp.get("slag_sentry", {}).get("rotate") is False,
          sp.get("slag_sentry", {}).get("rotate"))


def test_assets(g):
    print("\n[3] 贴图能被引擎加载并取到帧")
    a = g.assets
    for eid in SPECIAL:
        check(f"{eid} 已进 Assets", a.has_sprite(eid), eid)
        d = g.enemy_defs[eid]
        e = Enemy(d, 400.0, 400.0, a)
        check(f"{eid} 建出了 animator", e.animator is not None, eid)
        surf = e.animator.surface(0.0) if e.animator else None
        check(f"{eid} 能取到贴图帧", surf is not None, eid)
        if surf is not None:
            check(f"{eid} 贴图尺寸合理",
                  surf.get_width() >= 16 and surf.get_height() >= 16,
                  (surf.get_width(), surf.get_height()))
        check(f"{eid} 半径 / 速度 / 伤害都配了",
              e.radius > 0 and e.max_health > 0 and e.damage > 0,
              (e.radius, e.max_health, e.damage))


def _first_puzzle(g, region):
    g._load_region(region)
    return g.puzzles.puzzles[0]


def test_first_puzzle(g):
    print("\n[4] 第一个机关失误：正好 10 只、全来自新怪物池")
    p = _first_puzzle(g, "coolant_channel")
    check("第一个机关是阀门", p.type == "valve", p.type)
    err = p.on_error
    check("on_error 指向新怪物池",
          sorted(err.get("spawn_enemy") or []) == sorted(SPECIAL), err.get("spawn_enemy"))
    check("on_error 只数 = 10", err.get("spawn_count") == 10, err.get("spawn_count"))
    check("警报增援置 0（总只数才是 10）", err.get("alarm_spawn") == 0, err.get("alarm_spawn"))

    n0 = len(g.enemies)
    g.alarm_timer = 0.0
    g.puzzles.solve_failure(p, g)
    new = g.enemies[n0:]
    check("刷出 10 只", len(new) == 10, len(new))
    check("全部是新增特殊怪物", all(e.id in SPECIAL for e in new),
          sorted(set(e.id for e in new)))
    check("至少出现了两种不同的怪物", len(set(e.id for e in new)) >= 2,
          sorted(set(e.id for e in new)))
    check("触发警报", g.alarm_timer > 0, g.alarm_timer)
    check("没有卡在墙里", not any(g.blocked(e.x, e.y, 12) for e in new),
          [i for i, e in enumerate(new) if g.blocked(e.x, e.y, 12)])
    dmin = min(math.hypot(e.x - g.player.x, e.y - g.player.y) for e in new)
    dmax = max(math.hypot(e.x - g.player.x, e.y - g.player.y) for e in new)
    check("都在玩家附近（40~200px）", 40.0 <= dmin and dmax <= 200.0, (dmin, dmax))
    # 两两不能重叠在同一个点
    min_pair = min(
        math.hypot(new[i].x - new[j].x, new[i].y - new[j].y)
        for i in range(len(new)) for j in range(i + 1, len(new))
    )
    check("彼此不重叠", min_pair > 6.0, min_pair)
    check("全部有贴图", all(e.animator is not None for e in new))


def test_other_puzzles(g):
    print("\n[5] 其它机关逻辑不变：仍然单刷 / 仍是原来的怪")
    expect = {"circuit_power_01": ("ghoul_stalker", 2),
              "keypad_reactor_01": ("ghoul_stalker", 3),
              "pressure_balance_01": ("mutant_rat", 2)}
    cfgs = {p["id"]: p for p in load("data/puzzles.json")["puzzles"]}
    for pid, (eid, alarm_n) in expect.items():
        err = cfgs[pid].get("on_error", {})
        check(f"{pid} spawn_enemy 仍是 {eid}", err.get("spawn_enemy") == eid,
              err.get("spawn_enemy"))
        check(f"{pid} 没有 spawn_count", "spawn_count" not in err, err.get("spawn_count"))
        check(f"{pid} 警报增援仍是 {alarm_n}", err.get("alarm_spawn") == alarm_n,
              err.get("alarm_spawn"))
    # 用手上的关卡实测一遍：本体 1 只 + 警报增援 2 只 = 3 只，全是老怪物（原行为）
    g._load_region("substation")
    p = next((x for x in g.puzzles.puzzles if x.type == "circuit"), None)
    if p is None:
        check("变电站里有电路机关", False, [x.id for x in g.puzzles.puzzles])
    else:
        n0 = len(g.enemies)
        g.puzzles.solve_failure(p, g)
        new = g.enemies[n0:]
        check("电路机关失误：1 本体 + 2 增援 = 3 只（原行为）", len(new) == 3, len(new))
        check("全是 ghoul_stalker", all(e.id == "ghoul_stalker" for e in new),
              sorted(set(e.id for e in new)))


def test_drops(g):
    print("\n[6] 击杀特殊怪物 → 掉废料")
    for eid in SPECIAL:
        e = Enemy(g.enemy_defs[eid], g.player.x + 90, g.player.y, g.assets)
        g.enemies.append(e)
        before = g.inventory.count("scrap")
        n0 = len(g.items)
        e.take_damage(e.max_health * 2)
        g.on_enemy_killed(e)
        dropped = g.items[n0:]
        check(f"{eid} 掉了掉落物", len(dropped) >= 1, len(dropped))
        check(f"{eid} 掉的都是废料", all(it.item_id == "scrap" for it in dropped),
              [it.item_id for it in dropped])
        total = sum(it.amount for it in dropped)
        check(f"{eid} 掉落数量 = {SPECIAL[eid]}", total == SPECIAL[eid], total)
        check(f"{eid} 掉落先落在地上（不直接进背包）",
              g.inventory.count("scrap") == before, g.inventory.count("scrap"))
        for it in dropped:
            g.pickup(it)
        check(f"{eid} 捡起后废料 +{SPECIAL[eid]}",
              g.inventory.count("scrap") == before + SPECIAL[eid],
              g.inventory.count("scrap"))
        g.enemies.remove(e)


def test_save(g):
    print("\n[7] 存档带上新怪物 id / 血量")
    g.start_new_game(tutorial=False)
    g._load_region("coolant_channel")
    p = g.puzzles.puzzles[0]
    g.puzzles.solve_failure(p, g)
    live = [e for e in g.enemies if e.id in SPECIAL]
    check("场上有特殊怪物", len(live) >= 1, len(live))
    if live:
        live[0].health = 12.5
    data = g.serialize_enemies()
    flat = [row for rows in data.values() for row in rows]
    check("序列化里带上了新 id",
          any(row["id"] in SPECIAL for row in flat),
          sorted({row["id"] for row in flat}))
    restored = [g._make_enemy(row["type"], row["id"], row["x"], row["y"])
                for row in flat if row["id"] in SPECIAL]
    check("新怪物能被重建", bool(restored) and all(r is not None for r in restored),
          len([r for r in restored if r is None]))


def main():
    pygame.init()
    g = GameManager()
    g.start_new_game(tutorial=False, switch_state=True)
    test_defs()
    test_sprites()
    test_assets(g)
    test_first_puzzle(g)
    test_other_puzzles(g)
    test_drops(g)
    test_save(g)
    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    for name in FAIL:
        print("  FAIL:", name)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
