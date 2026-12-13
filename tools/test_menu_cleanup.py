"""回主菜单清理自测：熔毁红屏 / 循环警报 / 熔毁主题曲必须一起收掉。

背景：整屏闪光、受击红框、过渡黑幕的计时器只在 `update_world()` 里衰减，
循环警报与剧情专用曲由反应堆 `_sync_audio()` 每帧维护——主菜单不推进世界，
所以离开对局时必须显式清理，否则红光与警报会一直留在主菜单上。

用法：
    .venv\\Scripts\\python.exe tools/test_menu_cleanup.py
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


def is_reddish(px):
    r, g, b = px[:3]
    return r > g + 20 and r > b + 20


def test_flash_cleared():
    print("\n[1] 熔毁红光：回主菜单后不再叠在画面上")
    g = GameManager()
    g.start_new_game(tutorial=False)
    g.on_shield_broken()            # 护盾破裂 → 红光闪光 0.42s
    check("闪光已触发", g._flash_t > 0 and tuple(g._flash_col) == (255, 96, 66),
          f"{g._flash_t} / {g._flash_col}")
    # 只推进一帧：模拟「红光还没衰减完就退回主菜单」
    g.update_world(1 / 60)
    check("世界里仍在衰减", g._flash_t > 0, g._flash_t)
    g.machine.change(GameState.MENU)
    g.draw()
    check("回菜单后闪光计时清零", g._flash_t == 0.0, g._flash_t)
    check("闪光颜色被丢弃", g._flash_col is None, g._flash_col)
    center = g.screen.get_at((g.sw // 2, g.sh // 2))
    check("主菜单画面不再偏红", not is_reddish(center), tuple(center)[:3])
    edge = g.screen.get_at((g.sw // 2, 40))
    check("屏幕边缘也不再偏红", not is_reddish(edge), tuple(edge)[:3])
    # 连画 120 帧也不该「回魂」
    for _ in range(120):
        g.draw()
    check("连续绘制后仍无红光", g._flash_t == 0.0 and not is_reddish(
        g.screen.get_at((g.sw // 2, g.sh // 2))), g._flash_t)


def test_alarms_and_music():
    print("\n[2] 循环警报与熔毁主题曲：回主菜单后停止")
    g = GameManager()
    g.start_new_game(tutorial=False)
    g.audio.set_meltdown_alarm(True)
    g.audio.set_special_music("meltdown", True)
    check("熔毁警报在响", g.audio.meltdown_alarm_playing)
    check("熔毁主题曲在播", g.audio.special_playing() == "meltdown",
          g.audio.special_playing())

    g.machine.change(GameState.MENU)
    check("熔毁警报已停", not g.audio.meltdown_alarm_playing)
    check("护盾警报已停", not g.audio.shield_alarm_playing)
    check("过热警报已停", not g.audio.overheat_playing)
    check("普通警报已停", not g.audio.alarm_playing)
    check("嗡鸣已停", not g.audio.hum_playing)
    check("剧情专用曲已释放", g.audio.special_playing() is None,
          g.audio.special_playing())
    # 主题曲走的是 mixer.music 的淡出通道，给它一点真实时间
    for _ in range(40):
        if not pygame.mixer.music.get_busy():
            break
        time.sleep(0.05)
    check("BGM 通道已安静", not pygame.mixer.music.get_busy())


def test_other_effects():
    print("\n[3] 受击红框 / 警报计时 / 过渡黑幕 / 震屏 一并复位")
    g = GameManager()
    g.start_new_game(tutorial=False)
    g.hurt_flash = 0.8
    g.alarm_timer = 5.0
    g._fade_alpha = 0.7
    g._fade_phase = "out"
    g._fade_t = 0.2
    g.shake_screen(20.0, 1.5, 40.0)
    g.queue_sfx("ui_confirm", 3.0)
    g.machine.change(GameState.MENU)
    check("受击红框清零", g.hurt_flash == 0.0, g.hurt_flash)
    check("警报计时清零", g.alarm_timer == 0.0, g.alarm_timer)
    check("过渡黑幕复位", g._fade_alpha == 0.0 and g._fade_phase is None,
          f"{g._fade_alpha} / {g._fade_phase}")
    check("震屏复位", getattr(g.shaker, "left", 0) == 0.0, getattr(g.shaker, "left", None))
    check("延迟音效队列清空", not g._sfx_queue, g._sfx_queue)


def test_from_ending():
    print("\n[4] 熔毁演出 → 结局 → 回主菜单（真实链路）")
    g = GameManager()
    g.start_new_game(tutorial=False)
    g.debug_meltdown()
    g.audio.set_meltdown_alarm(True)
    for _ in range(900):
        g.machine.update(1 / 60)
        if g.machine.current_name != GameState.MELTDOWN_CINEMATIC:
            break
    check("演出结束进入结局", g.machine.current_name == GameState.ENDING,
          g.machine.current_name)
    g.machine.change(GameState.MENU)     # 结局界面按 Esc
    g.draw()
    check("结局回菜单后无红光", g._flash_t == 0.0 and not is_reddish(
        g.screen.get_at((g.sw // 2, g.sh // 2))), g._flash_t)
    check("结局回菜单后警报静音",
          not (g.audio.meltdown_alarm_playing or g.audio.shield_alarm_playing
               or g.audio.overheat_playing))
    check("结局回菜单后专用曲释放", g.audio.special_playing() is None,
          g.audio.special_playing())


def test_lan_path():
    print("\n[5] 联机：受击红框不会留在主菜单")
    g = GameManager()
    g.start_new_game(tutorial=False)
    g.lan.in_game = True           # 模拟联机对局中
    g.hurt_flash = 0.9
    g.machine.change(GameState.MENU)
    check("联机回菜单红框清零", g.hurt_flash == 0.0, g.hurt_flash)
    g.draw()
    for xy in ((8, g.sh // 2), (g.sw - 8, g.sh // 2), (g.sw // 2, 6)):
        check(f"边缘 {xy} 不偏红", not is_reddish(g.screen.get_at(xy)),
              tuple(g.screen.get_at(xy))[:3])
    g.lan.in_game = False


def test_no_false_positive():
    print("\n[6] 对局里的闪光照常工作（不误清）")
    g = GameManager()
    g.start_new_game(tutorial=False)
    g.machine.change(GameState.PLAYING)
    g.flash_screen((255, 96, 66), 0.42, 62)
    g.update_world(1 / 60)
    check("对局中闪光仍保留", g._flash_t > 0, g._flash_t)
    g.draw()
    check("绘制后仍继续衰减（未被误清）", g._flash_t > 0, g._flash_t)


def main():
    test_flash_cleared()
    test_alarms_and_music()
    test_other_effects()
    test_from_ending()
    test_lan_path()
    test_no_false_positive()
    print(f"\n结果: {len(PASS)} 项通过, {len(FAIL)} 项失败")
    if FAIL:
        for f in FAIL:
            print("  FAIL:", f)
        sys.exit(1)


if __name__ == "__main__":
    main()
