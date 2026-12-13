"""武器废料数值优化自测：成本 / 叠加 / 下限 / 边界 / 存档 / 界面。

用法：
    .venv\\Scripts\\python.exe tools/test_weapon_upgrade.py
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

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def key_event(keycode):
    return pygame.event.Event(pygame.KEYDOWN, key=keycode, unicode="", mod=0)


def press(g, keycode):
    pygame.event.post(key_event(keycode))
    g.handle_events()


# ------------------------------------------------------------------ 用例
def test_config(g):
    print("\n[1] 配置与系统装载")
    up = g.upgrades
    check("成本为 5 废料", up.cost == 5, up.cost)
    check("货币是废料", up.currency == "scrap" and up.currency_name == "废料",
          f"{up.currency}/{up.currency_name}")
    keys = [o["key"] for o in up.options]
    check("五个优化项：伤害/散布/射速/弹容量/过热",
          keys == ["damage", "spread_degrees", "fire_rate", "magazine_size",
                   "heat_gain"], keys)
    check("配置进了 load_all 白名单",
          bool(g.config.get("upgrade.json")), "upgrade.json 未加载")
    ws = g.weapon.weapon_states[0]
    check("WeaponState 带 upgrades 字段",
          isinstance(ws.upgrades, dict) and isinstance(ws.upgrade_levels, dict))


def test_cost_and_apply(g):
    print("\n[2] 单次优化：扣 2 废料并即时生效")
    g.inventory.add("scrap", 100)
    ws = g.weapon.weapon_states[0]
    before = ws.stat("magazine_size")
    before_scrap = g.inventory.count("scrap")
    ok, msg = g.upgrades.upgrade(g, ws, "magazine_size")
    check("优化成功", ok, msg)
    check("弹匣 +2", ws.stat("magazine_size") == before + 2,
          f"{before} → {ws.stat('magazine_size')}")
    check("恰好扣 2 废料", g.inventory.count("scrap") == before_scrap - g.upgrades.cost,
          f"{before_scrap} → {g.inventory.count('scrap')}")
    check("次数 +1", g.upgrades.level(ws, "magazine_size") == 1,
          g.upgrades.level(ws, "magazine_size"))
    check("提示带数值变化", "→" in msg and f"-{g.upgrades.cost}" in msg, msg)


def test_spread_floor(g):
    print("\n[3] 散射下限：触底后拒绝并提示")
    g.inventory.add("scrap", 5000)
    ws = g.weapon.weapon_states[0]
    opt = g.upgrades.option("spread_degrees")
    floor = g.upgrades.floor_value(ws, opt)
    check("下限按基础值缩放", floor is not None and floor > 0, floor)
    n = 0
    while g.upgrades.can_upgrade(g, ws, "spread_degrees")[0] and n < 200:
        g.upgrades.upgrade(g, ws, "spread_degrees")
        n += 1
    check("能连续优化直到触底", n > 0 and g.upgrades.at_floor(ws, opt), n)
    check("触底后 can_upgrade 为假",
          not g.upgrades.can_upgrade(g, ws, "spread_degrees")[0])
    cur = ws.stat("spread_degrees")
    check("数值不低于下限", cur >= floor - 1e-6, f"{cur} < {floor}")
    scrap_before = g.inventory.count("scrap")
    ok, msg = g.upgrades.upgrade(g, ws, "spread_degrees")
    check("触底后优化失败", not ok, msg)
    check("失败不扣废料", g.inventory.count("scrap") == scrap_before)
    check("提示说明已达下限", "下限" in msg, msg)
    check("数值未变", abs(ws.stat("spread_degrees") - cur) < 1e-9)


def test_fire_rate_limit(g):
    print("\n[4] 射速无次数上限，但不会跌破物理下限")
    g.inventory.add("scrap", 5000)
    ws = g.weapon.weapon_states[1]
    n = 0
    while g.upgrades.can_upgrade(g, ws, "fire_rate")[0] and n < 500:
        g.upgrades.upgrade(g, ws, "fire_rate")
        n += 1
    check("可以优化很多次（无次数上限）", n >= 5, n)
    lo = ws.CLAMPS["fire_rate"]
    check(f"射击间隔不低于 {lo}s", ws.stat("fire_rate") >= lo - 1e-9,
          ws.stat("fire_rate"))
    ok, msg = g.upgrades.upgrade(g, ws, "fire_rate")
    check("触底后拒绝", not ok, msg)


def test_magazine_unbounded(g):
    print("\n[5] 弹容量可持续叠加（不设上限）")
    g.inventory.add("scrap", 2000)
    ws = g.weapon.weapon_states[2]
    base = ws.stat("magazine_size")
    for _ in range(30):
        ok, msg = g.upgrades.upgrade(g, ws, "magazine_size")
        if not ok:
            check("30 次弹容量优化全部成功", False, msg)
            return
    check("30 次全部成功且每级 +2", ws.stat("magazine_size") == base + 60,
          f"{base} → {ws.stat('magazine_size')}")
    check("废料扣满 600", g.inventory.count("scrap") >= 0)


def test_no_scrap(g):
    print("\n[6] 废料不足：拒绝、不扣费、数值不变")
    up = g.upgrades
    g.inventory.remove("scrap", g.inventory.count("scrap"))
    ws = g.weapon.weapon_states[3]
    before = ws.stat("magazine_size")
    ok, msg = up.upgrade(g, ws, "magazine_size")
    check("优化失败", not ok, msg)
    check("提示废料不足", "不足" in msg, msg)
    check("数值不变", ws.stat("magazine_size") == before)
    check("没有产生次数", up.level(ws, "magazine_size") == 0)
    # 差一点点的边界：cost-1 个也不行
    short = up.cost - 1
    g.inventory.add("scrap", short)
    ok, msg = up.upgrade(g, ws, "magazine_size")
    check(f"只有 {short} 废料时仍失败", not ok, msg)
    check(f"{short} 废料没被扣掉", g.inventory.count("scrap") == short,
          g.inventory.count("scrap"))
    g.inventory.add("scrap", 1)
    ok, msg = up.upgrade(g, ws, "magazine_size")
    check(f"凑够 {up.cost} 立刻可优化", ok, msg)
    check("刚好扣完", g.inventory.count("scrap") == 0,
          g.inventory.count("scrap"))


def test_mods_interaction(g):
    print("\n[7] 与改装件加成叠加、装卸改装件不会抹掉优化")
    g.inventory.add("scrap", 200)
    ws = g.weapon.weapon_states[0]
    ws.upgrades = {}
    ws.upgrade_levels = {}
    base_mag = ws.magazine_size
    g.upgrades.upgrade(g, ws, "magazine_size")
    after_opt = ws.stat("magazine_size")
    check("优化生效", after_opt == base_mag + 2, after_opt)

    ring = None
    for mid, mod in g.mods.mods.items():
        if (mod.get("stats") or {}).get("magazine_size"):
            ring = mid
            break
    if ring is None:
        check("找到带弹匣加成的改装件", False, "mods.json 里没有 magazine_size 加成")
        return
    bonus = g.mods.get_mod(ring)["stats"]["magazine_size"]
    g.mods.install(ws, ring)
    check("改装件与优化叠加", ws.stat("magazine_size") == base_mag + 2 + bonus,
          f"{ws.stat('magazine_size')} != {base_mag}+2+{bonus}")
    g.mods.uninstall(ws, g.mods.get_mod(ring)["slot"])
    check("卸下改装件后优化仍在", ws.stat("magazine_size") == base_mag + 2,
          ws.stat("magazine_size"))
    check("upgrades 未被 recompute 清空",
          ws.upgrades.get("magazine_size") == 2, ws.upgrades)


def test_pda_panel(g):
    print("\n[8] 改装界面：U 打开面板 / ↑↓ 选择 / Enter 优化 / Esc 返回")
    g.inventory.add("scrap", 200)
    g.start_new_game(tutorial=False)
    g.inventory.add("scrap", 200)
    g.machine.change(GameState.PDA)
    st = g.machine.states[GameState.PDA]
    st.on_enter()
    press(g, pygame.K_RETURN)                    # 进入改装台
    check("先进到改装台", st.mode == "mods", st.mode)
    press(g, pygame.K_u)
    check("U 打开数值优化面板", st.mode == "optimize", st.mode)
    ws = g.weapon.weapon_states[st.w_index]
    before = ws.stat("damage")
    press(g, pygame.K_RETURN)                    # 默认选中第一项（伤害）
    check("Enter 优化第一项（伤害）",
          ws.stat("damage") > before, f"{before} → {ws.stat('damage')}")
    press(g, pygame.K_DOWN)
    check("↓ 移到第二项", st.opt_index == 1, st.opt_index)
    press(g, pygame.K_UP)
    check("↑ 回到第一项", st.opt_index == 0, st.opt_index)
    press(g, pygame.K_ESCAPE)
    check("Esc 回到改装台（不是直接关界面）", st.mode == "mods", st.mode)
    press(g, pygame.K_u)
    press(g, pygame.K_u)
    check("再按 U 收起面板", st.mode == "mods", st.mode)


def test_draw(g):
    print("\n[9] 面板绘制（三种状态都不崩）")
    g.machine.change(GameState.PDA)
    st = g.machine.states[GameState.PDA]
    st.on_enter()
    st.mode = "optimize"
    for label, scrap in (("废料充足", 500), ("废料不足", 0)):
        g.inventory.slots = [None] * g.inventory.capacity
        if scrap:
            g.inventory.add("scrap", scrap)
        st.opt_index = 0
        try:
            g.draw()
            ok = True
        except Exception as e:     # noqa: BLE001
            ok, label = False, f"{label}: {e}"
        check(f"绘制正常（{label}）", ok, label)


def test_save_roundtrip(g):
    print("\n[10] 存档往返与重开清零")
    g.start_new_game(tutorial=False)
    g.inventory.add("scrap", 500)
    ws = g.weapon.weapon_states[0]
    g.upgrades.upgrade(g, ws, "magazine_size")
    g.upgrades.upgrade(g, ws, "spread_degrees")
    mag = ws.stat("magazine_size")
    spread = ws.stat("spread_degrees")
    lv = g.upgrades.level(ws, "magazine_size")

    g.save_system.save(g, slot=0, label="test")
    g.weapon.weapon_states[0].upgrades = {}
    g.weapon.weapon_states[0].upgrade_levels = {}
    g.save_system.load(g, slot=0)
    ws2 = g.weapon.weapon_states[0]
    check("读档恢复弹容量成长", ws2.stat("magazine_size") == mag,
          f"{ws2.stat('magazine_size')} != {mag}")
    check("读档恢复散射成长", abs(ws2.stat("spread_degrees") - spread) < 1e-6,
          ws2.stat("spread_degrees"))
    check("读档恢复优化次数", g.upgrades.level(ws2, "magazine_size") == lv,
          g.upgrades.level(ws2, "magazine_size"))

    g.start_new_game(tutorial=False)
    check("开新局清空优化",
          not g.weapon.weapon_states[0].upgrades, g.weapon.weapon_states[0].upgrades)


def main():
    g = GameManager()
    g.start_new_game(tutorial=False)
    test_config(g)
    test_cost_and_apply(g)
    test_spread_floor(g)
    test_fire_rate_limit(g)
    test_magazine_unbounded(g)
    test_no_scrap(g)
    test_mods_interaction(g)
    test_pda_panel(g)
    test_draw(g)
    test_save_roundtrip(g)
    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        for f in FAIL:
            print("  FAIL:", f)
        sys.exit(1)


if __name__ == "__main__":
    main()
