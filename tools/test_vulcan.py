"""「火神 · 2180 重机枪」自测。

覆盖：
    1. 武器表 / 弹匣 100 / 备弹 300 / 全自动 / 极短射击间隔
    2. 单发伤害低于步枪（高射速的代价）
    3. 持枪移速 -20%
    4. 按住左键：约 5.5 秒倾泻完 100 发，且全程不过热锁死
    5. 换弹：3.4 秒回满 100 发，备弹 -100
    6. 音效 fire_mg 已注册且文件存在
    7. 枪感 mg 段：震屏 / 散布 / 枪口焰都比步枪更凶
    8. 贴图存在、准星 mg 分支可渲染

用法：.venv\\Scripts\\python.exe tools/test_vulcan.py
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402
from src.core.paths import resource_dir  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def main():
    g = GameManager()
    g.start_new_game(tutorial=False, switch_state=False)

    ids = [w.id for w in g.weapon.weapon_states]
    check("武器表里有火神", "vulcan" in ids, ids)
    idx = ids.index("vulcan")
    mg = g.weapon.weapon_states[idx]
    rifle = next((w for w in g.weapon.weapon_states if w.id == "storm"), None)
    pistol = next((w for w in g.weapon.weapon_states if w.id == "firefly"), None)

    print("[1] 参数")
    check("弹匣 100 发", mg.magazine == 100, mg.magazine)
    check("备弹 300 发", mg.reserve_cap == 300, mg.reserve_cap)
    check("初始化备弹就是 300", mg.reserve == 300, mg.reserve)
    check("全自动", bool(mg.auto))
    check("射击间隔 ≤ 0.06s", mg.stat("fire_rate") <= 0.06, mg.stat("fire_rate"))
    check("散布比步枪大", mg.stat("spread_degrees") > rifle.stat("spread_degrees"),
          (mg.stat("spread_degrees"), rifle.stat("spread_degrees")))

    print("[2] 伤害平衡")
    dps_mg = mg.stat("damage") / mg.stat("fire_rate")
    dps_rifle = rifle.stat("damage") / rifle.stat("fire_rate")
    check("单发低于步枪", mg.stat("damage") < rifle.stat("damage"),
          (mg.stat("damage"), rifle.stat("damage")))
    check("持续 DPS 不高于步枪", dps_mg <= dps_rifle * 1.05,
          f"MG {dps_mg:.0f} / 步枪 {dps_rifle:.0f}")
    check("一个弹匣总伤害远高于步枪单匣",
          mg.stat("damage") * 100 > rifle.stat("damage") * 30 * 1.5,
          f"{mg.stat('damage') * 100:.0f} vs {rifle.stat('damage') * 30:.0f}")

    print("[3] 移速惩罚")
    check("武器移速系数 0.8", abs(mg.move_mult - 0.8) < 1e-6, mg.move_mult)
    g.player._blocked = lambda x, y: False          # 只测速度，屏蔽碰撞干扰
    base = {"left": False, "right": True, "up": False, "down": False,
            "sprint": False}
    aim = (g.player.x + 200, g.player.y)

    def run(dist_seconds=0.5):
        g.player.x, g.player.y = 600.0, 600.0
        for _ in range(int(dist_seconds * 60)):
            g.player.update(1 / 60, base, aim)
        return g.player.x - 600.0

    g.weapon.set_index(ids.index("storm"))
    g.player.weapon_move_mult = rifle.move_mult
    d_rifle = run()
    g.weapon.set_index(idx)
    g.player.weapon_move_mult = mg.move_mult
    d_mg = run()
    ratio = d_mg / max(1e-6, d_rifle)
    check("持重机枪走得更慢（≈0.8 倍）", 0.72 <= ratio <= 0.88, round(ratio, 3))

    print("[4] 按住左键泼水")
    g.weapon.set_index(idx)
    g.player.weapon_move_mult = 1.0
    mg.ammo, mg.reserve = mg.magazine, mg.reserve_cap
    g.weapon.cooldown = 0.0
    g.weapon.heat = 0.0
    g.weapon.jam_timer = 0.0
    shots = 0
    t = 0.0
    dt = 1 / 60
    jammed = False
    max_heat = 0.0
    while mg.ammo > 0 and t < 12.0:
        if g.weapon.try_fire(0.0):
            shots += 1
        g.weapon.update(dt)
        max_heat = max(max_heat, g.weapon.heat)
        if g.weapon.jam_timer > 0:
            jammed = True
        t += dt
    check("打完 100 发", shots == 100, shots)
    check("倾泻时长 4.4~5.6 秒", 4.4 <= t <= 5.6, round(t, 2))
    check("全程没有过热锁死", not jammed, f"max_heat={max_heat:.0f}")
    check("热量始终低于报警线", max_heat < 70.0, round(max_heat, 1))

    print("[5] 换弹")
    g.weapon.reserve = mg.reserve_cap
    g.weapon.cooldown = 0.0
    g.weapon.start_reload()
    t = 0.0
    while g.weapon.is_reloading and t < 6.0:
        g.weapon.update(dt)
        t += dt
    check("换弹耗时 ≈3.4 秒", 3.2 <= t <= 3.8, round(t, 2))
    check("弹匣回满", mg.ammo == 100, mg.ammo)
    check("备弹扣掉 100", mg.reserve == 200, mg.reserve)

    print("[6] 音效")
    sfx = getattr(g.audio, "file_sfx", {})
    check("fire_mg 已登记", "fire_mg" in sfx or "fire_mg" in g.audio.sfx, list(sfx)[:6])
    path = os.path.join(resource_dir(), "assets", "audio", "sfx", "fire_mg.wav")
    check("fire_mg.wav 存在", os.path.exists(path), path)

    print("[7] 枪感")
    gf_mg = g.gunfeel.for_weapon(mg)
    gf_rifle = g.gunfeel.for_weapon(rifle)
    check("震屏比步枪强",
          gf_mg["shake"]["amp"] > gf_rifle["shake"]["amp"],
          (gf_mg["shake"]["amp"], gf_rifle["shake"]["amp"]))
    check("散布上限比步枪大",
          gf_mg["bloom"]["max"] > gf_rifle["bloom"]["max"],
          (gf_mg["bloom"]["max"], gf_rifle["bloom"]["max"]))
    check("抬枪幅度比步枪大",
          gf_mg["recoil"]["lift"] > gf_rifle["recoil"]["lift"],
          (gf_mg["recoil"]["lift"], gf_rifle["recoil"]["lift"]))
    check("开火音效指向 fire_mg", gf_mg["sfx"]["fire"] == "fire_mg", gf_mg["sfx"]["fire"])
    check("震屏幅度已被上限夹住",
          gf_mg["shake"]["amp"] <= g.gunfeel.limit("max_shake_amp", 4.0),
          gf_mg["shake"]["amp"])

    print("[8] 贴图与准星")
    check("武器贴图已加载", g.assets.has_weapon("vulcan"))
    g.weapon.set_index(idx)
    g.machine.change(__import__("src.core.game_state", fromlist=["GameState"]).GameState.PLAYING)
    g.player.x, g.player.y = 700.0, 700.0
    g.camera.snap(g.player.x, g.player.y)
    g.draw()
    check("持重机枪整帧渲染通过", True)

    pygame.quit()
    print("\n" + "=" * 52)
    print(f"通过 {len(PASS)} 项 / 失败 {len(FAIL)} 项")
    for f in FAIL:
        print("  ✗", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
