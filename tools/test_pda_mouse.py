"""PDA 工作台鼠标化自测：热区点击 / 滚轮滚动 / 悬浮高亮 / 布局不越界。

用法：
    .venv\\Scripts\\python.exe tools/test_pda_mouse.py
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
from src.core.states import pda as pda_mod  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def click(g, pos, button=1):
    ev = pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=button)
    g.machine.handle_event(ev)


def wheel(g, pos, dy):
    ev = pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=dy, pos=pos, flipped=False,
                            which=0, touch=False, window=None)
    g.machine.handle_event(ev)


def move(g, pos):
    ev = pygame.event.Event(pygame.MOUSEMOTION, pos=pos, rel=(0, 0), buttons=(0, 0, 0))
    g.machine.handle_event(ev)


def frame(g, n=3):
    """走几帧，让 draw 建立热区表。"""
    for _ in range(n):
        g.machine.update(1 / 60)
        g.machine.draw(g.screen)


def hot_rect(st, kind, value=None):
    for rect, k, v in st._hot:
        if k == kind and (value is None or v == value):
            return rect
    return None


def settle(g):
    """进入 PDA 并准备一批改装件 / 废料（先清包，避免格子满了加不进去）。"""
    g.inventory.slots = [None] * g.inventory.capacity
    g.inventory.add("scrap", 200)
    for mid in list(g.mods.mods.keys())[:14]:
        g.inventory.add(mid, 1)
    g.machine.change(GameState.PDA)
    st = g.machine.states[GameState.PDA]
    st.on_enter()
    frame(g)
    return st


# ------------------------------------------------------------------ 用例
def test_layout(g):
    print("\n[1] 布局：武器列表不越过分隔线，行数按可视高度算")
    st = settle(g)
    sep = st._sep_y()
    rows = (sep - 18 - pda_mod.LIST_TOP) // pda_mod.W_ROW_H
    total = len(g.weapon.weapon_states)
    check(f"720p 下可分到 {rows} 行（武器 {total} 把）", rows >= 6, rows)
    rects = [r for r, k, v in st._hot if k == "weapon"]
    check("每把武器都有热区", len(rects) == min(total, rows), len(rects))
    lowest = max((r.bottom for r in rects), default=0)
    check("最下面一行没有压到分隔线", lowest <= sep - 18,
          f"{lowest} vs {sep - 18}")
    mods_rect = hot_rect(st, "slot")
    check("分类标签在分隔线下方", mods_rect is not None and mods_rect.top > sep,
          mods_rect)
    hots = {k for _r, k, _v in st._hot}
    check("热区覆盖 武器/分类/改装件/顶部按钮",
          {"weapon", "slot", "mod", "mode", "close"} <= hots, sorted(hots))


def test_click_weapon(g):
    print("\n[2] 点击武器：选中 → 再点进入改装台")
    st = settle(g)
    st.mode = "weapons"
    frame(g)
    rect = hot_rect(st, "weapon", 4)
    click(g, rect.center)
    check("点第 5 把 → 选中它", st.w_index == 4, st.w_index)
    check("单击只选中，不跳转模式", st.mode == "weapons", st.mode)
    frame(g)
    click(g, hot_rect(st, "weapon", 4).center)
    check("再点同一条 → 进入改装台", st.mode == "mods", st.mode)
    click(g, hot_rect(st, "weapon", 4).center)
    check("改装台里再点同一条 → 退回武器列表", st.mode == "weapons", st.mode)


def test_click_slot_and_mod(g):
    print("\n[3] 点击分类标签 / 点击改装件安装与卸下")
    st = settle(g)
    st.mode = "mods"
    frame(g)
    click(g, hot_rect(st, "slot", 2).center)
    check("点「瞄具」→ 切到第 3 个分类", st.slot_index == 2, st.slot_index)
    frame(g)
    mods = st._mods_for_slot()
    check("瞄具分类有可点条目", bool(mods), len(mods))
    if not mods:
        return
    ws = g.weapon.weapon_states[st.w_index]
    rect = hot_rect(st, "mod", 0)
    click(g, rect.center)
    slot = (g.mods.get_mod(mods[0]) or {}).get("slot")
    check("点击条目 → 装上该改装件", ws.mods.get(slot) == mods[0], ws.mods.get(slot))
    frame(g)
    click(g, hot_rect(st, "mod", 0).center)
    check("再点同一条 → 卸下", ws.mods.get(slot) != mods[0], ws.mods.get(slot))


def test_topbar(g):
    print("\n[4] 顶部工具条：数值优化 / 商店 / 关闭 可点")
    st = settle(g)
    click(g, hot_rect(st, "mode", "optimize").center)
    check("点「数值优化」→ 打开浮层", st.mode == "optimize", st.mode)
    frame(g)
    click(g, hot_rect(st, "mode", "optimize").center)
    check("再点一次 → 收起浮层", st.mode == "mods", st.mode)
    frame(g)
    click(g, hot_rect(st, "mode", "shop").center)
    check("点「商店」→ 商店模式", st.mode == "shop", st.mode)
    frame(g)
    click(g, hot_rect(st, "close").center)
    check("点「关闭」→ 回游戏", g.machine.current_name == GameState.PLAYING,
          g.machine.current_name)


def test_optimize_click(g):
    print("\n[5] 数值优化：点「过热」条目真的扣废料并降系数")
    st = settle(g)
    st.mode = "optimize"
    frame(g)
    idx = next(i for i, o in enumerate(g.upgrades.options) if o["key"] == "heat_gain")
    rect = hot_rect(st, "opt", idx)
    check("过热优化项有热区", rect is not None, idx)
    ws = g.weapon.weapon_states[st.w_index]
    before = ws.stat("heat_gain")
    scrap = g.inventory.count("scrap")
    click(g, rect.center)
    check("点击后过热系数下降", ws.stat("heat_gain") < before,
          f"{before} → {ws.stat('heat_gain')}")
    check("扣了 5 废料", g.inventory.count("scrap") == scrap - 5,
          f"{scrap} → {g.inventory.count('scrap')}")
    check("选中项跟着点到的那条走", st.opt_index == idx, st.opt_index)


def test_wheel(g):
    print("\n[6] 滚轮：列表区滚动 / 面板区不误触")
    st = settle(g)
    st.mode = "weapons"
    frame(g)
    w_zone = pygame.Rect(60, pda_mod.LIST_TOP, 200, 120)
    st.w_index = 3
    wheel(g, w_zone.center, -1)
    check("武器区向下滚 → 选中下一把", st.w_index == 4, st.w_index)
    wheel(g, w_zone.center, 1)
    check("向上滚 → 回到上一把", st.w_index == 3, st.w_index)
    st.w_index = 0
    wheel(g, w_zone.center, 1)
    check("滚到顶不越界（不循环绕到末尾）", st.w_index == 0, st.w_index)

    st.mode = "mods"
    st.slot_index = 0
    st.mod_index = 0
    frame(g)
    mods = st._mods_for_slot()
    wheel(g, pygame.Rect(200, st._sep_y() + 60, 200, 40).center, -1)
    check("配件库区滚动 → 选中下一件", st.mod_index == min(1, len(mods) - 1), st.mod_index)

    st.mode = "optimize"
    frame(g)
    st.opt_index = 0
    wheel(g, pygame.Rect(g.sw // 2, g.sh // 2, 40, 40).center, -1)
    check("优化浮层滚动 → 选中下一项", st.opt_index == 1, st.opt_index)


def test_hover(g):
    print("\n[7] 悬浮高亮")
    st = settle(g)
    st.mode = "weapons"
    frame(g)
    rect = hot_rect(st, "weapon", 2)
    move(g, rect.center)
    check("移到武器上 → hover 命中", st._hover == ("weapon", 2), st._hover)
    move(g, (g.sw - 4, g.sh - 4))
    check("移开后 hover 清空", st._hover is None, st._hover)


def test_shop_click(g):
    print("\n[8] 商店：点击商品购买")
    st = settle(g)
    click(g, hot_rect(st, "mode", "shop").center)
    frame(g)
    goods = g.shop.available()
    check("商店有商品", bool(goods), len(goods))
    if not goods:
        return
    rect = hot_rect(st, "shop", 0)
    check("商品有热区", rect is not None, 0)
    before = g.inventory.count(goods[0]["item"])
    click(g, rect.center)
    check("点击后拿到商品", g.inventory.count(goods[0]["item"]) > before,
          g.inventory.count(goods[0]["item"]))


def test_relayout_draw(g):
    print("\n[9] 三种模式连续绘制不崩、热区每次重建")
    st = settle(g)
    ok = True
    detail = ""
    for mode in ("weapons", "mods", "optimize", "shop", "mods"):
        st.mode = mode
        try:
            st._hot = []
            frame(g, 2)
            if not st._hot:
                ok, detail = False, f"{mode} 没建立热区"
                break
        except Exception as e:      # noqa: BLE001
            ok, detail = False, f"{mode}: {e}"
            break
    check("模式轮转绘制正常", ok, detail)
    st.mode = "mods"
    frame(g, 1)
    n1 = len(st._hot)
    frame(g, 1)
    check("热区表不累积（每帧重建）", len(st._hot) == n1, f"{n1} → {len(st._hot)}")


def main():
    pygame.init()
    g = GameManager()
    g.start_new_game(tutorial=False, switch_state=True)
    for fn in (test_layout, test_click_weapon, test_click_slot_and_mod, test_topbar,
               test_optimize_click, test_wheel, test_hover, test_shop_click,
               test_relayout_draw):
        try:
            fn(g)
        except Exception as e:      # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{fn.__name__} 未抛异常", False, e)

    print(f"\n=== 通过 {len(PASS)} / {len(PASS) + len(FAIL)}")
    if FAIL:
        for name in FAIL:
            print("  FAIL", name)
        sys.exit(1)


if __name__ == "__main__":
    main()
