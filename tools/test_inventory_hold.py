"""背包长按连续使用自测（v7.16）。

覆盖：
1. 单按一次只消耗 1 个；
2. 按住不放 → 0.3 秒后按 0.1 秒的节奏连续使用；
3. 松手立刻停；
4. 堆叠用完自动停（不会越用）；
5. 满血 / 无污染 / 备弹满 → 拒绝使用且不消耗（长按不会浪费）；
6. 空格子不进入长按状态；
7. 换格子会中断连发。

用法：
    .venv\\Scripts\\python.exe tools/test_inventory_hold.py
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
from src.core.states import inventory as inv_mod  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def enter(g):
    g.machine.change(GameState.INVENTORY)
    return g.machine.current


def key_down(st, key=pygame.K_RETURN):
    st.handle_event(pygame.event.Event(pygame.KEYDOWN, key=key))


def key_up(st, key=pygame.K_RETURN):
    st.handle_event(pygame.event.Event(pygame.KEYUP, key=key))


def hold(st, seconds, dt=1 / 60):
    n = int(round(seconds / dt))
    for _ in range(n):
        st.update(dt)


def main():
    pygame.init()
    pygame.display.set_mode((1280, 720))
    g = GameManager()
    g.start_new_game(tutorial=False, switch_state=True)

    print("[1] 单按只用一个")
    g.inventory.add("radaway", 5)
    g.player.contamination = 10000.0
    st = enter(g)
    st.cursor = 0
    c0 = g.inventory.count("radaway")
    key_down(st)
    check("按一次消耗 1 个", g.inventory.count("radaway") == c0 - 1,
          (c0, g.inventory.count("radaway")))
    check("污染按效果下降 300", abs(g.player.contamination - 9700.0) < 1e-6,
          g.player.contamination)
    check("进入了长按待发状态", st._hold_key == pygame.K_RETURN, st._hold_key)

    print("[2] 按住不放连续使用")
    g.inventory.add("radaway", 9)
    c1 = g.inventory.count("radaway")
    hold(st, 1.0)
    used = c1 - g.inventory.count("radaway")
    check("按住 1 秒用了多个", used >= 4, used)
    check("首段有 0.3 秒延迟（不会一次刷爆）", used <= 8, used)

    print("[3] 松手立刻停")
    key_up(st)
    check("KEYUP 清掉长按状态", st._hold_key is None, st._hold_key)
    c2 = g.inventory.count("radaway")
    hold(st, 0.5)
    check("松手后不再消耗", g.inventory.count("radaway") == c2,
          (c2, g.inventory.count("radaway")))

    print("[4] 用完自动停")
    while g.inventory.has("radaway"):
        g.inventory.remove("radaway", 1)
    g.inventory.add("radaway", 2)
    g.player.contamination = 10000.0
    st = enter(g)
    st.cursor = 0
    key_down(st)
    hold(st, 2.0)
    check("恰好用完 2 个就停", g.inventory.count("radaway") == 0,
          g.inventory.count("radaway"))
    check("用完后长按状态自动清除", st._hold_key is None, st._hold_key)

    print("[5] 无效物品不消耗（长按不会浪费）")
    # 满血用医疗包
    g.inventory.add("medkit", 3)
    st = enter(g)
    st.cursor = 0
    g.player.health = g.player.max_health
    n0 = g.inventory.count("medkit")
    key_down(st)
    hold(st, 1.0)
    check("满血时医疗包一个都不消耗", g.inventory.count("medkit") == n0,
          (n0, g.inventory.count("medkit")))
    check("满血时不进入长按", st._hold_key is None, st._hold_key)
    # 没污染用抗辐射宁
    g.inventory.add("radaway", 2)
    st = enter(g)
    st.cursor = 0
    g.player.contamination = 0.0
    keep = g.inventory.count("radaway")
    key_down(st)
    hold(st, 1.0)
    check("无污染时抗辐射宁不消耗", g.inventory.count("radaway") == keep,
          (keep, g.inventory.count("radaway")))

    print("[6] 备弹满时弹匣不消耗")
    g.inventory.add("ammo", 3)
    st = enter(g)
    st.cursor = 0
    w = g.weapon.current_weapon()
    w.reserve = w.reserve_cap
    n1 = g.inventory.count("ammo")
    key_down(st)
    hold(st, 1.0)
    check("备弹已满时弹匣不消耗", g.inventory.count("ammo") == n1,
          (n1, g.inventory.count("ammo")))

    print("[7] 空格子不进入长按")
    for i, s in enumerate(g.inventory.slots):
        if s is None:
            st.cursor = i
            break
    key_down(st)
    check("空格子上按 Enter 不进入长按", st._hold_key is None, st._hold_key)

    print("[8] 换格子中断连发")
    g.inventory.add("radaway", 6)
    st = enter(g)
    st.cursor = 0
    g.player.contamination = 10000.0
    key_down(st)
    hold(st, 0.5)
    moved = g.inventory.count("radaway")
    st.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RIGHT))
    check("按方向键后长按被清掉", st._hold_key is None, st._hold_key)
    hold(st, 1.0)
    check("换格子后不再继续消耗", g.inventory.count("radaway") == moved,
          (moved, g.inventory.count("radaway")))

    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        for f in FAIL:
            print("  失败:", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
