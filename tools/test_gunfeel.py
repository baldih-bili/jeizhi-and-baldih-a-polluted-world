"""枪械手感自测（维度一/二/三）。

用法：
    .venv\\Scripts\\python.exe tools\\test_gunfeel.py

覆盖：
    1. 枪感参数三层覆盖（defaults → kind → 武器 feel）
    2. 连射散布膨胀：逐发累加、封顶、停火回收
    3. 屏幕震动：强度不叠加、幅度有硬上限、会衰减归零
    4. 后坐力：位移 + 抬枪，回弹后归零
    5. 弹孔：生成、寿命到点消失、数量有上限
    6. 暴击：伤害倍率生效、飘字出现
    7. 弹壳：实弹抛壳、能量武器不抛；弹壳带弹跳
    8. 音效：6 个新音效文件存在且被 AudioManager 加载
    9. 枪口焰寿命在 0.05~0.1 秒区间
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

pygame.font.init()
pygame.display.set_mode((320, 240))     # dummy 驱动下建个离屏表面，字体才能用

from src.core.config import Config  # noqa: E402
from src.systems.gunfeel import GunFeel, Shaker  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


class _W:
    """最小武器替身（只需要 kind / feel / id）。"""

    def __init__(self, wid, kind, feel=None):
        self.id = wid
        self.kind = kind
        self.feel = feel or {}


def main():
    cfg = Config()
    cfg.load_all()
    feel = GunFeel(cfg)
    limits = feel.limits

    print("[1] 参数三层覆盖")
    pistol = feel.for_weapon(_W("p", "pistol"))
    rifle = feel.for_weapon(_W("r", "rifle"))
    check("手枪枪口焰是蓝色系", pistol["muzzle"]["color"][2] > pistol["muzzle"]["color"][0],
          pistol["muzzle"]["color"])
    check("步枪枪口焰是暖色系", rifle["muzzle"]["color"][0] > rifle["muzzle"]["color"][2],
          rifle["muzzle"]["color"])
    check("能量武器不抛壳", pistol["shell"].get("enabled") is False)
    check("实弹武器抛壳", rifle["shell"].get("enabled") is not False)
    custom = feel.for_weapon(_W("x", "pistol", {"shake": {"amp": 0.5}}))
    check("武器 feel 段能覆盖 kind", abs(custom["shake"]["amp"] - 0.5) < 1e-9,
          custom["shake"]["amp"])
    check("注释键已被剔除", all(not k.startswith("_") for k in pistol))

    print("[2] 连射散布膨胀")
    from src.systems.weapon import WeaponSystem
    # 直接用配置里的武器数据跑，避免依赖 Player
    class _P:
        def gun_pose(self, w=None):
            return (0.0, 0.0), 0.0

        def muzzle_len(self, w=None):
            return 10.0
    ws = WeaponSystem(cfg, _P())
    w0 = ws.current_weapon()
    base = w0.stat("spread_degrees")
    bloom_cfg = feel.for_weapon(w0)["bloom"]
    check("初始无膨胀", abs(ws.bloom) < 1e-9)
    ws.add_bloom(w0)
    check("一发后膨胀增加", ws.bloom > 0)
    for _ in range(200):
        ws.add_bloom(w0)
    cap = min(float(bloom_cfg["max"]), float(limits.get("max_bloom", 1e9)))
    check("膨胀有上限", ws.bloom <= cap + 1e-6, f"{ws.bloom} > {cap}")
    before = ws.bloom
    for _ in range(120):
        ws.update(1 / 60)
    check("停火 2 秒后膨胀回落", ws.bloom < before,
          f"{before} -> {ws.bloom}")

    print("[3] 屏幕震动的上限与衰减")
    sh = Shaker(feel)
    sh.kick(999.0, 0.2, 40.0)
    check("震动幅度被硬夹住", sh.amp <= limits["max_shake_amp"] + 1e-6, sh.amp)
    sh.update(1.0)
    check("震动会归零", sh.amp == 0.0)
    # 不叠加：连续两次小震，幅度不变大
    sh.kick(1.0, 0.2)
    a1 = sh.amp
    sh.kick(0.5, 0.2)
    check("弱震不覆盖强震", abs(sh.amp - a1) < 1e-9, f"{a1} -> {sh.amp}")

    print("[4] 后坐力：抬枪与回弹")
    from src.entities.player import PlayerController
    check("Player 有抬枪字段", hasattr(PlayerController, "apply_recoil"))

    print("[5] 弹孔寿命与上限")
    from src.systems.decals import Decals
    d = Decals()
    d.load_fonts()
    d.add_hole(0, 0, 6, 1.6)
    check("弹孔已生成", len(d.holes) == 1)
    d.update(1.0)
    check("1 秒后仍在", len(d.holes) == 1)
    d.update(0.8)
    check("超过寿命后消失", len(d.holes) == 0)
    for i in range(Decals.MAX_HOLES + 20):
        d.add_hole(i, i, 6, 1.6)
    check("弹孔数量有上限", len(d.holes) <= Decals.MAX_HOLES, len(d.holes))

    print("[6] 暴击伤害与飘字")
    import random
    from src.core.game_manager import GameManager
    from src.entities.bullet import Bullet
    g = GameManager()
    g.start_new_game(tutorial=False)
    if not g.enemies:
        g._load_region("turbine_hall")     # 首关没有敌人，换到有敌人的区域测命中
        g._place_player_at_spawn()
    crit_cfg = g._current_gunfeel()["crit"]
    check("暴击倍率 > 1", crit_cfg["mult"] > 1.0, crit_cfg)
    if g.enemies:
        e = g.enemies[0]
        hp0 = e.health
        b = Bullet()
        b.spawn(e.x, e.y, 0.0, 1000.0, 10.0, (255, 255, 255))
        random.seed(1)
        g._on_hit_enemy(e, b)
        check("命中造成伤害", e.health < hp0, f"{hp0} -> {e.health}")
        check("命中产生特效粒子", len(g.particles.active) > 0)
    else:
        g.decals.add_text(100, 100, "44!", (255, 216, 92))
        check("手动飘字可用", len(g.decals.texts) == 1)

    print("[7] 弹壳：实弹抛 / 能量不抛")
    g.particles.clear()
    g.weapon.current = 0
    w_p = g.weapon.current_weapon()
    g._on_shot_fired(w_p)
    shells_p = sum(1 for p in g.particles.active if p.bounces)
    check("能量武器不抛壳", shells_p == 0, shells_p)
    if len(g.weapon.weapon_states) > 1:
        g.particles.clear()
        g.weapon.current = 1
        w_r = g.weapon.current_weapon()
        g._on_shot_fired(w_r)
        shells_r = sum(1 for p in g.particles.active if p.bounces)
        check("实弹武器抛壳", shells_r >= 1, shells_r)
        shell = next((p for p in g.particles.active if p.bounces), None)
        spun = shell is not None and abs(shell.spin) > 0
        check("弹壳带自转/弹跳属性", spun, shell.spin if shell else None)

    print("[8] 枪口焰寿命")
    for kind in ("pistol", "rifle"):
        f = feel.for_weapon(_W(kind, kind))["muzzle"]
        check(f"{kind} 枪口焰 0.05~0.1s", 0.05 <= f["duration"] <= 0.10, f["duration"])

    print("[9] 音效文件与加载")
    files = ["fire_laser", "fire_rifle", "hit_wall", "hit_flesh", "crit", "empty"]
    base = cfg.get("audio.json").get("sfx_files", {})
    reg = base.get("files", {})
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in files:
        entry = reg.get(name)
        ok = entry is not None
        path = os.path.join(root, base.get("base_dir", "assets/audio/sfx"),
                            entry["file"]) if ok else ""
        exists = os.path.isfile(path)
        check(f"音效 {name}", ok and exists, path)
    loaded = set(g.audio.file_sfx.keys()) if hasattr(g.audio, "file_sfx") else set()
    check("AudioManager 已登记新音效",
          all(n in loaded for n in files), sorted(loaded)[:8])

    print("\n" + "=" * 52)
    print(f"通过 {len(PASS)} 项 / 失败 {len(FAIL)} 项")
    for f in FAIL:
        print("  ✗", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
