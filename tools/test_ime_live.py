"""输入法实测台：真窗口里打中文，屏幕上直接显示组字框 + 事件流水。

为什么单独做一个：自动化测试只能"模拟事件"，无法替你按下输入法。
这个工具把三条来源同时摊开给你看，任何一条断了都一眼能认出来：

    事件 TEXTEDITING : SDL 有没有把组字过程告诉你
    事件 TEXTINPUT   : 上屏那一刻有没有来
    IMM 轮询         : 直接问 Windows 要的合成串（SDL 不发事件时的兜底）

用法（必须真窗口，不要用 dummy 驱动）：
    .venv\\Scripts\\python.exe tools/test_ime_live.py
    切到中文输入法 → 打 "jiguan" → 屏幕上应立刻出现浅蓝组字框（带下划线）
    按空格选词 → 组字框消失、汉字进正文
    Esc 退出

自检模式（只验证脚本本身不崩，1 秒后自动退出）：
    python tools/test_ime_live.py --selftest
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
SELFTEST = "--selftest" in sys.argv or os.environ.get("WURAN_IME_SELFTEST") == "1"
if SELFTEST:
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.ui import ime_win  # noqa: E402
from src.ui.fonts import get_font  # noqa: E402
from src.ui.text_input import TextInput  # noqa: E402

W, H = 1100, 420


def main():
    pygame.init()
    screen = pygame.display.set_mode((W, H))
    pygame.display.set_caption("输入法实测台 · 打中文看组字框")
    clock = pygame.time.Clock()

    font = get_font(20)
    small = get_font(14)
    rect = pygame.Rect(60, H - 110, W - 120, 40)
    ti = TextInput(60, placeholder="在这里打中文…")
    ti.activate()

    counts = {"TEXTEDITING": 0, "TEXTINPUT": 0, "KEYDOWN": 0, "IMM": 0}
    last = ["（暂无事件）"]
    frames = 0
    t = 0.0

    while True:
        dt = clock.tick(60) / 1000.0
        t += dt
        frames += 1
        if SELFTEST and frames > 90:
            break

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                pygame.quit()
                return 0
            if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                pygame.quit()
                return 0
            if event.type == pygame.TEXTEDITING:
                counts["TEXTEDITING"] += 1
                last.insert(0, f"TEXTEDITING text={event.text!r} start={event.start}")
                print(f"[EV] TEXTEDITING text={event.text!r} start={event.start} "
                      f"length={getattr(event, 'length', '?')}")
            elif event.type == pygame.TEXTINPUT:
                counts["TEXTINPUT"] += 1
                last.insert(0, f"TEXTINPUT text={event.text!r}")
                print(f"[EV] TEXTINPUT  text={event.text!r}")
            elif event.type == pygame.KEYDOWN:
                counts["KEYDOWN"] += 1
                last.insert(0, f"KEYDOWN key={pig(event.key)} unicode={event.unicode!r}")
            del last[8:]
            ti.handle_event(event)

        # 组字串变化（IMM 通道）打一行，方便对照
        pre = ti.preedit
        if pre and pre != getattr(main, "_prev", ""):
            counts["IMM"] += 1
            print(f"[IMM] 组字串 = {pre!r} 光标={ti.preedit_caret} 来源={ti.ime_source}")
        main._prev = pre

        screen.fill((14, 17, 21))
        screen.blit(font.render("输入法实测台", True, (220, 236, 246)), (60, 40))
        info = [
            f"IMM 通道可用：{'是' if ime_win.available() else '否（只剩 SDL 事件通道）'}",
            f"TEXTEDITING {counts['TEXTEDITING']:>3} · TEXTINPUT {counts['TEXTINPUT']:>3}"
            f" · KEYDOWN {counts['KEYDOWN']:>3} · 组字 {counts['IMM']:>3}",
            f"当前组字串：{ti.preedit or '（空）'}   来源：{ti.ime_source or '-'}",
            f"已上屏：{ti.text or '（空）'}",
        ]
        y = 86
        for line in info:
            screen.blit(small.render(line, True, (168, 190, 206)), (60, y))
            y += 24

        screen.blit(small.render("最近事件：", True, (130, 152, 168)), (60, 190))
        y = 212
        for line in last[:6]:
            screen.blit(small.render(line, True, (150, 176, 196)), (76, y))
            y += 20

        ti.draw(screen, rect, font, True, tint=(120, 200, 240))
        ti.draw_caret(screen, rect, font, t)
        screen.blit(small.render("打字时下面应出现浅蓝组字框（带下划线与小光标）· Esc 退出",
                                 True, (120, 200, 236)), (60, H - 60))
        pygame.display.flip()

    pygame.quit()
    print("[selftest] OK")
    return 0


def pig(key):
    try:
        return pygame.key.name(key)
    except Exception:
        return str(key)


if __name__ == "__main__":
    sys.exit(main())
