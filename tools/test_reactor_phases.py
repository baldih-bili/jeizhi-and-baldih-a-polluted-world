"""反应堆危机链自测（v7）：300℃ 起 / 温度无上限 / 护盾归零 → 自动引爆 PL → 320s 降温窗口
→ 温度达标自动关机（两侧绿激光演出）或窗口耗尽 → 临界 120s → 熔毁 / 逃生。

同时验证「6 阶段手动关机序列」已经从代码里删除。

用法：
    .venv\\Scripts\\python.exe tools/test_reactor_phases.py
"""

import json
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


def fresh():
    g = GameManager()
    g.start_new_game(tutorial=False, switch_state=True)
    return g


def to_shield_break(g, temp=7800.0, shield=0.4):
    """把护盾打到 0，进入紧急关机窗口（不会自动引爆）。"""
    r = g.reactor
    r.temperature = temp
    r.shield = shield
    guard = 0
    while r.phase == "normal" and guard < 600:
        r.update(1 / 60, g)
        guard += 1
    return r


def force_detonate(r):
    """手动引爆手续（成功率打满保证确定性）。"""
    r.em_base_chance = 1.0
    ok, msg = r.try_emergency_shutdown()
    assert ok, msg


def settle_blast(r):
    """跳过引爆瞬态（否则温度被瞬态按着不动）。"""
    r.blast_active = False
    r.blast_time = r.blast_fx_total


# ====================================================================== 1
def test_initial():
    print("[1] 初始状态：300℃ 起 · 无上限 · 温度永远上涨")
    g = fresh()
    r = g.reactor
    check("开局温度 300", abs(r.temperature - 300.0) < 1e-6, r.temperature)
    check("开局护盾满", r.shield >= 100.0, r.shield)
    check("开局阶段 normal", r.phase == "normal", r.phase)
    check("温度无上限（配置里没有 max_temp）",
          "max_temp" not in json.load(open(os.path.join(ROOT, "data", "reactor.json"),
                                           encoding="utf-8"))["thermal"])
    # 冷却拉满也只能压到 rise_floor
    for i in range(r.sl_count):
        r.sls[i] = 1.0
    for i in range(r.fan_count):
        r.fans[i] = 1.0
    for l in r.coolant_loops:
        l["on"], l["level"] = True, 1.0
    for p in r.pumps:
        p["on"], p["level"] = True, 1.0
    rate = r.net_rate()
    check("冷却拉满仍升温（压在 rise_floor）", abs(rate - r.rise_floor) < 0.05, rate)


# ====================================================================== 2
def test_shield_break():
    print("[2] 护盾归零 → 紧急关机窗口（不自动引爆）→ 手动引爆手续")
    g = fresh()
    r = to_shield_break(g)
    check("进入 emergency 阶段", r.phase == "emergency", r.phase)
    check("护盾已记录破裂", r.shield_broken and r.shield == 0.0, r.shield)
    check("PL 阵列未被自动引爆", not r.pl_destroyed, r.pl_destroyed)
    check("热源仍在（净升温）", r.net_rate() > 0, r.net_rate())
    check("引爆瞬态未启动", not r.blast_active and r.blast_seq == 0, r.blast_seq)
    check("紧急窗口 = 320s", abs(r.emergency_timer - 320.0) < 0.2, r.emergency_timer)
    check("初始成功率 95%", abs(r.emergency_chance() - 0.95) < 1e-6, r.emergency_chance())
    check("6 阶段序列代码已删除", not hasattr(r, "STAGES") and not hasattr(r, "advance")
          and not hasattr(r, "stages_started"), "仍有残留属性")
    check("shutdown_armed / trigger_shutdown 已删除",
          not hasattr(r, "shutdown_armed") and not hasattr(r, "trigger_shutdown"))
    # 手动引爆
    force_detonate(r)
    check("手动引爆 → blast", r.phase == "blast", r.phase)
    check("PL 阵列已引爆", r.pl_destroyed, r.pl_destroyed)
    check("所有 PL 功率清零", all(p == 0.0 for p in r.pls), r.pls)
    check("热源清零", r.heat_rate() == 0.0, r.heat_rate())
    check("引爆后净降温", r.net_rate() < 0, r.net_rate())
    check("引爆瞬态已启动", r.blast_active and r.blast_seq >= 1, r.blast_seq)
    check("已记录引爆完成", r.emergency_used)
    ok2, msg2 = r.try_emergency_shutdown()
    check("重复引爆被拒绝", not ok2 and "已经引爆" in msg2, msg2)


# ====================================================================== 3
def test_auto_shutdown():
    print("[3] 手动引爆后温度降到额定值 → 自动关机演出 → 关机成功")
    g = fresh()
    r = to_shield_break(g)
    force_detonate(r)
    settle_blast(r)
    r.temperature = r.recover_temp + 40.0
    g.update_world(1 / 60)
    check("高于解除阈值时仍是 blast", r.phase == "blast", r.phase)
    r.temperature = r.recover_temp - 1.0
    g.update_world(1 / 60)
    check("低于解除阈值 → shutdown 阶段", r.phase == "shutdown", r.phase)
    check("切到关机演出状态", g.machine.current_name == GameState.SHUTDOWN_CINEMATIC,
          g.machine.current_name)
    t0 = r.temperature
    r.update(0.5, g)
    check("演出期间温度冻结", abs(r.temperature - t0) < 1e-6, r.temperature)
    r.resolve_shutdown()
    check("resolve_shutdown → resolved", r.phase == "resolved", r.phase)
    check("finished 为真", r.finished)
    check("shutdown_done 已置位", r.shutdown_done)
    t1 = r.temperature
    r.update(1.0, g)
    check("温度封存（resolved 不再上涨）", r.temperature == t1, r.temperature)


# ====================================================================== 4
def test_window_timeout():
    print("[4] 紧急窗口耗尽（未引爆）→ 临界 120s")
    g = fresh()
    r = to_shield_break(g)
    check("仍在紧急窗口", r.phase == "emergency", r.phase)
    r.emergency_timer = 0.4
    r.temperature = 6500.0            # 远高于额定值，压不下来
    guard = 0
    while r.phase == "emergency" and guard < 300:
        g.update_world(1 / 60)
        guard += 1
    check("窗口耗尽 → critical", r.phase == "critical", r.phase)
    check("meltdown 标记为真", r.meltdown)
    check("临界倒计时 = 120s", abs(r.critical_timer - 120.0) < 1.0, r.critical_timer)
    check("切到临界演出", g.machine.current_name == GameState.CRITICAL_CINEMATIC,
          g.machine.current_name)
    ok = r.resolve_escape()
    check("从下水道逃生 → resolved", ok and r.phase == "resolved" and r.escape_done)


# ====================================================================== 5
def test_meltdown():
    print("[5] 临界倒计时归零 → 熔毁")
    g = fresh()
    r = to_shield_break(g)
    r.emergency_timer = 0.01
    r.temperature = 6500.0
    g.update_world(1 / 60)
    r.critical_timer = 0.01
    g.update_world(1 / 60)
    check("熔毁演出已触发", g.machine.current_name == GameState.MELTDOWN_CINEMATIC,
          g.machine.current_name)


# ====================================================================== 6
def test_save_migration():
    print("[6] 存档兼容：v7 旧档 emergency+已引爆 → blast；v6 旧档 emergency 保持")
    g = fresh()
    r = g.reactor
    r.from_save({"phase": "emergency", "emergency_timer": 100.0,
                 "temperature": 5000.0})
    check("未引爆的 emergency 保持原阶段", r.phase == "emergency", r.phase)
    check("计时保留", abs(r.emergency_timer - 100.0) < 1e-6, r.emergency_timer)
    r.from_save({"phase": "emergency", "emergency_timer": 100.0,
                 "temperature": 5000.0, "pl_destroyed": True})
    check("v7 旧档（已引爆）→ blast", r.phase == "blast", r.phase)
    check("引爆状态保留", r.pl_destroyed)
    r.from_save({"phase": "resolved"})
    check("resolved 读档 → shutdown_done", r.shutdown_done and r.phase == "resolved")


# ====================================================================== 7
def test_ending():
    print("[7] 结局判定")
    g = fresh()
    r = g.reactor
    to_shield_break(g)
    force_detonate(r)
    settle_blast(r)
    r.temperature = r.recover_temp - 1.0
    g.update_world(1 / 60)
    r.resolve_shutdown()
    check("关机成功 + 已知棒序 → perfect", r.resolve_ending({"knows_rod_sequence"}) == "perfect",
          r.resolve_ending({"knows_rod_sequence"}))
    check("关机成功（无 flag）→ emergency", r.resolve_ending(set()) == "emergency",
          r.resolve_ending(set()))
    r.escape_done = True
    check("逃生优先于关机", r.resolve_ending(set()) == "escape")
    r.meltdown = True
    check("熔毁优先级最高", r.resolve_ending(set()) == "meltdown")


# ====================================================================== 8
def test_cinematic_config():
    print("[8] 关机演出配置与音效接线")
    cfg = json.load(open(os.path.join(ROOT, "data", "shutdown_cinematic.json"),
                         encoding="utf-8"))
    tl = cfg["timeline"]
    check("fire = charge_end（蓄力音效播完才发射）",
          abs(tl["fire"] - tl["charge_end"]) < 1e-6, (tl["fire"], tl["charge_end"]))
    check("burst = fire + 5.0（发射 5 秒后小爆炸）",
          abs(tl["burst"] - tl["fire"] - 5.0) < 1e-6, tl["burst"])
    check("时间轴总长足够", cfg["total"] >= tl["text_in"] > tl["burst"], cfg["total"])

    audio = json.load(open(os.path.join(ROOT, "data", "audio.json"), encoding="utf-8"))
    files = audio["sfx_files"]["files"]
    for key in ("charge", "fire", "burst"):
        name = cfg["sfx"][key]
        check(f"音效 {key}={name} 已注册", name in files, name)
    check("核心爆炸用 shutdown_burst（acgcb.mp3）",
          files["shutdown_burst"]["file"] == "shutdown_burst.mp3",
          files["shutdown_burst"]["file"])


# ====================================================================== 9
def test_draw():
    print("[9] 界面绘制不崩（各阶段 HUD / 关机演出）")
    g = fresh()
    surf = pygame.Surface((g.sw, g.sh))
    for phase in ("normal", "emergency", "blast", "shutdown", "critical", "resolved"):
        g.reactor.phase = phase
        g.reactor.meltdown = phase == "critical"
        try:
            g.hud.draw(surf, g)
            ok, err = True, ""
        except Exception as e:            # noqa: BLE001
            ok, err = False, str(e)
        check(f"HUD 绘制不崩（{phase}）", ok, err)

    # 关机演出整段跑一遍（含结束回调）
    g2 = fresh()
    r = g2.reactor
    to_shield_break(g2)
    force_detonate(r)
    settle_blast(r)
    r.temperature = r.recover_temp - 1.0
    g2.update_world(1 / 60)
    st = g2.machine.states[GameState.SHUTDOWN_CINEMATIC]
    err = ""
    try:
        for i in range(int(17 * 60)):
            st.update(1 / 60)
            if i % 12 == 0:
                st.draw(surf)
            if g2.machine.current_name != GameState.SHUTDOWN_CINEMATIC:
                break
        ok = True
    except Exception as e:                # noqa: BLE001
        ok, err = False, str(e)
    check("关机演出 17 秒全程绘制不崩", ok, err)
    check("演出结束 → 关机成功 → 结局",
          r.phase == "resolved" and g2.machine.current_name == GameState.ENDING,
          (r.phase, g2.machine.current_name))


# ====================================================================== 10
def test_overload_recover():
    print("[10] PL 引爆 → SL 自动过载锁定 → 熔毁阶段温度回到安全线即解除")
    g = fresh()
    r = to_shield_break(g)
    force_detonate(r)
    settle_blast(r)
    check("引爆后 SL 自动过载", r.sl_overloaded)
    check("SL 全部满功率", all(abs(s - 1.0) < 1e-6 for s in r.sls), r.sls)
    r.adjust_sl(0, -0.5)
    check("过载时 SL 拉杆失效", abs(r.sls[0] - 1.0) < 1e-6, r.sls[0])
    check("过载后按固定速率降温（-600°C/s）",
          abs(r.cooling_rate() - 600.0) < 0.01, r.cooling_rate())
    check("过载后净率就是 -600°C/s（不再逐项累加）",
          abs(r.net_rate() + 600.0) < 0.01, r.net_rate())
    # 600°C/s 意味着 12000 降到 recover_temp(6000) 正好 10 秒
    keep = (r.phase, r.temperature, r.emergency_timer, r.blast_active)
    r.temperature = 12000.0
    r.blast_active = False
    for _ in range(600):                  # 10 秒 @60fps
        r.update(1 / 60, g)
        if r.phase != "blast":
            break
    check("12000°C 约 10 秒降到解除线", 5900.0 <= r.temperature <= 6100.0,
          round(r.temperature, 1))
    # 这一段只为测斜率，把状态还回去，后面的用例还要用
    r.phase, r.temperature, r.emergency_timer, r.blast_active = keep

    r.emergency_timer = 0.01
    r.temperature = r.recover_temp + 500.0
    g.update_world(1 / 60)
    check("窗口耗尽 → critical", r.phase == "critical", r.phase)
    r.temperature = r.recover_temp - 100.0
    g.update_world(1 / 60)
    check("熔毁阶段温度回到安全线 → 解除", r.phase in ("shutdown", "resolved"), r.phase)
    check("熔毁标记已清除", not r.meltdown, r.meltdown)


# ====================================================================== 11
def test_escape_region_only():
    print("[11] 逃生点只认下水道（escape.region）")
    g = fresh()
    r = g.reactor
    r.phase = "critical"
    r.meltdown = True
    r.critical_timer = 60.0
    esc = g._escape_region_id()
    g.region_mgr.current_id = "reactor_core"
    check("非下水道不算逃生点", not g._in_escape_region(), g.region_mgr.current_id)
    g.region_mgr.current_id = esc
    check("下水道是逃生点", g._in_escape_region(), esc)


def main():
    test_initial()
    test_shield_break()
    test_auto_shutdown()
    test_window_timeout()
    test_meltdown()
    test_save_migration()
    test_ending()
    test_cinematic_config()
    test_draw()
    test_overload_recover()
    test_escape_region_only()
    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        print("失败项：" + " / ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
