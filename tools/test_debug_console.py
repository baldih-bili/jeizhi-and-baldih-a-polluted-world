"""调试控制台自测：/ 开关 / 五条指令 / 权限（单人可用，联机仅房主）。

用法：
    .venv\\Scripts\\python.exe tools/test_debug_console.py
    WURAN_LAN_PORT=59xxx WURAN_LAN_DISC_PORT=59xxx ...   # 联机段落换端口
"""

import os
import sys
import time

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


def key_event(keycode, uni=""):
    return pygame.event.Event(pygame.KEYDOWN, key=keycode, unicode=uni, mod=0)


def press(g, keycode, uni=""):
    """投递一个 KEYDOWN 事件并让 GameManager 自取（走真实的分发链路）。"""
    pygame.event.post(key_event(keycode, uni))
    g.handle_events()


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


def press_command(g, text):
    """模拟「/ 打开 → 逐字输入 → 回车」，全走真实事件分发。

    注意：控制台已打开时按 / 是往框里打斜杠（真实行为），所以只有
    框没开时才按 / 打开；指令文本总是完整输入（含开头的 /）。
    """
    if not g.debug_open:
        press(g, pygame.K_SLASH, "/")
    g.debug_input.clear()             # 清掉探针残留，保证干净输入
    for ch in text:
        press(g, getattr(pygame, f"K_{ch}", 0) if ch.isalnum() else 0, ch)
    press(g, pygame.K_RETURN, "\r")


def last_line(g):
    return g.debug_console.history[-1][0] if g.debug_console.history else ""


def make_pair(tcp):
    h = GameManager()
    h.config._data["net.json"]["room"]["port"] = tcp
    h.lan.room_port = tcp
    disc = int(os.environ.get("WURAN_LAN_DISC_PORT", "0") or 0)
    if disc:
        h.config._data["net.json"]["room"]["disc_port"] = disc
        h.lan.room_disc_port = disc
    h.lan.nickname_override = "房主"
    h.lan.create_room("dbg", "")
    c = GameManager()
    c.config._data["net.json"]["room"]["port"] = tcp
    c.lan.room_port = tcp
    if disc:
        c.config._data["net.json"]["room"]["disc_port"] = disc
        c.lan.room_disc_port = disc
    c.lan.nickname_override = "队友"
    c.lan.join_room({"ip": "127.0.0.1", "port": tcp, "name": "dbg"}, "")
    for _ in range(400):
        h.lan.update(1 / 60)
        c.lan.update(1 / 60)
        if c.lan.client and c.lan.client.is_joined:
            break
        time.sleep(0.01)
    return h, c


def test_single():
    print("[1] 单人：开关 / 五条指令")
    g = GameManager()
    g.start_new_game(tutorial=False)
    press(g, pygame.K_SLASH, "/")
    check("未打开时按 / 能打开", g.debug_open)
    check("debug_open 为真", g.debug_open)
    check("输入框已激活", g.debug_input.active)
    # 打开期间再按 / 应该输入进框而不是重复开
    press(g, pygame.K_SLASH, "/")
    check("打开时按 / 是输入字符", g.debug_input.text.startswith("/"),
          g.debug_input.text)

    # /temp
    press_command(g, "/temp 3500")
    check("/temp 生效", abs(g.reactor.temperature - 3500.0) < 1e-6,
          g.reactor.temperature)
    check("/temp 有回显", "3500" in last_line(g), last_line(g))
    # 引爆瞬态下 /temp 要站得住
    r = g.reactor
    r.blast_active = True
    r.blast_time = 0.0
    press_command(g, "/temp 1200")
    frame([g], 3)
    check("/temp 压住引爆瞬态", abs(r.temperature - 1200.0) < 5.0, r.temperature)
    check("瞬态已收掉", not r.blast_active)

    # /dun
    smax = float(r.thermal.get("shield_max", 100.0))
    press_command(g, "/dun 80")
    check("/dun 生效（80%）", abs(r.shield - smax * 0.8) < 1e-6, r.shield)
    press_command(g, "/dun 150")
    check("/dun 越界钳到 100%", abs(r.shield - smax) < 1e-6, r.shield)
    press_command(g, "/dun abc")
    check("/dun 非数字报用法", "用法" in last_line(g), last_line(g))

    # /wuxian
    press_command(g, "/wuxian")
    check("/wuxian 开启", g.weapon.infinite_ammo)
    w = g.weapon.current_weapon()
    if w and not w.heat_only:
        w.ammo = 1                      # 只剩 1 发
        mag = w.magazine_size
        fired = 0
        for _ in range(mag + 6):        # 远超弹匣容量
            g.weapon.cooldown = 0.0
            g.weapon.pump = 0.0
            if w.charge_time > 0:
                g.weapon.update_charge(1.0, True)
            if g.weapon.try_fire(0.0):
                fired += 1
        check("无限子弹：弹尽仍可连射", fired >= mag + 4, (fired, mag))
        check("无限子弹：不耗弹", w.ammo <= 1, w.ammo)
        check("无限子弹：不触发换弹", not g.weapon.is_reloading)
    press_command(g, "/wuxian")
    check("/wuxian 再次输入关闭", not g.weapon.infinite_ammo)

    # /lh
    press_command(g, "/lh")
    check("/lh 开启", g.cheat_god)
    hp0 = g.player.health
    got = g.damage_player(50.0)
    check("/lh：damage_player 不扣血", got == 0 and g.player.health == hp0,
          (got, g.player.health))
    g.player.health = hp0 * 0.5         # 模拟绕过 damage_player 的污染掉血
    frame([g], 2)
    check("/lh：污染掉血也被锁住", abs(g.player.health - hp0) < 1e-6,
          g.player.health)
    press_command(g, "/lh")
    check("/lh 再次输入关闭", not g.cheat_god)
    hp_before = g.player.health
    g.damage_player(10.0)
    check("关闭后恢复受伤", abs(g.player.health - (hp_before - 10.0)) < 2.0,
          (hp_before, g.player.health))   # 返回值是污染增量，不是伤害

    # /tp
    press_command(g, "/tp")
    check("/tp 落在反应堆控制室",
          g.region_mgr.current_id == "reactor_core", g.region_mgr.current_id)
    check("/tp 落点在控制面板交互范围", g._panel_in_range())
    # 从别的区传送
    g._transition_to_region("pipe_entrance", "forward")
    frame([g], 2)
    press_command(g, "/tp")
    check("/tp 跨区传回控制室", g.region_mgr.current_id == "reactor_core")

    # 杂项
    press_command(g, "/nocommand")
    check("未知指令有提示", "未知指令" in last_line(g), last_line(g))
    press_command(g, "hello")
    check("不以 / 开头有提示", "/ 开头" in last_line(g), last_line(g))
    press(g, pygame.K_ESCAPE)
    check("Esc 关闭", not g.debug_open)
    check("关闭后输入框失活", not g.debug_input.active)
    # 绘制不崩
    surf = pygame.Surface((g.sw, g.sh))
    g.debug_open = True
    g.debug_console.draw(surf, g, True)
    g.debug_console.draw(surf, g, False)
    check("控制台绘制不崩", True)


def test_lan():
    print("[2] 联机：仅房主可用")
    tcp = int(os.environ.get("WURAN_LAN_PORT", "59401"))
    h, c = make_pair(tcp)
    check("双方已连接", h.lan.host is not None and c.lan.client is not None)
    for g in (h, c):
        g.start_new_game(tutorial=False, switch_state=False,
                         warmup_region=g.lan.warmup_region)
        g.machine.change(GameState.PLAYING)
        g.lan.enter_match()
    frame([h, c], 30)
    h.lan.begin_real_match()
    frame([h, c], 40)

    # 客户端：按 / 被拒
    pygame.event.post(key_event(pygame.K_SLASH, "/"))
    c.handle_events()
    check("客户端按 / 打不开", not c.debug_open)
    check("客户端收到拒绝提示", "房主" in c.toast_text if hasattr(c, "toast_text")
          else c.toast_timer > 0, getattr(c, "toast_text", ""))
    # 房主：可用，且 /temp 会通过快照同步给客户端
    pygame.event.post(key_event(pygame.K_SLASH, "/"))
    h.handle_events()
    check("房主能打开调试台", h.debug_open)
    press_command(h, "/temp 4200")
    frame([h, c], 15)                   # 事件随 15Hz 快照走
    check("房主本地温度生效（含几帧升温漂移）",
          abs(h.reactor.temperature - 4200.0) < 30.0, h.reactor.temperature)
    check("客户端温度同步到同值",
          abs(c.reactor.temperature - 4200.0) < 30.0, c.reactor.temperature)
    h.close_debug()
    h.lan.shutdown()
    c.lan.shutdown()


def main():
    pygame.init()
    test_single()
    print("[3] 联机权限（需要端口）")
    try:
        test_lan()
    except Exception as exc:            # noqa: BLE001
        check("联机段落无异常", False, repr(exc))
    print(f"\n结果：通过 {len(PASS)} · 失败 {len(FAIL)}")
    for name in FAIL:
        print("  失败项：", name)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
