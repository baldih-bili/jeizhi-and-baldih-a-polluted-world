"""开场演出（INTRO_CINEMATIC）自测：4 红 PL + 2 蓝 SL / 时间轴 / 白屏 / 温度面板 / F9 / 联机对齐。

用法：
    .venv\\Scripts\\python.exe tools/test_intro.py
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


def fresh():
    g = GameManager()
    g.start_new_game(tutorial=False, switch_state=True)
    return g


def run(g, seconds, dt=1 / 60):
    """推进演出时间轴并顺带绘制（绘制路径也要保证不崩）。"""
    st = g.machine.states[GameState.INTRO_CINEMATIC]
    end = st.t + seconds
    guard = 0
    while st.t < end and g.machine.current_name == GameState.INTRO_CINEMATIC:
        g.machine.update(dt)
        g.machine.draw(g.screen)
        guard += 1
        if guard > 60 * 40:
            break
    return st


def main():
    pygame.init()
    g = fresh()
    cfg = g.config.get("intro_cinematic.json") or {}
    tl = cfg.get("timeline", {}) or {}
    st = g.machine.states[GameState.INTRO_CINEMATIC]

    # ---------------------------------------------------------------- 1
    print("[1] 配置与注册")
    check("INTRO_CINEMATIC 已注册", GameState.INTRO_CINEMATIC in g.machine.states)
    keys = ("charge_end", "impact", "core", "sl_lock", "text_in", "reveal", "ui_in")
    check("时间轴字段齐全", all(k in tl for k in keys), str(list(tl)))
    order = [float(tl[k]) for k in keys]
    check("时间轴单调递增", order == sorted(order), order)
    check("蓄力 8.85 秒（与聚能音效同长）",
          abs(float(tl.get("charge_end", 0)) - 8.85) < 0.02, tl.get("charge_end"))
    check("总时长 >= 10 秒", float(cfg.get("total", 0)) >= 10.0, cfg.get("total"))
    check("演出状态不推进世界", st.update_world is False)

    # ---------------------------------------------------------------- 2
    print("[2] 4 台红色 PL + 2 台蓝色 SL")
    pl = cfg.get("pl") or {}
    sl = cfg.get("sl") or {}
    check("4 台 PL 发射器", len(pl.get("spots") or []) == 4, len(pl.get("spots") or []))
    check("2 台 SL 稳定器", len(sl.get("spots") or []) == 2, len(sl.get("spots") or []))
    check("PL 是红色", tuple(pl.get("color", [])) == (255, 74, 58), pl.get("color"))
    check("SL 是蓝色", tuple(sl.get("color", [])) == (86, 168, 255), sl.get("color"))
    check("PL 有独立铭牌", len(pl.get("labels") or []) == 4, pl.get("labels"))
    check("SL 有独立铭牌", len(sl.get("labels") or []) == 2, sl.get("labels"))
    spots = pl.get("spots") or []
    check("4 台分居四角（x/y 各两个正负）",
          len({s[0] > 0 for s in spots}) == 2 and len({s[1] > 0 for s in spots}) == 2,
          spots)

    # ---------------------------------------------------------------- 3
    print("[3] 输入锁 + 世界冻结")
    g.start_intro()
    check("已进入演出状态", g.machine.current_name == GameState.INTRO_CINEMATIC)
    for k in (pygame.K_w, pygame.K_SPACE, pygame.K_ESCAPE, pygame.K_i):
        ev = pygame.event.Event(pygame.KEYDOWN, key=k, unicode="", mod=0)
        check(f"按键 {pygame.key.name(k)} 被吞掉", g.machine.handle_event(ev) is True)
    check("鼠标点击也被吞",
          g.machine.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN,
                                                    button=1, pos=(10, 10))) is True)
    px, py_ = g.player.x, g.player.y
    temp0 = g.reactor.temperature
    sh0 = g.reactor.shield
    for _ in range(120):
        g.machine.update(1 / 60)
    check("玩家没有被输入推动", abs(g.player.x - px) < 1e-6 and abs(g.player.y - py_) < 1e-6)
    check("反应堆温度没被演出推进", abs(g.reactor.temperature - temp0) < 1e-6,
          g.reactor.temperature)
    check("护盾没被演出推进", abs(g.reactor.shield - sh0) < 1e-6)

    # ---------------------------------------------------------------- 4
    print("[4] 时间轴：蓄力 → 齐射 → 汇聚 → 核心 → SL 锁定")
    st = g.machine.states[GameState.INTRO_CINEMATIC]
    g.replay_intro()
    check("重播后时间轴归零", st.t < 0.05, st.t)
    run(g, 0.2)
    check("开局就播聚能音效", "charge" in st._played, st._played)
    check("蓄力阶段还未开火", "fire" not in st._played, st._played)
    # 蓄力进度：错峰开始、同时充满
    p0 = st._charge_progress(0, float(tl["charge_end"]))
    p3 = st._charge_progress(3, float(tl["charge_end"]))
    check("四台在 charge_end 同时充满 100%", abs(p0 - 1.0) < 1e-6 and abs(p3 - 1.0) < 1e-6,
          (p0, p3))
    check("错峰通电（第 4 台此刻比第 1 台落后）",
          st._charge_progress(3, 1.2) < st._charge_progress(0, 1.2),
          (st._charge_progress(0, 1.2), st._charge_progress(3, 1.2)))
    st.t = float(tl["charge_end"]) - 0.02
    run(g, 0.1)
    check("charge_end 立刻开火", "fire" in st._played, st._played)
    st.t = float(tl["impact"]) - 0.02
    run(g, 0.1)
    check("impact 播核心音效", "core" in st._played, st._played)
    check("impact 触发镜头震动", g.shaker.amp > 0, g.shaker.amp)

    # ---------------------------------------------------------------- 5
    print("[5] 白屏曲线")
    impact = float(tl["impact"])
    f = cfg.get("flash") or {}
    rise = float(f.get("rise", 0.06))
    hold = float(f.get("hold", 0.16))
    fade = float(f.get("fade", 0.95))
    check("撞击前不白屏", st._flash_alpha(impact - 0.01) == 0)
    check("峰值是满白", st._flash_alpha(impact + rise + 0.001) == 255,
          st._flash_alpha(impact + rise + 0.001))
    check("保持段仍满白", st._flash_alpha(impact + rise + hold * 0.5) == 255)
    tail = st._flash_alpha(impact + rise + hold + fade * 0.5)
    check("淡出段是半透明", 40 < tail < 220, tail)
    check("淡完彻底消失", st._flash_alpha(impact + rise + hold + fade + 0.05) == 0)

    # ---------------------------------------------------------------- 6
    print("[6] 屏幕上方常驻【反应堆温度】")
    tui = cfg.get("temp_ui") or {}
    check("配置了温度面板文案", bool(tui.get("label")), tui)
    check("标签是「反应堆温度」", str(tui.get("label")) == "反应堆温度", tui.get("label"))
    st.t = 2.0
    g.machine.draw(g.screen)
    # 面板在顶部中间：统计 12~60 行之间的暖色像素（面板底 + 温度数字）
    warm = 0
    for x in range(g.sw // 2 - 160, g.sw // 2 + 160, 2):
        for y in range(12, 58, 2):
            r_, g_, b_, *_ = g.screen.get_at((x, y))
            if r_ > 90 and r_ > g_ + 12:
                warm += 1
    check("温度面板真的画在屏幕上方", warm > 60, warm)

    # ---------------------------------------------------------------- 7
    print("[7] 结束提示 + 解除输入锁")
    st.t = st.total - 0.05
    run(g, 0.2)
    check("演出结束进入 PLAYING", g.machine.current_name == GameState.PLAYING,
          g.machine.current_name)
    texts = cfg.get("texts") or {}
    check("提示文案是 SL 稳定器已锁定",
          "SL" in str(texts.get("title", "")) and "控制台" in str(texts.get("sub", "")),
          texts)
    check("游戏内补发同样提示", "SL" in g.toast_text and "控制台" in g.toast_text,
          g.toast_text)

    # ---------------------------------------------------------------- 8
    print("[8] F9 重播（事件级）")
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F9,
                                         unicode="", mod=0))
    g.handle_events()
    check("F9 从对局中触发演出", g.machine.current_name == GameState.INTRO_CINEMATIC,
          g.machine.current_name)
    run(g, 1.0)
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F9,
                                         unicode="", mod=0))
    g.handle_events()
    st = g.machine.states[GameState.INTRO_CINEMATIC]
    check("演出中按 F9 也能重播（事件不被吞）", st.t < 0.05, round(st.t, 2))

    # ---------------------------------------------------------------- 9
    print("[9] 联机：只对齐时间锚点，不打断对局")
    g4 = fresh()
    lan = g4.lan
    lan.intro_pending = True
    lan.intro_done = False
    lan.intro_sync_at = None
    g4.machine.change(GameState.PLAYING)
    lan._apply_event({"k": "intro"})
    check("收到 intro 包不会打断正在进行的对局",
          g4.machine.current_name == GameState.PLAYING, g4.machine.current_name)
    check("收到 intro 包会记下时间锚点", lan.intro_sync_at is not None)
    import time as _t
    lan.intro_sync_at = _t.monotonic() - 3.0
    check("intro_age 大约 3 秒", 2.8 < lan.intro_age() < 3.4, lan.intro_age())
    g4.start_intro(start_at=lan.intro_age())
    st4 = g4.machine.states[GameState.INTRO_CINEMATIC]
    check("慢端从房主的进度接着演", 2.8 < st4.t < 3.4, st4.t)
    g4.machine.change(GameState.PLAYING)
    g4.start_intro(start_at=99.0)
    g4.machine.update(1 / 60)
    check("落后太多直接跳过演出", g4.machine.current_name == GameState.PLAYING,
          g4.machine.current_name)

    # ---------------------------------------------------------------- 10
    print("[10] 绘制性能与非纯黑")
    g5 = fresh()
    g5.start_intro()
    st5 = g5.machine.states[GameState.INTRO_CINEMATIC]
    import time
    costs = []
    for target in (2.0, 8.90, 9.30, 11.60):
        while st5.t < target:
            t0 = time.perf_counter()
            g5.machine.update(1 / 60)
            g5.machine.draw(g5.screen)
            costs.append((time.perf_counter() - t0) * 1000)
        best = 0
        for i in range(300):
            x = int(g5.sw * (0.2 + 0.6 * ((i * 37) % 100) / 100.0))
            y = int(g5.sh * (0.2 + 0.6 * ((i * 61) % 100) / 100.0))
            r_, gg_, b_, *_ = g5.screen.get_at((x, y))
            best = max(best, r_, gg_, b_)
        check(f"t={target:.1f}s 帧不是纯黑", best > 20, best)
    avg = sum(costs) / max(1, len(costs))
    check("单帧平均 < 8ms", avg < 8.0, round(avg, 2))

    # ---------------------------------------------------------------- 汇总
    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        print("失败项：" + " / ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
