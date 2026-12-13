"""端到端冒烟验证：headless 驱动真实 GameManager，遍历全部界面/系统并截图。

用途：改动后快速确认「整链路可运行、界面无占位残留、战斗/存档/死亡/结局无异常」。
输出：smoke_out/*.png（截图）与终端报告。
用法：
    .venv\\Scripts\\python.exe tools\\smoke_test.py
"""

import os
import sys
import traceback

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pygame  # noqa: E402

# 把存档目录重定向到 smoke_out/，避免覆盖玩家真实存档（SaveSystem 用 saves_dir()）
import src.core.save_system as _save_system  # noqa: E402

OUT = os.path.join(ROOT, "smoke_out")
SAVE_TMP = os.path.join(OUT, "saves")
os.makedirs(SAVE_TMP, exist_ok=True)
_save_system.saves_dir = lambda: SAVE_TMP

from src.core.game_manager import GameManager  # noqa: E402
from src.core.game_state import GameState  # noqa: E402
from src.entities.enemy import Enemy  # noqa: E402

results = []
g = GameManager()


def step(name, fn):
    try:
        fn()
        results.append(f"  OK   {name}")
    except Exception as e:  # noqa: BLE001
        results.append(f"  FAIL {name}: {e}")
        results.append(traceback.format_exc())


def shot(name):
    g.draw()
    pygame.image.save(g.screen, os.path.join(OUT, name + ".png"))


def tick(n=3):
    for _ in range(n):
        g.time += 1 / 60
        g.update_world(1 / 60)
        g.machine.update(1 / 60)


# 1) 主菜单
step("主菜单绘制", lambda: shot("01_menu"))


# 2) 新手教学（训练模拟舱）
def tutorial_flow():
    g.start_new_game()                 # 默认带教学
    assert g.machine.current_name == GameState.TUTORIAL, "新游戏应先播放说明卡"
    assert g.region_mgr.current_id == "training_sim", "新游戏应进入训练模拟舱"
    assert g.tutorial.active and g.tutorial_mode, "教学未启动"
    shot("78_tutorial_intro")

    # 推到第一个动作步骤，截 HUD 提示条
    while g.tutorial.step and g.tutorial.step["mode"] == "card":
        g.advance_tutorial_card()
    tick(2)
    shot("80_tutorial_act")

    # 无敌：训练中不掉血
    hp = g.player.health
    g.damage_player(80)
    assert g.player.health == hp, "训练模拟舱内应无敌"

    # 背包塞东西，验证进入实战时被清空
    g.inventory.add("radaway", 3)

    # 走完全部步骤（卡片 Enter / 动作直接计数）
    guard = 0
    while g.tutorial.active and guard < 80:
        guard += 1
        s = g.tutorial.step
        if s is None:
            break
        if s["mode"] == "card":
            g.advance_tutorial_card()
            continue
        goal = s["goal"]
        kind = goal["type"]
        if kind == "radiation":
            g.tutorial.stats["radiation"] = 1
        elif kind == "exit":
            g.tutorial.notify("exit", 1)
        else:
            g.tutorial.notify(kind, goal.get("value", 1))
        g.tutorial.update(1 / 60, g)

    assert not g.tutorial.active, "教学未完成"
    assert g.region_mgr.current_id == "pipe_entrance", "教学结束应进入实战首关"
    assert not g.tutorial_mode, "训练模式应关闭"
    assert g.machine.current_name == GameState.PLAYING
    assert g.reactor.active, "实战首关应启动反应堆危机"
    counts = {}
    for st in g.inventory.slots:
        if st:
            counts[st.item.id] = counts.get(st.item.id, 0) + st.amount
    assert counts.get("radaway", 0) <= 2, f"进入首关应清空背包: {counts}"
    shot("79_tutorial_done")
step("新手教学：训练舱无敌 · 说明卡/动作引导 · 结束清空背包进入首关", tutorial_flow)

# 3) 新游戏（跳过教学）+ 遍历全部区域
step("新游戏", lambda: g.start_new_game(tutorial=False))
for i, r in enumerate(g.region_mgr.region_defs):
    def go(r=r, i=i):
        g._load_region(r["id"])
        x, y = g.region_mgr.entry_pixel()
        g.player.x, g.player.y = float(x), float(y)
        g.camera.snap(x, y)
        tick(2)
        shot(f"region_{i:02d}_{r['id']}")
    step(f"区域 {r['id']}", go)


# 3) 战斗
def combat():
    for _ in range(40):
        g.weapon.try_fire(0.3)
        tick(1)
    for e in list(g.enemies)[:3]:
        e.take_damage(999999)
        g.on_enemy_killed(e)
    tick(2)
step("战斗·射击与击杀", combat)


# 4) Boss
def boss():
    b = next((e for e in g.enemies if e.type == "boss"), None)
    if b is None:
        from src.entities.boss import Boss
        bd = list(g.boss_defs.values())[0]
        bx, by = g._find_boss_spawn()
        b = Boss(bd, bx, by, g.assets)
        g.enemies.append(b)
    g.player.x, g.player.y = b.x - 120, b.y
    g.camera.snap(g.player.x, g.player.y)
    b.take_damage(1)
    tick(2)
    shot("20_boss")
step("Boss 血条", boss)


# 5) 覆盖式界面
def paused_menu():
    g.machine.change(GameState.PAUSED)
    shot("30_paused")
def paused_slots():
    st = g.machine.states[GameState.PAUSED]
    st.mode = st.SAVE
    shot("31_slots")
    st.mode = st.MENU
    g.machine.change(GameState.PLAYING)
step("暂停菜单", paused_menu)
step("暂停·存档槽", paused_slots)
step("背包", lambda: (g.machine.change(GameState.INVENTORY), shot("32_inventory")))
step("任务日志", lambda: (g.machine.change(GameState.JOURNAL), shot("33_journal")))
step("大地图", lambda: (g.machine.change(GameState.MAP), shot("34_map")))
step("PDA 改装", lambda: (g.machine.change(GameState.PDA), shot("35_pda")))
step("设置界面", lambda: (g.open_settings(), shot("36_settings")))
step("回归 PLAYING", lambda: g.machine.change(GameState.PLAYING))


# 6) 对话
def dialog():
    from src.entities.npc import NPC
    data = g.config.get("npcs.json").get("npcs", [])[0]
    npc = NPC(data, g.player.x + 20, g.player.y)
    g.npcs = [npc]
    g.start_dialog(npc)
    shot("37_dialog")
    g.end_dialog()
step("NPC 对话", dialog)


# 7) 谜题
def puzzle():
    # 机关只在部分区域生成（level 1/4/8）：自动找到第一个含谜题的区域
    target = None
    for r in g.region_mgr.region_defs:
        g._load_region(r["id"])
        if g.puzzles.puzzles:
            target = (r, g.puzzles.puzzles[0])
            break
    assert target, "没有任何区域生成谜题"
    g.machine.states[GameState.PUZZLE].open(target[1])
    g.machine.change(GameState.PUZZLE)
    shot("38_puzzle")
    g.machine.change(GameState.PLAYING)
step("机关谜题", puzzle)


# 7b) M6 扩容：11 区 12 个机关 + 压力平衡交互 + 门控
def puzzles_m6():
    from data.regions import REGIONS, PUZZLE_PLAN
    total = 0
    for r in REGIONS:
        if r.get("tutorial"):
            continue
        rid = r["id"]
        g._load_region(rid)
        ps = g.puzzles.puzzles
        expect = len(PUZZLE_PLAN.get(rid, []))
        assert len(ps) == expect, f"{rid}: 期望 {expect} 个机关，实际 {len(ps)}"
        if ps:
            assert g.exit_locked(), f"{rid}: 有未解机关但门没锁"
        for p in ps:
            total += 1
            assert p.solution, f"{rid}/{p.name} 无解法"
            for h in p.data.get("hints") or []:
                assert "{" not in h, f"{rid}/{p.name} 提示占位符未替换"
            p.solved = True
        assert not g.exit_locked(), f"{rid}: 机关全解后门仍锁"
    assert total >= 12, f"机关实例过少: {total}"

    # 压力机关：调到目标区间并 Enter 解开
    g._load_region("abandoned_quarters")
    pz = g.puzzles.puzzles[0]
    assert pz.type == "pressure", pz.type
    st = g.machine.states[GameState.PUZZLE]
    st.open(pz)
    g.machine.change(GameState.PUZZLE)

    def key(k):
        return pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode="", scancode=0)

    target = float(pz.solution["target"])
    for _ in range(40):
        if abs(pz.pressures[0] - target) <= 1:
            break
        st.handle_event(key(pygame.K_RIGHT if pz.pressures[0] < target else pygame.K_LEFT))
    st.handle_event(key(pygame.K_DOWN))
    for _ in range(40):
        if abs(pz.pressures[1] - target) <= 1:
            break
        st.handle_event(key(pygame.K_RIGHT if pz.pressures[1] < target else pygame.K_LEFT))
    assert pz.is_pressure_correct(), pz.pressure_state()
    shot("98_pressure_puzzle")
    st.handle_event(key(pygame.K_RETURN))
    assert pz.solved and g.machine.current_name == GameState.PLAYING
step("机关扩容：11 区 12 个机关 · 压力平衡交互 · 门控", puzzles_m6)


# 8) 反应堆
def reactor():
    g._load_region(g.reactor.cfg.get("region", "reactor_core"))
    g.machine.states[GameState.PUZZLE].open_reactor()
    g.machine.change(GameState.PUZZLE)
    shot("39_reactor")
    g.machine.change(GameState.PLAYING)
step("反应堆序列界面", reactor)


# 9) 存档 / 读档
def saves():
    assert g.save_system.save(g, "0", label="冒烟") is True
    assert g.save_system.info("0") is not None
    assert g.load_game("0") is True
step("存档并读档", saves)


# 10) 商店购买 / 改装安装
def shop_mod():
    g.inventory.add("scrap", 999)
    good = g.shop.available()[0]
    ok, msg = g.shop.buy(g, good)
    assert ok, msg
    mod = next(iter(g.mods.mods.values()))
    ok2, msg2 = g.mods.install(g.weapon.weapon_states[0], mod["id"])
    assert ok2, msg2
step("商店购买 + 改装安装", shop_mod)


# 10b) 改装系统扩充：20 件配件 · 过载核心过热 · 消音器降噪 · 净化速率
def mods_expanded():
    g.start_new_game(tutorial=False)
    r = g.reactor
    r.active = False
    g.player.health = g.player.max_health
    assert len(g.mods.mods) >= 20, f"配件库应至少 20 件: {len(g.mods.mods)}"
    for slot in ("barrel", "core", "sight", "grip", "special"):
        assert any(m["slot"] == slot for m in g.mods.mods.values()), slot
    # 净化速率翻倍
    assert abs(g.contamination.decay - 30.0) < 1e-6, g.contamination.decay

    ws = g.weapon.weapon_states[0]
    base_rate = ws.stat("fire_rate")
    base_noise = ws.stat("noise_radius")
    base_dmg = ws.stat("damage")

    # 过载核心：射速更快 / 过热更快
    ok, _ = g.mods.install(ws, "mod_overload")
    assert ok and ws.stat("fire_rate") < base_rate, ws.stat("fire_rate")
    assert ws.stat("heat_gain") > 1.0, ws.stat("heat_gain")
    ws.ammo = 99
    g.weapon.heat = 0.0
    g.weapon.jam_timer = 0.0
    g.weapon.cooldown = 0.0
    shots, t, jammed = 0, 0.0, False
    while t < 4.0:
        g.weapon.update(1 / 120)
        if g.weapon.try_fire(0.0):
            shots += 1
        if g.weapon.jam_timer > 0:
            jammed = True
            break
        t += 1 / 120
    assert jammed and shots <= 10, f"过载核心未触发过热: {shots} 发 / {t:.2f}s"

    # 消音器：噪音半径大幅下降 + 敌人警觉距离缩短
    g.mods.uninstall(ws, "core")
    ok, _ = g.mods.install(ws, "mod_silencer")
    assert ok and ws.stat("noise_radius") < base_noise - 200, ws.stat("noise_radius")
    assert ws.stat("damage") < base_dmg
    data = g.enemy_defs["mutant_rat"]

    def alerted(radius):
        g.enemies.clear()
        e = Enemy(data, g.player.x + 320, g.player.y, g.assets)
        g.enemies.append(e)
        g.alert_enemies(g.player.x, g.player.y, radius)
        return e.alert_timer > 0

    assert not alerted(ws.stat("noise_radius")), "装了消音器仍惊动 320px 外的敌人"
    assert alerted(base_noise), "未装消音器时 320px 外敌人应被惊动"

    # 工作台：分类标签 + 列表 + 属性预览
    for mid in ("mod_overload", "mod_quick_mag", "mod_thermal", "mod_lifesteal"):
        g.inventory.add(mid, 1)
    g.machine.change(GameState.PDA)
    st = g.machine.states[GameState.PDA]
    st.mode = "mods"
    st.slot_index = 1                    # 能量核心
    st.mod_index = 0
    tick(1)
    assert st._mods_for_slot(), "工作台分类列表为空"
    shot("97_mods_workbench")
step("改装扩充：20 件配件 · 过载核心过热 · 消音器降噪 · 净化 30/s", mods_expanded)


# 11) 死亡 + 复活
def death():
    g.machine.change(GameState.PLAYING)
    g._death_handled = False
    g.player.health = 5.0
    g.damage_player(9999)
    tick(2)
    assert g.machine.current_name == GameState.DEAD, f"未进入死亡态: {g.machine.current_name}"
    shot("40_dead")
step("死亡界面", death)
step("从检查点复活", lambda: (g.respawn_from_checkpoint(), tick(1), shot("41_respawn")))


# 12) 结局
step("结局界面", lambda: (g.trigger_ending("rebirth"), shot("42_ending")))


# 13) 新增回归：出入口 E 切换（门控 + 返回）、涉水增污、弹药补充
from src.world.region_builder import TILE  # noqa: E402


def _run_fade(max_frames=150):
    for _ in range(max_frames):
        g.time += 1 / 60
        g.update_world(1 / 60)
        g.machine.update(1 / 60)
        if not g.fading():
            return
    raise RuntimeError("过渡未结束")


def region_doors(kind):
    return [d for d in g.region_mgr.current["doors"] if d["kind"] == kind]


def _stand_on(door):
    g.player.x = door["cx"] * TILE + TILE // 2
    g.player.y = door["cy"] * TILE + TILE // 2
    g.camera.snap(g.player.x, g.player.y)


def back_door():
    g.start_new_game(tutorial=False)
    g._load_region("coolant_channel")          # prev = pipe_entrance
    d = region_doors("back")[0]
    _stand_on(d)
    g._update_interact_prompt()
    assert g.interact_prompt.startswith("[E] 返回"), g.interact_prompt
    g.interact()
    _run_fade()
    assert g.region_mgr.current_id == "pipe_entrance", g.region_mgr.current_id
step("E 键返回上一区域", back_door)


def forward_gating():
    g._load_region("coolant_channel")          # level 1 → 有未解机关
    assert g.exit_locked(), "存在未解机关却未锁门"
    d = region_doors("exit")[0]
    _stand_on(d)
    g._update_interact_prompt()
    assert "锁闭" in g.interact_prompt, g.interact_prompt
    g.try_use_door(d)
    assert not g.fading(), "门锁闭时不应切区"
    for p in g.puzzles.puzzles:                # 解开机关
        p.solved = True
    assert not g.exit_locked()
    d = region_doors("exit")[0]
    _stand_on(d)
    g.try_use_door(d)
    _run_fade()
    assert g.region_mgr.current_id == "abandoned_quarters", g.region_mgr.current_id
step("机关未解→门锁闭；解开后 E 前进", forward_gating)


def water_contam():
    g._load_region("coolant_channel")
    cell = None
    for y, row in enumerate(g.scene.water_layer):
        for x, v in enumerate(row):
            if v:
                cell = (x, y)
                break
        if cell:
            break
    assert cell, "coolant_channel 未生成核污染水"
    g.player.x = cell[0] * TILE + TILE // 2
    g.player.y = cell[1] * TILE + TILE // 2
    g.camera.snap(g.player.x, g.player.y)
    before = g.player.contamination
    for _ in range(30):
        g.time += 1 / 60
        g.update_world(1 / 60)
    assert g.in_water, "未判定为涉水"
    assert g.player.contamination > before, "涉水未增污"
step("涉水持续增污", water_contam)


def ammo_refill():
    g.start_new_game(tutorial=False)
    w = g.weapon.current_weapon()
    w.reserve = 0
    w.ammo = 0
    g.inventory.add("ammo", 2)
    n0 = g.inventory.count("ammo")
    g.reload_weapon()                          # 备弹为 0 → 自动装填一个弹匣
    assert g.inventory.count("ammo") == n0 - 1, "未消耗能量弹匣"
    assert w.reserve > 0, "备弹未补充"
    assert g.weapon.is_reloading, "未进入换弹"
step("备弹耗尽→R 自动装填弹匣", ammo_refill)


def puzzle_alarm():
    g.start_new_game(tutorial=False)
    g._load_region("coolant_channel")            # level 1 → 阀门
    assert g.puzzles.puzzles, "冷却水渠无机关"
    p = g.puzzles.puzzles[0]
    n0 = len(g.enemies)
    g.alarm_timer = 0.0
    g.puzzles.solve_failure(p, g)
    assert g.alarm_timer > 0, "机关错误未触发警报"
    assert len(g.enemies) > n0, "警报未刷新增援"
step("机关错误→警报+增援", puzzle_alarm)


def save_roundtrip():
    g.start_new_game(tutorial=False)
    g._load_region("reactor_core")
    r = g.reactor
    r.phase = "blast"
    r.emergency_timer = 213.5
    r.shield_broken = True
    r.pl_destroyed = True
    r.sls = [0.75, 0.5]
    r.pumps[0]["on"] = True
    g.npc_talked = {"ella", "victor"}
    assert g.save_system.save(g, "2", label="回归") is True
    # 打乱运行时状态后读档
    r.phase = "normal"
    r.emergency_timer = 0.0
    r.shield_broken = False
    r.pl_destroyed = False
    r.sls = [0.0, 0.0]
    r.pumps[0]["on"] = False
    g.npc_talked = set()
    assert g.load_game("2") is True
    assert r.phase == "blast", f"危机链阶段未恢复: {r.phase}"
    assert abs(r.emergency_timer - 213.5) < 1.0, f"降温窗口未恢复: {r.emergency_timer}"
    assert r.shield_broken and r.pl_destroyed, "引爆状态未恢复"
    assert abs(r.sls[0] - 0.75) < 1e-6, r.sls
    assert r.pumps[0]["on"], "泵状态未恢复"
    assert g.npc_talked == {"ella", "victor"}, f"NPC 状态未恢复: {g.npc_talked}"
    assert len(g.enemies) == 1, f"敌人快照未恢复: {len(g.enemies)}"
step("存档恢复倒计时 + NPC 状态 + 敌人快照", save_roundtrip)


def enemy_persistence():
    g.start_new_game(tutorial=False)
    g._load_region("coolant_channel")
    normal0 = [e for e in g.enemies if e.type != "boss"]
    assert normal0, "冷却水渠无普通敌人"
    # 击杀其中一只
    g.enemies[0].take_damage(999999)
    g.enemies = [e for e in g.enemies if not e.dead]
    n_after = len([e for e in g.enemies if e.type != "boss"])
    # 前进到下一区域，再按 E 返回
    for p in g.puzzles.puzzles:
        p.solved = True
    d = region_doors("exit")[0]
    _stand_on(d)
    g.try_use_door(d)
    _run_fade()
    assert g.region_mgr.current_id == "abandoned_quarters", g.region_mgr.current_id
    bd = region_doors("back")[0]
    _stand_on(bd)
    g.try_use_door(bd)
    _run_fade()
    assert g.region_mgr.current_id == "coolant_channel", g.region_mgr.current_id
    n_back = len([e for e in g.enemies if e.type != "boss"])
    assert n_back == n_after, f"返回后被刷新: {n_after} → {n_back}"
step("区域往返不重新刷新敌人", enemy_persistence)


def boss_after_death():
    g.start_new_game(tutorial=False)
    g._load_region("turbine_hall")            # 有 Boss：turbine_vine
    assert any(e.type == "boss" for e in g.enemies), "涡轮机房无 Boss"
    b = next(e for e in g.enemies if e.type == "boss")
    b.take_damage(b.max_health * 0.6)         # 打到二阶段
    g.player.health = 0
    g._death_handled = False
    g.on_player_death()
    g.respawn_from_checkpoint()
    b2 = next((e for e in g.enemies if e.type == "boss"), None)
    assert b2 is not None, "死亡后 Boss 消失"
    assert b2.health == b2.max_health, f"Boss 未回满血: {b2.health}"
    assert b2.boss_phase == 1, f"Boss 未回一阶段: {b2.boss_phase}"
step("死亡后 Boss 不消失并重置", boss_after_death)


def keycard_from_dialog():
    g.start_new_game(tutorial=False)
    g._load_region("substation")                        # Echo-7 所在区域
    assert not g.inventory.has("keycard_a"), "开局不应持有 A 级权限卡"
    npc = next((n for n in g.npcs if n.id == "echo7"), None)
    assert npc is not None, "变电站未生成 Echo-7"
    g.start_dialog(npc)
    g.dialogs.choose(1)                                 # 「帮我开门」
    g.dialogs.choose(0)                                 # 「谢谢」→ 授予权限卡
    assert g.inventory.has("keycard_a"), "对话未授予 A 级权限卡"
    g.end_dialog()
step("Echo-7 对话授予 A 级权限卡（修复死锁）", keycard_from_dialog)


def keypad_solvable():
    g.start_new_game(tutorial=False)
    g._load_region("maintenance_tunnels")               # 密码盘所在区域（level 8）
    pz = next((p for p in g.puzzles.puzzles if p.type == "keypad"), None)
    assert pz is not None, "维修隧道网未生成密码盘"
    assert g.exit_locked(), "机关未解时前进门未锁闭"
    ok, msg = g.puzzles.check_requirements(pz, g)
    assert not ok, "无 A 级卡却通过了条件检查"
    g.inventory.add("keycard_a", 1)
    ok, msg = g.puzzles.check_requirements(pz, g)
    assert ok, f"持卡仍不满足条件: {msg}"
    pz.input_code = [4, 1, 4, 7, 0, 9]
    assert pz.is_keypad_correct(), "密码盘密码判定异常"
    g.puzzles.solve_success(pz, g)
    assert pz.solved and not g.exit_locked(), "解开密码盘后前进门仍锁闭"
step("持 A 级卡可解密码盘（无卡则门锁闭）", keypad_solvable)


def stuck_hint():
    g.start_new_game(tutorial=False)
    g._load_region("maintenance_tunnels")
    assert g.current_hint() == "", "初始不应有提示"
    for _ in range(181):                                # 卡关 181 秒（> 阈值 180s）
        g._update_stuck_hint(1.0)
    assert g.hint_level >= 1, f"卡关 181s 未给提示: {g.hint_level}"
    assert "权限卡" in g.current_hint() or "Echo-7" in g.current_hint(), \
        f"提示内容未指向 A 级卡来源: {g.current_hint()}"
    for _ in range(91):                                 # 再卡 91 秒 → 升级
        g._update_stuck_hint(1.0)
    assert g.hint_level >= 2, "未升级到第 2 条提示"
    for _ in range(91):                                 # 再卡 91 秒 → 第 3 条（全解）
        g._update_stuck_hint(1.0)
    assert g.hint_level == 3, f"未升到最终提示: {g.hint_level}"
    g.on_puzzle_solved(g.puzzles.puzzles[0])            # 解开机关 → 提示清零
    assert g.current_hint() == "" and g.hint_level == 0, "解谜后提示未重置"
step("卡关 180s 触发提示并逐级升级", stuck_hint)


def reactor_thermal():
    g.start_new_game(tutorial=False)
    r = g.reactor
    assert r.active, "开局反应堆危机未启动"
    assert abs(r.temperature - 300.0) < 1e-6, f"初始温度错误: {r.temperature}"
    assert abs(r.shield - 100.0) < 1e-6, f"初始护盾错误: {r.shield}"
    # PL：每局随机 1~3 台可控制，其余锁死在 65%；开局全部为 65%
    n_ctrl = r.pl_controllable_count()
    assert 1 <= n_ctrl <= 3, f"可控制 PL 台数应在 1~3，实际 {n_ctrl}"
    assert n_ctrl + r.pl_locked_count() == r.pl_count, "可控 + 锁死应等于总数"
    assert all(abs(p - 0.65) < 1e-6 for p in r.pls), "PL 开局应全部 65%"
    assert all(s == 0 for s in r.sls) and all(f == 0 for f in r.fans), "SL/风扇应初始关闭"
    assert not r.coolant_available and all(not l["on"] for l in r.coolant_loops), "冷却液应未解锁"
    assert all(not p["on"] for p in r.pumps), "冷却液室泵应初始全关"
    assert abs(r.net_rate() - 40.0) < 2.0, f"开局净率应约 +40: {r.net_rate():+.2f}"
    t0 = r.temperature
    for _ in range(60):                       # 默认 1 秒 → 温度应上升
        r.update(1 / 60, g)
    assert r.temperature > t0, f"开局温度未上升: {r.temperature}"
    # 锁死台不可调；可控台可调且下限为 pl_min
    locked_idx = [i for i, c in enumerate(r.pl_controllable) if not c]
    if locked_idx:
        i = locked_idx[0]
        before = r.pls[i]
        assert not r.adjust_pl(i, -0.3), "锁死 PL 不应可调"
        assert abs(r.pls[i] - before) < 1e-9, "锁死 PL 功率不应改变"
        assert not r.adjust_pl(i, +0.3), "锁死 PL 上调也应无效"
    ctrl_idx = [i for i, c in enumerate(r.pl_controllable) if c]
    i = ctrl_idx[0]
    for _ in range(40):
        r.adjust_pl(i, -0.1)
    assert abs(r.pls[i] - r.pl_min) < 1e-9, f"可控 PL 下限应为 {r.pl_min}: {r.pls[i]}"
    assert r.adjust_pl(i, +5.0) and abs(r.pls[i] - 1.0) < 1e-9, "可控 PL 上限应为 100%"
    # 冷却通道未修复：冷却液开关不可用
    assert not r.toggle_coolant(0), "未修复时不应能切换冷却液"
    # 解谜恢复冷却通道 → 两路自动开启 50%
    assert r.restore_coolant(), "冷却通道恢复失败"
    assert all(l["on"] and abs(l["level"] - 0.5) < 1e-6 for l in r.coolant_loops), "恢复后应两路 50%"
    # 冷却液室泵：开关 + 流量（独立于控制室冷却液）
    assert r.toggle_pump(0), "冷却液泵应可开启"
    assert abs(r.pump_output() - 50.0) < 1e-6, f"单泵满流量应为 50%: {r.pump_output()}"
    cool_with_pump = r.cooling_rate()
    r.adjust_pump(0, -0.5)
    assert r.cooling_rate() < cool_with_pump, "泵流量下降应降低散热"
    r.pumps[0].update(on=False, level=1.0)
    # 契约：至少 1 台可控 PL 压到最低 + 冷却液室开泵 → 净率转负（可真正救堆）
    for i2, c in enumerate(r.pl_controllable):
        if c:
            r.pls[i2] = r.pl_min
    r.sls = [1.0] * r.sl_count
    r.fans = [1.0] * r.fan_count
    for l in r.coolant_loops:
        l["on"] = True
        l["level"] = 1.0
    for p in r.pumps:
        p.update(on=True, level=1.0)
    net_rescue = r.net_rate()
    assert net_rescue > 0, f"温度必须永远上涨（净率不能转负）: {net_rescue:+.2f}"
    assert abs(net_rescue - r.rise_floor) < 0.05, \
        f"拉满冷却后应压到 rise_floor={r.rise_floor}: {net_rescue:+.2f}"
    # 4 台全锁死 → 净率恒为正（熔毁不可避免，保留原设计）
    r.pl_controllable = [False] * r.pl_count
    r.pls = [r.pl_failure_level] * r.pl_count
    net_doomed = r.net_rate()
    assert net_doomed > 0, f"全锁死应仍升温（熔毁不可避免）: {net_doomed:+.2f}"
    # 护盾归零 → 紧急关机窗口（不自动引爆）→ 手动引爆 → 热源清零 → 净降温
    r.shield = 0.0
    r.update(1 / 60, g)
    assert r.phase == "emergency" and not r.pl_destroyed, "护盾归零应先进紧急窗口"
    r.em_base_chance = 1.0
    ok, msg = r.try_emergency_shutdown()
    assert ok, msg
    assert r.pl_destroyed and all(p == 0 for p in r.pls), "手动引爆应清零 PL"
    assert r.net_rate() < 0, f"PL 引爆后应净降温: {r.net_rate():+.2f}"
    # 温度没有上限：给一个远高于旧 12000 的值，update 之后也不能被夹住
    r2 = g.reactor
    r2.blast_active = False               # 上一段引爆瞬态还挂着，先收掉
    r2.blast_time = r2.blast_fx_total
    r2.pl_destroyed = False
    r2.temperature = 50000.0
    r2.pls = [1.0] * r2.pl_count
    r2.update(1 / 60, g)
    assert r2.temperature > 50000.0, f"温度被上限夹住了: {r2.temperature}"
step("反应堆热工：300℃开局 · 温度无上限且净率恒正 · PL随机可控+锁死", reactor_thermal)


def reactor_overheat_shield():
    g.start_new_game(tutorial=False)
    r = g.reactor
    r.temperature = 7400.0                # PL 65% 持续发热，温度只会更高
    for _ in range(300):                  # 5 秒
        r.update(1 / 60, g)
    assert r.temperature > 7000.0, f"未维持超温: {r.temperature}"
    s0 = r.shield
    for _ in range(300):                  # 再 5 秒 → 护盾应掉落约 0.5/s × 5
        r.update(1 / 60, g)
    assert r.shield < s0, "堆芯超温后护盾未掉落"
    assert abs((s0 - r.shield) - 2.5) < 1.2, f"护盾掉落速率异常: {s0 - r.shield}"
step("反应堆：>7000℃ 护盾耐久掉落（约 0.5/s）", reactor_overheat_shield)


def reactor_shield_break():
    """护盾归零 → 紧急关机窗口（**不**自动引爆）→ 手动引爆手续 → 热源清零降温。"""
    g.start_new_game(tutorial=False)
    r = g.reactor
    r.temperature = 7800.0
    r.shield = 0.4
    for _ in range(120):
        r.update(1 / 60, g)
        if r.phase != "normal":
            break
    assert r.phase == "emergency", f"护盾归零后应进入紧急关机窗口: {r.phase}"
    assert not r.pl_destroyed, "护盾破裂不应自动引爆 PL（引爆必须手动）"
    assert r.net_rate() > 0, "未引爆时堆芯应继续升温"
    assert abs(r.emergency_timer - 320.0) < 8.0, f"紧急窗口异常: {r.emergency_timer}"
    assert g.shaker.amp > 0, "护盾破裂应触发屏幕震动"
    assert not hasattr(r, "STAGES"), "6 阶段关机序列的代码应已删除"
    assert not hasattr(r, "shutdown_armed"), "shutdown_armed 应已删除"
    # 手动引爆手续（成功率打满保证确定性；95% 起步随窗口耗时递减）
    # 注：冒烟测试共享 GameManager，前序步骤可能改过成功率，先恢复配置值
    em_cfg = r.cfg["emergency_shutdown"]
    r.em_base_chance = float(em_cfg["base_chance"])
    r.em_decay = float(em_cfg["decay_per_second"])
    ch0 = r.emergency_chance()
    assert 0.9 <= ch0 <= 0.95, f"初始成功率异常: {ch0}"
    r.em_base_chance = 1.0
    ok, msg = r.try_emergency_shutdown()
    assert ok, msg
    assert r.phase == "blast" and r.pl_destroyed and all(p == 0 for p in r.pls), "引爆后应切断热源"
    assert r.blast_active and r.blast_seq >= 1, "引爆瞬态未启动"
    assert r.emergency_used, "应记录引爆已完成"
    # 再次引爆应被拒绝
    ok2, msg2 = r.try_emergency_shutdown()
    assert not ok2 and "已经引爆" in msg2, msg2
    assert r.net_rate() < 0, f"PL 引爆后应净降温: {r.net_rate():+.2f}"
    # 起爆冲击是瞬态：瞬态结束那一刻回到引爆瞬间温度，之后靠散热继续降
    # （PL 引爆后 SL 自动过载，散热更强，不能在瞬态后还按「原温」判定）
    t_break = r.blast_from
    for _ in range(int(20.0 * 60)):
        r.update(1 / 60, g)
        if not r.blast_active:
            break
    assert not r.blast_active, "引爆瞬态未结束"
    assert abs(r.temperature - t_break) < 5.0, f"引爆瞬态结束时温度偏离起点: {r.temperature}"
    t1 = r.temperature
    for _ in range(int(3.0 * 60)):
        r.update(1 / 60, g)
    assert r.temperature < t1, "失去热源后温度应在下降"
step("反应堆：护盾归零→紧急窗口（不自动引爆）→手动引爆→散热回落", reactor_shield_break)



def reactor_blast_visuals():
    """引爆演出：多台 PL 接力爆炸 + 全屏闪白 + 观察窗抖动（紧急窗口内手动触发）。"""
    g.start_new_game(tutorial=False)
    r = g.reactor
    r.temperature = 8600.0
    r.shield = 0.0
    r.start()
    g.open_reactor_console()
    tick(2)
    st = g.machine.states[GameState.PUZZLE]
    r.update(1 / 60, g)                 # 护盾 0 → 紧急关机窗口（不自动引爆）
    assert r.phase == "emergency", f"应先进入紧急窗口: {r.phase}"
    r.em_base_chance = 1.0
    ok, msg = r.try_emergency_shutdown()
    assert ok, msg
    assert r.blast_active and r.blast_seq >= 1, "引爆瞬态未启动"
    assert r.pl_destroyed, "引爆后 PL 应清零"

    t = 0.0
    marks = [(0.30, "90_blast_fire"), (1.10, "91_blast_settle")]
    while t < 3.0:
        g.machine.update(1 / 60)
        t += 1 / 60
        if marks and t >= marks[0][0]:
            shot(marks[0][1])
            marks.pop(0)
    # 引爆不强行降温：3 秒后仍在原位附近（只叠加了瞬态冲击）
    assert abs(r.temperature - 8600.0) < 420, f"温度异常: {r.temperature}"
    for _ in range(int(4.0 * 60)):
        g.machine.update(1 / 60)
    assert not r.blast_active, "引爆瞬态未结束"
    assert r.pl_destroyed
step("反应堆：引爆演出（连爆特效/闪白/抖动，紧急窗口内手动触发）", reactor_blast_visuals)


def reactor_shutdown_flow():
    """手动引爆 → 降到额定值 → 自动关机演出（两侧绿激光）→ 关机成功 → 结局。"""
    g.start_new_game(tutorial=False)
    r = g.reactor
    r.temperature = 7200.0
    r.shield = 0.05
    for _ in range(240):
        g.update_world(1 / 60)
        if r.phase == "emergency":
            break
    assert r.phase == "emergency" and not r.pl_destroyed, "护盾破裂应先进紧急窗口"
    r.em_base_chance = 1.0
    ok, msg = r.try_emergency_shutdown()
    assert ok, msg
    assert r.phase == "blast" and r.pl_destroyed, "手动引爆未生效"
    # 跳过引爆瞬态，直接把温度压到额定值以下
    r.blast_active = False
    r.blast_time = r.blast_fx_total
    r.temperature = r.shutdown_temp - 1.0
    g.update_world(1 / 60)
    assert r.phase == "shutdown", f"温度达标后应进入关机阶段: {r.phase}"
    assert g.machine.current_name == GameState.SHUTDOWN_CINEMATIC, \
        f"未进入关机演出: {g.machine.current_name}"
    shot("78_shutdown_cinematic")
    # 演出演完 → 关机成功 + 结局
    for _ in range(int(22 * 60)):
        g.machine.update(1 / 60)
        if g.machine.current_name != GameState.SHUTDOWN_CINEMATIC:
            break
    assert r.phase == "resolved", f"演出结束应解除危机: {r.phase}"
    assert r.shutdown_done, "未记录关机完成"
    assert g.machine.current_name == GameState.ENDING, \
        f"关机成功应进入结局: {g.machine.current_name}"

    # 另一条路：紧急窗口耗尽且没引爆 → 临界（熔毁链仍然可达）
    g.start_new_game(tutorial=False)
    r = g.reactor
    r.temperature = 7200.0
    r.shield = 0.0
    g.update_world(1 / 60)
    assert r.phase == "emergency"
    r.emergency_timer = 0.5
    r.temperature = 6000.0
    for _ in range(int(3 * 60)):
        g.update_world(1 / 60)
        if r.phase != "emergency":
            break
    assert r.phase == "critical", f"窗口耗尽应进入临界: {r.phase}"
    assert g.machine.current_name == GameState.CRITICAL_CINEMATIC
step("反应堆：手动引爆→降到额定值→关机演出→结局；窗口耗尽未引爆→临界", reactor_shutdown_flow)


def reactor_panel_modes():
    g.start_new_game(tutorial=False)
    g._load_region("reactor_core")
    # K / 观察窗：只读视图
    g.open_reactor_panel()
    st = g.machine.states[GameState.PUZZLE]
    assert g.machine.current_name == GameState.PUZZLE, "K 键未打开反应堆界面"
    assert st.reactor_readonly and not st.reactor_console, "K 键应为只读查看模式"
    shot("75_reactor_view")
    g.machine.change(GameState.PLAYING)
    # 控制面板：四段式可操作
    g.open_reactor_console()
    st = g.machine.states[GameState.PUZZLE]
    assert not st.reactor_readonly and st.reactor_console, "控制面板应为可操作模式"
    # ① 关机状态（纯展示，不占行）② SL×2 + PL×4 ③ 冷却液×2 ④ 风扇×3
    expect_rows = (g.reactor.sl_count + g.reactor.pl_count
                   + len(g.reactor.coolant_loops) + g.reactor.fan_count)
    assert len(st._console_rows()) == expect_rows, f"面板行数应 {expect_rows}"
    rows = st._console_rows()
    pl_rows = [r for r in rows if r[0] == "pl"]
    assert len(pl_rows) == g.reactor.pl_count, f"② 段应含 {g.reactor.pl_count} 个 PL 行: {pl_rows}"
    shot("76_reactor_console")
    g.machine.change(GameState.PLAYING)
    # 交互范围：观察窗（贴玻璃小条）与控制面板（面板排）
    win = g.region_mgr.current["observation_window"]
    g.player.x, g.player.y = win["cx"] + 30, win["cy"] + 20
    assert g._window_in_range(), "观察窗交互范围异常"
    panel = g.region_mgr.current["control_panel"]
    g.player.x, g.player.y = (panel["x1"] + panel["x2"]) / 2, panel["y1"] + 40
    assert g._panel_in_range(), "面板交互范围异常"
    assert not g._window_in_range(), "面板处不应触发观察窗交互"
step("反应堆界面：K/观察窗只读 · 控制面板四段式可操作 · 交互范围", reactor_panel_modes)


def console_mouse_drag():
    """控制台鼠标交互：水平/竖直拉杆拖拽设值 · 点击开关翻转 · 锁死台不可拖。"""
    def mouse(etype, pos, btn=1):
        ev = pygame.event.Event(etype, {"pos": pos, "button": btn,
                                        "rel": (0, 0), "buttons": (1, 0, 0)})
        g.machine.handle_event(ev)

    g.start_new_game(tutorial=False)
    g._load_region("reactor_core")
    g.open_reactor_console()
    tick(4)
    st = g.machine.states[GameState.PUZZLE]
    r = g.reactor
    assert st._widgets, "控制台未生成任何鼠标控件"
    keys = {w["key"] for w in st._widgets}
    for need in ("sl:0", "pl:0", "cool:0", "fan:0"):
        assert need in keys, f"缺少控件 {need}"

    # 水平拖拽：SL-1 拖到 30%
    r.adjust_sl(0, 1.0 - r.sls[0])
    tr = st._w("sl:0")["track"]
    mouse(pygame.MOUSEBUTTONDOWN, (tr.centerx, tr.centery))
    mouse(pygame.MOUSEMOTION, (tr.x + int(tr.width * 0.3), tr.centery))
    assert abs(r.sls[0] - 0.30) < 0.06, f"水平拖拽异常: {r.sls[0]:.2f}"
    mouse(pygame.MOUSEBUTTONUP, (tr.x + int(tr.width * 0.3), tr.centery))

    # ② 锁死 PL 不可被拖动
    locked = [w for w in st._widgets if w["key"].startswith("pl:") and not w["enabled"]]
    if locked:
        lw = locked[0]
        idx = lw["action"][1]
        before = r.pls[idx]
        mouse(pygame.MOUSEBUTTONDOWN, lw["track"].center)
        mouse(pygame.MOUSEMOTION, (lw["track"].x + 2, lw["track"].centery))
        assert abs(r.pls[idx] - before) < 1e-6, "锁死 PL 不应被拖动"
        mouse(pygame.MOUSEBUTTONUP, lw["track"].center)

    # ③ 点击冷却回路开关
    r.restore_coolant()
    tick(3)
    st = g.machine.states[GameState.PUZZLE]
    wsw = st._w("cool_on:0")
    before = r.coolant_loops[0]["on"]
    mouse(pygame.MOUSEBUTTONDOWN, wsw["rect"].center)
    mouse(pygame.MOUSEBUTTONUP, wsw["rect"].center)
    assert r.coolant_loops[0]["on"] != before, "点击冷却开关未生效"

    # ④ 冷却液室：竖直拉杆拖拽 + 泵开关点击
    g.machine.change(GameState.PLAYING)
    g.open_coolant_console()
    tick(4)
    st = g.machine.states[GameState.PUZZLE]
    assert {w["key"] for w in st._widgets} == {"pump:0", "pump_on:0", "pump:1", "pump_on:1"}, \
        "冷却液室控件集合异常"
    tr = st._w("pump:1")["track"]
    mouse(pygame.MOUSEBUTTONDOWN, (tr.centerx, tr.centery))
    mouse(pygame.MOUSEMOTION, (tr.centerx, tr.y + int(tr.height * 0.2)))
    assert abs(r.pumps[1]["level"] - 0.80) < 0.07, f"竖直拖拽异常: {r.pumps[1]['level']:.2f}"
    mouse(pygame.MOUSEBUTTONUP, (tr.centerx, tr.y + int(tr.height * 0.2)))
    on_before = r.pumps[0]["on"]
    mouse(pygame.MOUSEBUTTONDOWN, st._w("pump_on:0")["rect"].center)
    mouse(pygame.MOUSEBUTTONUP, st._w("pump_on:0")["rect"].center)
    assert r.pumps[0]["on"] != on_before, "点击泵开关未生效"
    tick(3)
    shot("85_console_mouse")
    g.machine.change(GameState.PLAYING)


step("控制台鼠标：拖拽拉杆设值 · 点击开关 · 锁死台不可拖 · 冷却液室竖直拉杆", console_mouse_drag)


def reactor_control_room():
    """回归：从主控室前厅进入核心控制室后，落点必须在控制室（而非核心室），
    且观察窗/长控制面板均可交互；控制室内没有怪物（Boss 只待在核心室）。"""
    g.start_new_game(tutorial=False)
    g._load_region("control_lobby")
    g._place_player_at_spawn()
    g.start_region_transition("reactor_core", via="forward")
    for _ in range(300):
        g.update_world(1 / 60)
        g.machine.update(1 / 60)
        if not g.fading():
            break
    cur = g.region_mgr.current
    assert cur["id"] == "reactor_core", "未进入核心控制室"
    win, panel = cur["observation_window"], cur["control_panel"]
    assert g.player.y > win["cy"], \
        f"进入核心区应落在控制室（当前 y={g.player.y:.0f}，窗 y={win['cy']:.0f}）"
    # 控制室内无怪物：非 Boss 敌人不得存在；Boss 只能在核心室（窗线以北）
    for e in g.enemies:
        if e.type == "boss":
            assert e.y < win["cy"], f"Boss 不应出现在控制室: y={e.y:.0f}"
        else:
            raise AssertionError(f"控制室内出现了怪物: {e.type}")
    # 长控制面板沿排可达（扫描面板带内每一行至少有一个可触发点）
    hit = False
    for ty in range(int(panel["y1"] // 32), int(panel["y2"] // 32) + 2):
        g.player.x = (panel["x1"] + panel["x2"]) / 2
        g.player.y = ty * 32 + 16
        if g._panel_in_range():
            hit = True
            break
    assert hit, "控制室内无法触发长控制面板"
    # 观察窗（控制室侧贴墙）可查看
    g.player.x, g.player.y = win["cx"], win["cy"] + 30
    assert g._window_in_range(), "控制室侧无法触发观察窗"
step("控制室：进入落点正确 · 无怪物 · 观察窗/长面板可交互", reactor_control_room)


def coolant_room_region():
    """冷却液室：独立区域（核心控制室之后）· 无怪物无辐射 · 泵控制面板可操作。"""
    g.start_new_game(tutorial=False)
    # 区域存在且在 reactor_core 之后
    ids = [rd["id"] for rd in g.region_mgr.region_defs]
    assert "cooling_room" in ids, "缺少冷却液室区域"
    assert ids.index("cooling_room") == ids.index("reactor_core") + 1, "冷却液室应紧跟核心控制室"
    # reactor_core 的出口门通往冷却液室
    g._load_region("reactor_core")
    exit_door = next((d for d in g.region_mgr.current["doors"] if d["kind"] == "exit"), None)
    assert exit_door is not None and exit_door["target"] == "cooling_room", exit_door
    # 进入冷却液室：无怪物、无辐射、有返回门
    g._load_region("cooling_room")
    cur = g.region_mgr.current
    assert len(g.enemies) == 0, f"冷却液室不应有怪物: {len(g.enemies)}"
    assert len(cur["radiation_zones"]) == 0, "冷却液室不应有辐射源"
    assert any(d["kind"] == "back" and d["target"] == "reactor_core" for d in cur["doors"]), \
        "冷却液室应有返回核心控制室的门"
    # 站在面板前 → 识别出冷却液泵控制面板（而非反应堆控制面板）
    panel = cur["coolant_panel"]
    assert panel, "缺少冷却液室控制面板"
    g.player.x = (panel["x1"] + panel["x2"]) / 2
    g.player.y = (panel["y1"] + panel["y2"]) / 2
    g._update_interact_prompt()
    kinds = [t["kind"] for t in g._interact_targets()]
    assert "coolant_panel" in kinds, f"面板前应识别冷却液泵面板: {kinds}"
    # E 打开 → 冷却液室面板模式
    g.interact()
    assert g.machine.current_name == GameState.PUZZLE, "E 未进入面板界面"
    st = g.machine.states[GameState.PUZZLE]
    assert st.reactor_mode and st.coolant_room, "应进入冷却液室面板模式"
    # 面板行 = 泵1拉杆 / 泵1开关 / 泵2拉杆 / 泵2开关
    assert st._console_rows() == [("pump", 0), ("pump_on", 0), ("pump", 1), ("pump_on", 1)], \
        st._console_rows()
    # 泵默认全关；开启后散热上升（对核心降温）
    r = g.reactor
    assert all(not p["on"] for p in r.pumps), "泵应默认全关"
    base = r.cooling_rate()
    r.sel_row = 1                                  # 泵 1 开关
    st.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN))
    assert r.pumps[0]["on"], "Enter 未开启泵 1"
    assert abs((r.cooling_rate() - base) - r.pump_full_cool) < 1e-6, "泵 1 应贡献满额散热"
    # 流量拉杆
    r.sel_row = 0
    st.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_LEFT))
    assert r.pumps[0]["level"] < 1.0, "拉杆未降低泵流量"
    # Esc 返回
    st.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
    assert g.machine.current_name == GameState.PLAYING, "Esc 未返回游戏"
    # 存档往返：泵状态 + PL 可控制掩码
    ctrl_before = list(g.reactor.pl_controllable)
    assert g.save_system.save(g, "0", label="冷却液室") is True
    g.start_new_game(tutorial=False)
    assert g.load_game("0") is True
    r2 = g.reactor
    assert r2.pumps[0]["on"] and not r2.pumps[1]["on"], f"泵状态未恢复: {r2.pumps}"
    assert list(r2.pl_controllable) == ctrl_before, "PL 可控制掩码未随存档恢复"
step("冷却液室：独立区域 · 无怪物无辐射 · 泵面板默认全关/手动开启降温 · 存档往返",
     coolant_room_region)


def reactor_meltdown_death():
    g.start_new_game(tutorial=False)
    r = g.reactor
    # 熔毁判定要求温度仍在安全线以上（<6000 会先被「解除」规则接管）
    r.temperature = 9000.0
    r.phase = "critical"
    r.meltdown = True
    r.critical_total = r.meltdown_duration
    r.critical_timer = 0.2
    r.meltdown_timer = 0.2
    r.update(0.3, g)                       # 倒计时归零
    assert g.machine.current_name == GameState.MELTDOWN_CINEMATIC, \
        f"熔毁倒计时归零未进入演出: {g.machine.current_name}"
    # 演出不可跳过，跑完 14 秒才进结算
    st = g.machine.states[GameState.MELTDOWN_CINEMATIC]
    guard = 0
    while g.machine.current_name == GameState.MELTDOWN_CINEMATIC and guard < 3000:
        st.update(1 / 30.0)
        guard += 1
    assert g.machine.current_name == GameState.ENDING, "熔毁演出结束未进结局"
    g.machine.change(GameState.PLAYING)
step("反应堆：临界倒计时归零 → 熔毁演出 → 熔毁结局", reactor_meltdown_death)


def escape_door():
    g.start_new_game(tutorial=False)
    g._load_region("pipe_entrance")
    door = next((d for d in g.region_mgr.current["doors"] if d["kind"] == "escape"), None)
    assert door is not None, "管道入口未生成撤离门"
    g.try_use_door(door)
    assert g.fled and g.machine.current_name == GameState.ENDING, "撤离未触发逃离结局"
    g.machine.change(GameState.PLAYING)
step("管道入口可撤离设施（逃离结局）", escape_door)


def multi_interact_switch():
    """机关与 NPC 重合时：滚轮切换交互目标，E 执行被选中目标；单目标时滚轮留给切枪。"""
    g.start_new_game(tutorial=False)
    found = None
    for rid in ("pipe_entrance", "coolant_channel", "abandoned_quarters", "turbine_hall",
                "substation", "greenhouse", "waste_storage", "underground_lab",
                "maintenance_tunnels", "outer_ring", "control_rod_loop", "control_lobby",
                "reactor_core"):
        g._load_region(rid)
        ap = [x for x in g.puzzles.puzzles if not x.solved]
        if g.npcs and ap:
            found = (g.npcs[0], ap[0])
            break
    assert found, "未找到同时含 NPC 与未解机关的区域，无法验证多目标交互"
    npc, pz = found
    pz.x, pz.y = float(npc.x), float(npc.y)          # 制造重合
    g.player.x, g.player.y = npc.x + 2, npc.y + 2

    g._update_interact_prompt()
    tg = g._interact_targets()
    assert len(tg) >= 2, f"重合点应识别多个交互目标，实际 {len(tg)}"
    assert "[滚轮" in g.interact_prompt, f"多目标应显示滚轮计数：{g.interact_prompt!r}"

    i0 = g._select_interact_index(tg)
    assert g.cycle_interact(1) is True, "多目标时滚轮应被消费用于切换"
    i1 = g._select_interact_index()
    assert i1 != i0, "滚轮未切换交互目标"
    g.cycle_interact(1)
    assert g._select_interact_index() == i0, "滚轮转一圈应回到原目标"

    # E 执行被选中目标
    g.cycle_interact(1)
    kind = g._interact_targets()[g._select_interact_index()]["kind"]
    g.interact()
    if kind == "npc":
        assert g.machine.current_name == GameState.DIALOG, "选中 NPC 应进入对话"
    elif kind == "puzzle":
        assert g.machine.current_name == GameState.PUZZLE, "选中机关应进入机关界面"
    g.machine.change(GameState.PLAYING)

    # 单目标时滚轮不被消费（应留给切枪）
    pz.x = float(npc.x) + 5000
    g.player.x, g.player.y = npc.x + 2, npc.y + 2
    g._update_interact_prompt()
    assert len(g._interact_targets()) == 1, "移远机关后应只剩 NPC 一个目标"
    assert g.cycle_interact(1) is False, "单目标时滚轮不应被消费"
    before = g.weapon.current
    g.weapon.next_weapon()
    assert g.weapon.current != before, "滚轮未切枪"
step("交互：机关与 NPC 重合时可滚轮切换目标", multi_interact_switch)


def reactor_save_roundtrip():
    g.start_new_game(tutorial=False)
    r = g.reactor
    r.temperature = 6666.0
    r.shield = 42.0
    r.meltdown = True
    r.meltdown_timer = 111.0
    r.meltdown_elapsed = 9.0
    r.sls = [0.8, 0.3]
    r.fans = [0.9, 0.1, 0.5]
    r.pl_controllable = [False, True, False, True]
    r.pls = [0.65, 0.40, 0.65, 0.55]
    r.restore_coolant()
    r.coolant_loops[1]["on"] = False
    r.pumps[0].update(on=True, level=0.7)
    r.pl_destroyed = False
    assert g.save_system.save(g, "0", label="反应堆") is True
    g.start_new_game(tutorial=False)                     # 清空
    assert g.load_game("0") is True
    r2 = g.reactor
    assert abs(r2.temperature - 6666.0) < 1e-6, r2.temperature
    assert abs(r2.shield - 42.0) < 1e-6, r2.shield
    assert r2.meltdown and abs(r2.meltdown_timer - 111.0) < 1e-6, r2.meltdown_timer
    assert [round(x, 2) for x in r2.sls] == [0.8, 0.3], r2.sls
    assert [round(x, 2) for x in r2.fans] == [0.9, 0.1, 0.5], r2.fans
    assert r2.coolant_available, "冷却通道解锁状态未恢复"
    assert r2.coolant_loops[0]["on"] and not r2.coolant_loops[1]["on"], r2.coolant_loops
    # PL 可控制掩码 + 功率（锁死台应强制回归 failure_level）
    assert list(r2.pl_controllable) == [False, True, False, True], r2.pl_controllable
    assert abs(r2.pls[1] - 0.40) < 1e-6, r2.pls
    assert abs(r2.pls[3] - 0.55) < 1e-6, r2.pls
    assert all(abs(r2.pls[i] - r2.pl_failure_level) < 1e-6
               for i, c in enumerate(r2.pl_controllable) if not c), f"锁死台未回归 65%: {r2.pls}"
    # 冷却液室泵
    assert r2.pumps[0]["on"] and not r2.pumps[1]["on"], r2.pumps
    assert abs(r2.pumps[0]["level"] - 0.7) < 1e-6, r2.pumps
    assert r2.pl_destroyed is False, r2.pl_destroyed
step("存档恢复反应堆温度/护盾/熔毁/SL·风扇·冷却液·PL掩码·泵", reactor_save_roundtrip)

print("\n".join(results))
print("\n截图目录:", OUT)
fails = [r for r in results if r.strip().startswith("FAIL") or r.strip().startswith("Traceback")]
print(f"\n结果: {sum(1 for r in results if r.strip().startswith('OK'))} 步通过, "
      f"{sum(1 for r in results if r.strip().startswith('FAIL'))} 步失败")
sys.exit(1 if fails else 0)
