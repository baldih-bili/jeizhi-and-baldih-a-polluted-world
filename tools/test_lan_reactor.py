"""联机反应堆同步 + 队友子弹轨迹自测：

1. 房主权威：客户端不本地积分，温度/阶段/护盾全随快照走（不出现「房主关机成功、
   成员还在熔毁」的分叉）；
2. 护盾归零 → 两端同时看到紧急关机窗口（客户端不自动引爆）；
3. 客户端引爆手续 → 房主裁定成功 → 两端同进 blast、PL 清零；
4. 客户端拉杆 → 房主反应堆数值收敛；客户端泵开关 → 房主生效；
5. 温度降到 400°C 额定值 → 两端同时进关机演出；
6. 紧急窗口耗尽 → 两端同时进临界；
7. 客户端逃生申请 → 全队危机解除；
8. 队友开枪事件 → 本机生成纯视觉子弹轨迹（不打伤害、霰弹多弹丸、撞墙即灭）。

用法：
    WURAN_LAN_PORT=59xxx WURAN_LAN_DISC_PORT=59xxx \\
        .venv\\Scripts\\python.exe tools/test_lan_reactor.py
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "data"))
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


def frame(games, n, dt=1 / 60):
    for _ in range(n):
        for g in games:
            if g.machine.update_world:
                g.time += dt
                g.update_world(dt)
        for g in games:
            g.machine.update(dt)
            g.lan.update(dt)
        time.sleep(0.0015)


def make_pair(tcp):
    h = GameManager()
    # 这个用例只验反应堆数值同步：关掉「护盾破裂播视频」（v7.8 会把世界冻 45 秒，
    # 那是 test_video.py 的活，别在这里串味）
    h.config._data["video.json"]["enabled"] = False
    h.config._data["net.json"]["room"]["port"] = tcp
    h.lan.room_port = tcp
    disc = int(os.environ.get("WURAN_LAN_DISC_PORT", "0") or 0)
    if disc:
        h.config._data["net.json"]["discovery"]["port"] = disc
    h.lan.nickname_override = "房主"
    ok, err = h.lan.create_room("反应堆同步", "")
    if not ok:
        raise RuntimeError(err)

    c = GameManager()
    c.config._data["video.json"]["enabled"] = False
    c.config._data["net.json"]["room"]["port"] = tcp
    c.lan.room_port = tcp
    if disc:
        c.config._data["net.json"]["discovery"]["port"] = disc
    c.lan.nickname_override = "队友"
    c.lan.join_room({"ip": "127.0.0.1", "port": tcp, "name": "反应堆同步"}, "")
    for _ in range(400):
        h.lan.update(1 / 60)
        c.lan.update(1 / 60)
        if c.lan.client is not None and c.lan.client.is_joined:
            break
        time.sleep(0.01)
    return h, c


def enter_match(h, c):
    for g in (h, c):
        g.start_new_game(tutorial=False, switch_state=False,
                         warmup_region=g.lan.warmup_region)
        g.machine.change(GameState.PLAYING)
        g.lan.enter_match()
    frame([h, c], 30)
    h.lan.begin_real_match()
    frame([h, c], 40)


# ======================================================================
def test_sync_basics(h, c):
    print("[1] 房主权威：客户端不积分，状态随快照走")
    rh, rc = h.reactor, c.reactor
    check("两端反应堆都已激活", rh.active and rc.active, (rh.active, rc.active))
    rh.temperature = 4200.0
    rh.shield = 80.0
    frame([h, c], 30)
    check("客户端温度跟随房主", abs(rc.temperature - rh.temperature) < 25.0,
          (round(rc.temperature, 1), round(rh.temperature, 1)))
    check("客户端护盾跟随房主", abs(rc.shield - rh.shield) < 2.0,
          (rc.shield, rh.shield))
    # 房主独走 3 秒：客户端温度不会自己动（没有本地积分）
    t_before = rc.temperature
    rh.temperature = 5000.0
    frame([h, c], 180)
    check("客户端不再本地积分（温度只在快照后跳变）",
          abs(rc.temperature - rh.temperature) < 25.0,
          (round(rc.temperature, 1), round(rh.temperature, 1)))
    check("阶段一致", rc.phase == rh.phase, (rc.phase, rh.phase))


def test_shield_break(h, c):
    print("[2] 护盾归零：两端同时进紧急窗口，客户端不自动引爆")
    rh, rc = h.reactor, c.reactor
    rh.temperature = 7400.0
    rh.shield = 0.15
    frame([h, c], 90)
    check("房主进紧急窗口", rh.phase == "emergency", rh.phase)
    check("客户端跟随进紧急窗口", rc.phase == "emergency", rc.phase)
    check("客户端没有自动引爆", not rc.pl_destroyed, rc.pl_destroyed)
    check("窗口秒数一致", abs(rc.emergency_timer - rh.emergency_timer) < 2.0,
          (round(rc.emergency_timer, 1), round(rh.emergency_timer, 1)))


def test_client_detonate(h, c):
    print("[3] 客户端引爆手续 → 房主裁定 → 两端同进 blast")
    rh, rc = h.reactor, c.reactor
    # 客户端提交引爆（成功率拉满保证确定性）
    rc.em_base_chance = 1.0
    rh.em_base_chance = 1.0
    st = c.machine.states[GameState.PUZZLE] if GameState.PUZZLE in c.machine.states \
        else None
    c.lan.client.send_reactor_op("emergency")
    frame([h, c], 60)
    check("房主已引爆", rh.phase == "blast" and rh.pl_destroyed, rh.phase)
    check("客户端跟随进 blast", rc.phase == "blast", rc.phase)
    check("客户端 PL 已清零视图", rc.pl_destroyed and all(p == 0.0 for p in rc.pls),
          rc.pls)
    check("引爆瞬态可见", rc.blast_seq >= 1, rc.blast_seq)


def test_console_ops(h, c):
    print("[4] 控制台操作上报：拉杆 / 泵开关在房主端收敛")
    rh, rc = c.reactor, h.reactor          # 注意：这节专门测「客户端改、房主变」
    # 客户端把 SL-1 拉满
    c.lan.client.send_reactor_op("sl", 0, 1.0)
    # 客户端开 1 号泵
    c.lan.client.send_reactor_op("pump_on", 0)
    frame([h, c], 40)
    check("房主 SL-1 被拉满", abs(rh.sls[0] - 1.0) < 0.05, rh.sls)
    check("房主 1 号泵已开", rh.pumps[0]["on"], rh.pumps)
    check("客户端视图与房主一致", rc.sls[0] > 0.95 and rc.pumps[0]["on"],
          (rc.sls[0], rc.pumps[0]["on"]))


def test_shutdown_sync(h, c):
    print("[5] 温度降到 400°C 额定值 → 两端同时进关机演出")
    rh, rc = h.reactor, c.reactor
    rh.blast_active = False
    rh.blast_time = rh.blast_fx_total
    rh.temperature = rh.shutdown_temp - 1.0
    frame([h, c], 40)
    check("房主进关机演出", rh.phase == "shutdown", rh.phase)
    check("客户端跟随进关机演出", rc.phase == "shutdown", rc.phase)
    check("客户端切到演出状态",
          c.machine.current_name == GameState.SHUTDOWN_CINEMATIC,
          c.machine.current_name)
    check("房主也切到演出状态",
          h.machine.current_name == GameState.SHUTDOWN_CINEMATIC,
          h.machine.current_name)
    # 演出播完 → 两端都进结局（危机解除）
    for _ in range(int(20 * 60)):
        frame([h, c], 1)
        if h.machine.current_name != GameState.SHUTDOWN_CINEMATIC:
            break
    frame([h, c], 30)
    check("房主演出结束 → resolved", rh.phase == "resolved", rh.phase)
    check("客户端演出结束 → resolved", rc.phase == "resolved", rc.phase)


def test_critical_and_escape():
    tcp = int(os.environ.get("WURAN_LAN_PORT", "59200"))
    h, c = make_pair(tcp + 3)
    enter_match(h, c)
    print("[6] 紧急窗口耗尽 → 两端同进临界；客户端逃生 → 全队解除")
    rh, rc = h.reactor, c.reactor
    rh.temperature = 7200.0
    rh.shield = 0.0
    frame([h, c], 60)
    check("房主进紧急窗口", rh.phase == "emergency", rh.phase)
    rh.emergency_timer = 0.3
    rh.temperature = 6600.0          # 不引爆，直接耗尽窗口
    frame([h, c], 120)
    check("房主进临界", rh.phase == "critical", rh.phase)
    check("客户端跟随进临界", rc.phase == "critical", rc.phase)
    check("客户端临界演出", c.machine.current_name == GameState.CRITICAL_CINEMATIC,
          c.machine.current_name)
    # 等客户端临界演出播完回到 PLAYING（演出 4.6s，快照/事件不等人）
    for _ in range(420):
        frame([h, c], 1)
        if c.machine.current_name == GameState.PLAYING:
            break
    check("客户端演出播完回到游玩", c.machine.current_name == GameState.PLAYING,
          c.machine.current_name)
    # 客户端提交逃生申请
    c.lan.client.send_reactor_op("escape")
    frame([h, c], 60)
    check("房主端危机解除", rh.phase == "resolved" and rh.escape_done,
          (rh.phase, rh.escape_done))
    # 逃生者本人：收到房主广播后直接进「逃离」结局（此后不再消费快照，
    # 本机 reactor.phase 停留在 critical 是预期行为，玩家看到的是结局画面）
    check("逃生者进入逃离结局", c.machine.current_name == GameState.ENDING,
          c.machine.current_name)
    h.lan.shutdown()
    c.lan.shutdown()


def test_tracers():
    print("[7] 队友子弹轨迹：纯视觉、不伤害、霰弹多弹丸、撞墙即灭")
    tcp = int(os.environ.get("WURAN_LAN_PORT", "59200"))
    h, c = make_pair(tcp + 5)
    enter_match(h, c)
    # 房主开一枪步枪（storm：单弹丸），客户端应长出 1 颗 cosmetic 子弹
    h.lan.broadcast_own_shot(h.player.x, h.player.y, 0.3, "storm")
    frame([h, c], 12)              # 事件随 15Hz 快照走，多等几帧
    cb = [b for b in c.weapon.bullets if getattr(b, "cosmetic", False)]
    check("客户端看到房主弹道", len(cb) == 1, len(cb))
    if cb:
        b = cb[0]
        check("视觉弹无伤害", b.damage == 0.0, b.damage)
        check("视觉弹在飞（速度来自武器）", b.vx > 0, b.vx)
    # 霰弹枪：多弹丸
    h.lan.broadcast_own_shot(h.player.x, h.player.y, 0.3, "breaker")
    frame([h, c], 12)
    cb = [b for b in c.weapon.bullets if getattr(b, "cosmetic", False)]
    check("霰弹生成多颗视觉弹丸", len(cb) >= 7, len(cb))
    # 客户端开枪 → 房主端也该有视觉弹
    n_before = len([b for b in h.weapon.bullets if getattr(b, "cosmetic", False)])
    c.lan.client.send_shot(c.player.x, c.player.y, 1.2, "storm")
    frame([h, c], 12)
    hb = [b for b in h.weapon.bullets if getattr(b, "cosmetic", False)]
    check("房主看到客户端弹道", len(hb) > n_before, (n_before, len(hb)))
    # 视觉弹不打伤害：把一颗怪放到弹道上，飞一会儿血量不变
    frame([h, c], 30)
    e = next((e for e in h.enemies if not e.dead), None)
    if e is not None and cb:
        hp0 = e.health
        e.x, e.y = cb[-1].x, cb[-1].y      # 让新的视觉弹从怪身上穿过
        h.lan.broadcast_own_shot(e.x - 40, e.y, 0.0, "storm")
        frame([h, c], 12)
        check("视觉弹不扣怪物血量", e.health == hp0 and not e.dead,
              (hp0, e.health))
    # 撞墙即灭：对着墙打，短时间内弹丸数下降
    n0 = len([b for b in c.weapon.bullets if getattr(b, "cosmetic", False)])
    frame([h, c], 120)
    n1 = len([b for b in c.weapon.bullets if getattr(b, "cosmetic", False)])
    check("视觉弹会消失（射程/撞墙回收）", n1 < n0 or n1 == 0, (n0, n1))
    h.lan.shutdown()
    c.lan.shutdown()


def main():
    pygame.init()
    tcp = int(os.environ.get("WURAN_LAN_PORT", "59200"))
    h, c = make_pair(tcp)
    enter_match(h, c)

    test_sync_basics(h, c)
    test_shield_break(h, c)
    test_client_detonate(h, c)
    test_console_ops(h, c)
    test_shutdown_sync(h, c)
    h.lan.shutdown()
    c.lan.shutdown()

    test_critical_and_escape()
    test_tracers()

    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        print("失败项：" + " / ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
