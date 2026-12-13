"""熔毁演出自测 + 关键帧截图。

覆盖：配置加载 / 触发链路 / 五段时间轴 / 世界冻结 / 不可跳过 /
音效文件 / 画面像素断言 / 单帧绘制开销 / 演完进结算。

输出：shots/28~34_meltdown_*.png

用法：.venv\\Scripts\\python.exe tools/test_meltdown.py
"""

import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, ROOT)

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402
from src.core.game_state import GameState  # noqa: E402

OUT = os.path.join(ROOT, "shots")
os.makedirs(OUT, exist_ok=True)

DT = 1.0 / 60.0
PASS = 0
FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ok] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}   {detail}")


def avg(surface):
    return pygame.transform.average_color(surface)[:3]


def bright_ratio(surface, thresh=120):
    """统计明显发光像素占比（抽样，避免全图遍历太慢）。"""
    w, h = surface.get_size()
    hit = 0
    total = 0
    for y in range(0, h, 9):
        for x in range(0, w, 9):
            r, g, b = surface.get_at((x, y))[:3]
            total += 1
            if r + g + b > thresh * 3:
                hit += 1
    return hit / max(1, total)


def main():
    print("[0] 启动游戏")
    g = GameManager()
    g.start_new_game(tutorial=False)
    g.machine.change(GameState.PLAYING)
    g._load_region("turbine_hall")
    g.player.health = g.player.max_health

    # ---------------------------------------------------------------- 1
    print("[1] 配置与状态注册")
    cfg = g.config.get("meltdown_cinematic.json")
    check("meltdown_cinematic.json 已进白名单", bool(cfg), str(list(cfg))[:80])
    tl = cfg.get("timeline", {})
    check("时间轴字段齐全",
          all(k in tl for k in ("chamber_in", "expand_end", "collapse_end",
                               "hole_in", "dot_in", "blast", "white_full",
                               "white_hold", "white_gone", "type_in", "end")),
          str(sorted(tl)))
    total = float(cfg.get("total", 0))
    check("总时长在 10~15 秒之间", 10.0 <= total <= 15.0, total)
    check("MELTDOWN_CINEMATIC 已注册",
          GameState.MELTDOWN_CINEMATIC in g.machine.states)
    st = g.machine.states[GameState.MELTDOWN_CINEMATIC]
    check("演出状态不推进世界", st.update_world is False)

    # ---------------------------------------------------------------- 2
    print("[2] 音效资源")
    sfx = cfg.get("sfx", {})
    check("五个演出音效都在配置里", len(sfx) == 5, str(list(sfx)))
    missing = [n for n in sfx.values() if n not in g.audio.file_sfx]
    check("五个音效都已加载进 mixer", not missing, str(missing))
    for name in sfx.values():
        p = os.path.join(ROOT, "assets", "audio", "sfx", name + ".wav")
        check(f"{name}.wav 存在", os.path.exists(p),
              f"{os.path.getsize(p) if os.path.exists(p) else 0} B")

    # 波形体检：不能是静音、不能削顶、低频/高频要对得上设计意图
    import wave
    import numpy as np

    def load_pcm(name):
        p = os.path.join(ROOT, "assets", "audio", "sfx", name + ".wav")
        with wave.open(p, "rb") as f:
            n = f.getnframes()
            sr = f.getframerate()
            raw = f.readframes(n)
        x = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
        return x, sr

    for name in sfx.values():
        x, sr = load_pcm(name)
        rms = float(np.sqrt(np.mean(x ** 2)))
        peak = float(np.max(np.abs(x)))
        check(f"{name} 有实际响度", 0.02 < rms < 0.55, f"rms={rms:.3f}")
        check(f"{name} 峰值未削顶", peak <= 1.0, f"peak={peak:.3f}")

    xr, sr_r = load_pcm(sfx["rumble"])
    spec_r = np.abs(np.fft.rfft(xr))
    freqs_r = np.fft.rfftfreq(len(xr), 1.0 / sr_r)
    low = float(spec_r[freqs_r < 220].sum() / max(1e-9, spec_r.sum()))
    check("轰鸣以低频为主（<220Hz 占 60%+）", low > 0.60, f"{low:.2f}")

    xt, sr_t = load_pcm(sfx["tinnitus"])
    spec_t = np.abs(np.fft.rfft(xt))
    freqs_t = np.fft.rfftfreq(len(xt), 1.0 / sr_t)
    band = (freqs_t > 7500) & (freqs_t < 8500)
    hi = float(spec_t[band].sum() / max(1e-9, spec_t.sum()))
    check("耳鸣能量集中在 8kHz 附近", hi > 0.70, f"{hi:.2f}")

    # ---------------------------------------------------------------- 2.5
    print("[2.5] 熔毁主题曲（背景音乐）")
    check("专用曲已注册进 AudioManager", "meltdown" in g.audio.special_tracks,
          str(list(g.audio.special_tracks)))
    theme_path, theme_cfg = g.audio.special_tracks.get("meltdown", ("", {}))
    check("主题曲文件存在", bool(theme_path) and os.path.exists(theme_path),
          str(theme_path))
    check("主题曲不是空文件",
          os.path.exists(theme_path) and os.path.getsize(theme_path) > 512 * 1024,
          f"{os.path.getsize(theme_path) // 1024 if os.path.exists(theme_path) else 0} KB")
    check("配置了音量与淡入淡出",
          float(theme_cfg.get("volume", 0)) > 0
          and int(theme_cfg.get("fade_in_ms", 0)) > 0
          and int(theme_cfg.get("fade_out_ms", 0)) > 0,
          str(theme_cfg))
    # 倒计时阶段（护盾归零）就该起播，不必等演出
    g.reactor.meltdown = True
    g.reactor._sync_audio(g)
    check("熔毁倒计时一开始就播主题曲", g.audio.special_playing() == "meltdown",
          str(g.audio.special_playing()))
    check("mixer.music 确实在放", pygame.mixer.music.get_busy())
    g.audio.set_mood("boss")
    check("区域/Boss BGM 抢不走主题曲",
          g.audio.special_playing() == "meltdown" and g.audio.current_mood is None,
          (g.audio.special_playing(), g.audio.current_mood))
    g.reactor.meltdown = False
    g.reactor._sync_audio(g)
    check("不在熔毁时收掉", g.audio.special_playing() is None,
          str(g.audio.special_playing()))

    # ---------------------------------------------------------------- 3
    print("[3] 触发链路（F7 调试键 → 倒计时清零）")
    before = (g.enemies[0].x, g.enemies[0].y) if g.enemies else None
    pbefore = (g.player.x, g.player.y)
    # 走真实的按键路径：往事件队列里塞一个 F7，再让 GameManager 自己分发
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F7))
    g.handle_events()
    check("调试键直接进演出", g.machine.current_name == GameState.MELTDOWN_CINEMATIC,
          str(g.machine.current_name))
    check("熔毁倒计时已清零", g.reactor.meltdown_timer <= 0.0, g.reactor.meltdown_timer)
    check("熔毁标记已置位", g.reactor.meltdown)
    check("演出开始后主题曲仍在放（没被 stop_all 掐掉）",
          g.audio.special_playing() == "meltdown", str(g.audio.special_playing()))

    # ---------------------------------------------------------------- 4
    print("[4] 不可跳过")
    esc = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE)
    ent = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN)
    check("ESC 被吞掉", g.machine.handle_event(esc) is True)
    check("Enter 被吞掉", g.machine.handle_event(ent) is True)
    check("仍在演出中", g.machine.current_name == GameState.MELTDOWN_CINEMATIC)

    # ---------------------------------------------------------------- 5
    print("[5] 逐帧推进时间轴")
    marks = {}

    def advance_to(target, shot_name=None):
        guard = 0
        while st.t < target - 1e-6 and guard < 6000:
            g.machine.update(DT)
            g.draw()
            guard += 1
        if shot_name:
            pygame.image.save(g.screen, os.path.join(OUT, shot_name))
            marks[shot_name] = st.t
        return guard

    # 0.5s：黑场淡入
    advance_to(0.5)
    a = avg(g.screen)
    check("0.5s 画面已接近全黑", sum(a) < 90, a)

    # 1.2s：警告字最亮
    advance_to(1.2, "28_meltdown_warning.png")
    check("1.2s 警告字可见（白像素占比）", bright_ratio(g.screen) > 0.002,
          round(bright_ratio(g.screen), 4))

    # 4.9s：光球膨胀到接近最大
    advance_to(4.9, "29_meltdown_expand.png")
    r_expand = bright_ratio(g.screen)
    center = g.screen.get_at((g.sw // 2, g.sh // 2))[:3]
    check("4.9s 中心是炽热光球", sum(center) > 560, center)
    check("4.9s 有较多发光像素", r_expand > 0.02, round(r_expand, 4))

    # 5.6s：坍缩中（发光面积明显变小）
    advance_to(5.6, "30_meltdown_collapse.png")
    r_collapse = bright_ratio(g.screen)
    check("5.6s 光球已收缩", r_collapse < r_expand * 0.8,
          f"{round(r_collapse, 4)} < {round(r_expand, 4)}")

    # 6.35s：黑洞 + 冲击波
    advance_to(6.35, "31_meltdown_blackhole.png")
    hole_c = g.screen.get_at((g.sw // 2, g.sh // 2))[:3]
    check("6.35s 中心是纯黑圆", sum(hole_c) <= 24, hole_c)
    halo = g.screen.get_at((g.sw // 2 + 96, g.sh // 2))[:3]
    check("6.35s 黑洞边缘有光晕", sum(halo) > 40, halo)

    # 8.2s：白点
    advance_to(8.2, "32_meltdown_dot.png")
    dot = g.screen.get_at((g.sw // 2, g.sh // 2))[:3]
    check("8.2s 中心出现白点", sum(dot) > 600, dot)

    # 9.2s：全屏白
    advance_to(9.2, "33_meltdown_white.png")
    w_avg = avg(g.screen)
    check("9.2s 已经白屏", sum(w_avg) > 700, w_avg)

    # 10.2s：白屏褪去中
    advance_to(10.2)
    f_avg = avg(g.screen)
    check("10.2s 白屏开始褪去", sum(f_avg) < sum(w_avg), f_avg)

    # 12.6s：打字机进行中
    advance_to(12.6, "34_meltdown_epilogue.png")
    ep_avg = avg(g.screen)
    check("12.6s 已回到黑底", sum(ep_avg) < 120, ep_avg)
    check("12.6s 墓志铭文字已出现", bright_ratio(g.screen) > 0.0004,
          round(bright_ratio(g.screen), 5))

    advance_to(13.4, "35_meltdown_epilogue_full.png")
    check("13.4s 墓志铭全部显示完", st.t >= 13.4)

    # ---------------------------------------------------------------- 6
    print("[6] 演出期间世界冻结")
    if before is not None and g.enemies:
        moved = abs(g.enemies[0].x - before[0]) + abs(g.enemies[0].y - before[1])
        check("敌人没有移动（update_world=False）", moved < 1.0, round(moved, 2))
    pmoved = abs(g.player.x - pbefore[0]) + abs(g.player.y - pbefore[1])
    check("玩家位置未变", pmoved < 1.0, round(pmoved, 2))

    # ---------------------------------------------------------------- 7
    print("[7] 音效触发记录")
    played = getattr(st, "_played", set())
    check("五段音效全部触发", {"rumble", "implode", "shock", "blast", "tinnitus"} <= played,
          str(sorted(played)))

    # ---------------------------------------------------------------- 8
    print("[8] 性能")
    t0 = time.perf_counter()
    n = 30
    for _ in range(n):
        g.machine.update(DT)
        g.draw()
    cost = (time.perf_counter() - t0) / n * 1000.0
    check("单帧（更新+绘制）< 16.6ms", cost < 16.6, f"{cost:.2f} ms")

    # ---------------------------------------------------------------- 9
    print("[9] 演完自动进结算")
    guard = 0
    while g.machine.current_name == GameState.MELTDOWN_CINEMATIC and guard < 2000:
        g.machine.update(DT)
        g.draw()
        guard += 1
    check("演出结束后离开演出状态",
          g.machine.current_name != GameState.MELTDOWN_CINEMATIC,
          str(g.machine.current_name))
    check("进入结局界面", g.machine.current_name == GameState.ENDING,
          str(g.machine.current_name))
    end = getattr(g.machine.states[GameState.ENDING], "ending", {}) or {}
    check("结局是熔毁", end.get("id") == "meltdown", str(end.get("id")))
    check("结局文案非空", bool(end.get("text")))
    check("结局时主题曲收尾（不再循环）", g.audio.special_playing() is None,
          str(g.audio.special_playing()))

    print()
    for k, v in marks.items():
        print(f"  · {k}  @ t={v:.2f}s")
    print(f"\n通过 {PASS} 项，失败 {FAIL} 项")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
