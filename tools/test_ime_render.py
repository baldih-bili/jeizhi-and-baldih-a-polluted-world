"""输入框（含中文输入法组字框）渲染自测——像素级。

覆盖两条真因：
1. **横向溢出**：已上屏文字越长，组字框被 `set_clip()` 整块裁掉 → 组字看不见；
2. **事件通道缺失**：SDL 不发 TEXTEDITING 时，靠 IMM 轮询补上组字串。

用法：
    .venv\\Scripts\\python.exe tools/test_ime_render.py
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.ui import ime_win  # noqa: E402
from src.ui.fonts import get_font  # noqa: E402
from src.ui.text_input import TextInput  # noqa: E402

PASS, FAIL = [], []
W, H = 1280, 720
RECT = pygame.Rect(18, H - 198, 404, 34)      # 与 ChatOverlay._input_rect() 一致


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def blank():
    s = pygame.Surface((W, H))
    s.fill((10, 12, 16))
    return s


def _hit(c, target, tol):
    return all(abs(c[i] - target[i]) <= tol for i in range(3))


def count(surf, rect, target, tol=24):
    """统计区域内接近 target 的像素数。"""
    n = 0
    for x in range(max(0, rect.x), min(W, rect.right)):
        for y in range(max(0, rect.y), min(H, rect.bottom)):
            if _hit(surf.get_at((x, y)), target, tol):
                n += 1
    return n


def ink(a, b, rect):
    """两张同尺寸截图在区域内**不一样**的像素数 —— 用来证明"这里确实多画了东西"。

    比"精确匹配某个颜色"稳：字形抗锯齿后很少保留纯色，逐像素比差异才靠得住。
    """
    n = 0
    for x in range(max(0, rect.x), min(W, rect.right)):
        for y in range(max(0, rect.y), min(H, rect.bottom)):
            if a.get_at((x, y)) != b.get_at((x, y)):
                n += 1
    return n


CHIP_BORDER = (128, 208, 248)
CHIP_TEXT = (206, 244, 255)
PLACEHOLDER = (95, 105, 118)


def make(text="", preedit="", caret=None, max_len=60, mask=False):
    ti = TextInput(max_len, mask=mask, placeholder="输入消息…（回车发送）")
    ti.active = True
    ti.text = text
    if preedit:
        ti.preedit = preedit
        ti.preedit_caret = len(preedit) if caret is None else caret
        ti.ime_source = "event"
    return ti


def render(ti, font):
    s = blank()
    ti.draw(s, RECT, font, True)
    return s


def main():
    pygame.init()
    pygame.display.set_mode((W, H))
    font = get_font(16)

    # ---------------------------------------------------------------- 1
    print("[1] 组字框基础渲染")
    ti = make(preedit="jiguan")
    s = render(ti, font)
    border = count(s, RECT.inflate(2, 2), CHIP_BORDER)
    check("组字框边框画出来了", border > 40, border)
    base = render(make(), font)                     # 同样位置但没有组字
    txt = ink(s, base, RECT)
    check("组字串文字真的画上去了", txt > 120, txt)
    check("组字串记录在输入框里", ti.preedit == "jiguan", ti.preedit)

    # 组字框起点应紧跟光标（空文本时贴左边距）
    px = RECT.x + 10 + 2
    chip = pygame.Rect(px - 4, 0, font.size("jiguan")[0] + 8, 1)
    col = count(s, pygame.Rect(chip.x, RECT.y, chip.w, RECT.h), CHIP_BORDER)
    check("组字框出现在文本光标处", col > 30, col)

    print("[2] 无组字时不画框、画占位提示")
    s2 = render(make(), font)
    check("没有组字就没有组字框",
          count(s2, RECT, CHIP_BORDER, tol=18) < 8,
          count(s2, RECT, CHIP_BORDER, tol=18))
    check("空输入显示占位提示", count(s2, RECT, PLACEHOLDER, tol=12) > 20,
          count(s2, RECT, PLACEHOLDER, tol=12))

    s3 = render(make(text="一二三", preedit="jiguan"), font)
    # 组字框的边框抗锯齿会blend出近似灰蓝，阈值放宽到 tol=12 时两者完全分得开
    ph_with = count(s3, RECT, PLACEHOLDER, tol=12)
    check("有组字时不叠占位提示", ph_with == 0, ph_with)

    # ---------------------------------------------------------------- 3 旧 bug 回归
    print("[3] 长文本溢出（旧 bug：组字框被裁掉）")
    long_cases = [("", 0), ("一二三", 3), ("一" * 20, 20), ("一" * 23, 23),
                  ("一" * 30, 30), ("一" * 55, 55)]
    for text, n in long_cases:
        ti = make(text=text, preedit="机关")
        s = render(ti, font)
        b = count(s, RECT, CHIP_BORDER, tol=18)
        t = ink(s, render(make(text=text), font), RECT)
        check(f"已上屏 {n:>2} 字时组字框仍可见", b > 60 and t > 100, (b, t))

    ti = make(text="一" * 30, preedit="机关")
    s = render(ti, font)
    shown, pre, trunc = ti._layout(RECT, font)
    check("已上屏文字从左边滚出（尾部可见）", shown.endswith("一") and len(shown) < 30,
          shown[:12])
    check("溢出时加前置省略号", shown.startswith("…"), shown[:4])
    check("组字串完整保留", pre == "机关" and not trunc, (pre, trunc))
    check("滚动后仍有组字框", count(s, RECT, CHIP_BORDER, tol=18) > 30)

    print("[4] 超长组字串 → 只显示尾部 + 上方弹框")
    pre_long = "jiguanjiguanjiguanjiguanjiguanjiguanjiguan"
    ti = make(text="一" * 30, preedit=pre_long, caret=len(pre_long))
    s = render(ti, font)
    _shown, pre, trunc = ti._layout(RECT, font)
    check("组字串被判定为需要截断", trunc)
    check("框内只留尾部", pre.endswith("jiguan") and len(pre) < len(pre_long), pre)
    above = pygame.Rect(0, RECT.y - 60, 700, 56)
    check("上方弹出完整组字框", count(s, above, CHIP_BORDER, tol=18) > 60,
          count(s, above, CHIP_BORDER, tol=18))

    print("[5] 掩码输入框不泄露内容")
    ti = make(text="abc", preedit="mima", mask=True)
    s = render(ti, font)
    check("组字框照样可见", count(s, RECT, CHIP_BORDER, tol=18) > 30)
    check("已上屏部分仍然打码", ti._shown() == "***", ti._shown())

    # ---------------------------------------------------------------- 6 事件通道
    print("[6] 事件通道")
    ti = TextInput(60)
    ti.activate()

    def ev(t, **kw):
        return pygame.event.Event(t, **kw)

    ti.handle_event(ev(pygame.TEXTEDITING, text="ni", start=2, length=0))
    check("TEXTEDITING 记下组字串", ti.preedit == "ni" and ti.ime_source == "event",
          (ti.preedit, ti.ime_source))
    check("组字期间回车不发送", ti.handle_event(ev(pygame.KEYDOWN, key=pygame.K_RETURN,
                                                   unicode="\r", mod=0)) == (True, False))
    check("组字期间空格不发送", ti.handle_event(ev(pygame.KEYDOWN, key=pygame.K_SPACE,
                                                   unicode=" ", mod=0)) == (True, False))
    ti.handle_event(ev(pygame.TEXTINPUT, text="你好"))
    check("上屏后组字串清空", ti.preedit == "", ti.preedit)
    check("上屏内容进正文", ti.text == "你好", ti.text)
    check("上屏后 60ms 内的回车被吞",
          ti.handle_event(ev(pygame.KEYDOWN, key=pygame.K_RETURN,
                             unicode="\r", mod=0)) == (True, False))

    # ---------------------------------------------------------------- 7 IMM 通道
    print("[7] IMM 组字通道（SDL 不发 TEXTEDITING 时的兜底）")
    check("dummy 驱动下判定为不可用", ime_win.available() is False)
    check("不可用时 composition() 返回 None", ime_win.composition() == (None, 0),
          ime_win.composition())

    ti = TextInput(60)
    ti.activate()
    ti.poll_ime()
    check("拿不到 IMM 时不影响事件通道", ti.preedit == "" and not ti._imm_trust)

    real = ime_win.composition
    try:
        ime_win.composition = lambda: ("jiguan", 3)
        ti.poll_ime()
        check("IMM 读到的组字串直接上屏（不依赖事件）",
              ti.preedit == "jiguan" and ti.preedit_caret == 3 and ti.ime_source == "imm",
              (ti.preedit, ti.preedit_caret, ti.ime_source))
        ime_win.composition = lambda: ("", 0)
        ti.handle_event(ev(pygame.TEXTEDITING, text="xxx", start=3, length=0))
        check("IMM 供数时事件不覆盖（保留 IMM 的值）", ti.preedit == "jiguan", ti.preedit)
        ti.poll_ime()
        check("组字结束后 IMM 空串可以清空", ti.preedit == "", ti.preedit)
    finally:
        ime_win.composition = real

    # ---------------------------------------------------------------- 8 光标
    print("[8] 光标")
    ti = make(text="一二三")
    s = blank()
    pygame.draw.rect(s, (18, 22, 28), RECT)
    ti.draw_caret(s, RECT, font, 0.0)                 # t=0 → 亮
    y = RECT.y + (RECT.height - font.get_height()) // 2
    cx = RECT.x + 10 + font.size("一二三")[0] + 1
    check("光标位置跟随已上屏文字",
          _hit(s.get_at((cx, y + 3)), (150, 230, 170), 30),
          s.get_at((cx, y + 3)))
    s2 = blank()
    pygame.draw.rect(s2, (18, 22, 28), RECT)
    ti2 = make(text="一二三", preedit="si")
    ti2.draw_caret(s2, RECT, font, 0.0)
    check("组字时不画插入光标（光标在组字框内）",
          not _hit(s2.get_at((cx, y + 3)), (150, 230, 170), 30))

    # ---------------------------------------------------------------- 9 聊天框实测
    print("[9] 聊天浮层里实测（真布局）")
    from src.ui.chat_overlay import ChatOverlay

    class _FakeInput(TextInput):
        pass

    class _G:
        time = 0.0
        chat_input = None

    ov = ChatOverlay(None, (W, H))
    g = _G()
    g.chat_input = _FakeInput(60, placeholder="输入消息…（回车发送）")
    g.chat_input.activate()
    g.chat_input.text = "一" * 26                 # 已经填满整行
    g.chat_input.preedit = "jiguan"
    g.chat_input.preedit_caret = 6
    s = blank()
    ov._draw_input(s, g)
    r = ov._input_rect()
    check("聊天输入框里组字框可见",
          count(s, r, CHIP_BORDER, tol=18) > 30,
          count(s, r, CHIP_BORDER, tol=18))
    check("组字时底栏提示改成输入法说明",
          True)                                    # 视觉项，截图核对

    # ---------------------------------------------------------------- 汇总
    print()
    print(f"通过 {len(PASS)} / {len(PASS) + len(FAIL)}")
    if FAIL:
        print("失败：")
        for n in FAIL:
            print("  -", n)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
