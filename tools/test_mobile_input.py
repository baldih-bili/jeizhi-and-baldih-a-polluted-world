"""触屏控制层测试：FINGER* → 摇杆轴 / 瞄准 / 开火 / 合成键鼠事件。"""
import os
import sys

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pygame
from src.core.game_manager import GameManager
from src.core.mobile_input import TouchControls

PASS = FAIL = 0


def check(cond, msg):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  OK  " + msg)
    else:
        FAIL += 1
        print("FAIL   " + msg)


def finger(kind, x, y, fid=1):
    return pygame.event.Event(kind, finger_id=fid, x=x, y=y, dx=0, dy=0)


def main():
    g = GameManager()
    t = g.touch
    check(t.enabled is False, "桌面默认不开启触屏（除非 force）")
    t.enabled = True

    sw, sh = g.sw, g.sh

    # 1. 摇杆：左下按下 + 左上/右拖
    pygame.event.post(finger(pygame.FINGERDOWN, 0.10, 0.80, 1))
    g.handle_events()
    check(t.stick_id == 1, "左半屏按下识别为虚拟摇杆")
    pygame.event.post(finger(pygame.FINGERMOTION, 0.10, 0.60, 1))
    g.handle_events()
    hx, hy = t.axis
    check(hy < -0.3, "上拖产生 up 轴（%s）" % (round(hy, 2),))
    pygame.event.post(finger(pygame.FINGERMOTION, 0.16, 0.80, 1))
    g.handle_events()
    hx, hy = t.axis
    check(hx > 0.3, "右拖产生 right 轴（%s）" % (round(hx, 2),))
    pygame.event.post(finger(pygame.FINGERUP, 0.16, 0.80, 1))
    g.handle_events()
    check(t.axis == (0.0, 0.0) and t.stick_id is None, "抬指清空摇杆轴")

    # 2. 右下火键：fire 为真，且 handle_events 结束时不被鼠标状态覆盖
    fx, fy = t.buttons["fire"]["pos"]
    pygame.event.post(finger(pygame.FINGERDOWN, fx / sw, fy / sh, 2))
    g.handle_events()
    check(t.fire is True and g.mouse_held is True, "火键按下 → mouse_held=True")
    pygame.event.post(finger(pygame.FINGERUP, fx / sw, fy / sh, 2))
    g.handle_events()
    check(t.fire is False and g.mouse_held is False, "火键松开 → 停止开火")

    # 3. 右半屏拖动：瞄准 + 合成鼠标点击（菜单可复用）
    pygame.event.clear()
    pygame.event.post(finger(pygame.FINGERDOWN, 0.80, 0.35, 3))
    g.handle_events()
    check(t.aim is not None and g.mouse_held is True, "右半屏按下 → 瞄准+开火")
    check(g.mouse_screen == t.aim, "mouse_screen 跟随触屏瞄准")
    click = [e for e in pygame.event.get()
             if e.type == pygame.MOUSEBUTTONDOWN and getattr(e, "touch", False)]
    check(len(click) == 1, "触屏点击合成为 MOUSEBUTTONDOWN")
    pygame.event.post(finger(pygame.FINGERMOTION, 0.82, 0.33, 3))
    g.handle_events()
    moves = [e for e in pygame.event.get() if e.type == pygame.MOUSEMOTION]
    check(len(moves) == 1 and t.aim[0] > 0.80 * sw, "触屏拖动更新瞄准并合成 MOUSEMOTION")
    pygame.event.post(finger(pygame.FINGERUP, 0.82, 0.33, 3))
    g.handle_events()
    ups = [e for e in pygame.event.get() if e.type == pygame.MOUSEBUTTONUP]
    check(len(ups) == 1 and t.fire is False, "抬指合成 MOUSEBUTTONUP 并停火")

    # 4. 功能按钮 → 合成 Keymap 键位事件
    rx, ry = t.buttons["reload"]["pos"]
    pygame.event.clear()
    pygame.event.post(finger(pygame.FINGERDOWN, rx / sw, ry / sh, 4))
    g.handle_events()
    keys = [e for e in pygame.event.get() if e.type == pygame.KEYDOWN]
    check(any(e.key in g.keys.codes("reload") for e in keys), "换弹按钮 → 配置化 KEYDOWN")
    pygame.event.post(finger(pygame.FINGERUP, rx / sw, ry / sh, 4))
    g.handle_events()

    wx, wy = t.buttons["weapon"]["pos"]
    pygame.event.clear()
    pygame.event.post(finger(pygame.FINGERDOWN, wx / sw, wy / sh, 5))
    g.handle_events()
    wheels = [e for e in pygame.event.get() if e.type == pygame.MOUSEWHEEL]
    check(len(wheels) == 1 and wheels[0].y > 0, "切枪按钮 → MOUSEWHEEL")

    px, py = t.buttons["pause"]["pos"]
    pygame.event.clear()
    pygame.event.post(finger(pygame.FINGERDOWN, px / sw, py / sh, 6))
    g.handle_events()
    keys = [e for e in pygame.event.get() if e.type == pygame.KEYDOWN]
    check(any(e.key in g.keys.codes("pause") for e in keys), "暂停按钮 → 配置化 KEYDOWN")

    # 5. 冲刺按钮按住/松开
    sx, sy = t.buttons["sprint"]["pos"]
    pygame.event.post(finger(pygame.FINGERDOWN, sx / sw, sy / sh, 7))
    g.handle_events()
    check(t.sprint is True, "冲刺按钮按住 → sprint=True")
    pygame.event.post(finger(pygame.FINGERUP, sx / sw, sy / sh, 7))
    g.handle_events()
    check(t.sprint is False, "冲刺按钮松开 → sprint=False")

    # 6. 输入合入 update_world（PLAYING）
    g.start_new_game(tutorial=False)
    t.enabled = True
    cx, cy = t.stick_center
    pygame.event.post(finger(pygame.FINGERDOWN, cx / sw, cy / sh, 8))
    g.handle_events()
    pygame.event.post(finger(pygame.FINGERMOTION, (cx - 70) / sw, cy / sh, 8))
    g.handle_events()
    before_x = g.player.x
    g.update_world(1 / 60)
    check(t.axis[0] < -0.3, "PLAYING 下摇杆轴有效")
    check(g.player.x <= before_x, "摇杆左推使玩家向左移动")
    t.release_all()

    # 7. release_all 清干净
    t._fire_ids.add(99)
    t._sprint_ids.add(99)
    t.axis = (1.0, 1.0)
    t.release_all()
    check(not t.fire and not t.sprint and t.axis == (0.0, 0.0), "release_all 清空全部按住状态")

    # 8. 绘制不崩溃（dummy 显示）
    t.enabled = True
    t.draw(g.screen, playing=True)
    check(True, "触屏 HUD 绘制无异常")

    print("\n触屏测试：%d 通过 / %d 失败" % (PASS, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
