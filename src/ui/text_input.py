"""单行文本输入框（联机昵称 / 房间名 / 密码 / 聊天共用）。

**组字串（预编辑文字）有两条来源，同时用**：
1. `pygame.TEXTEDITING` —— SDL 的标准通道，但**不是所有中文输入法都发**；
2. `src.ui.ime_win` —— Windows 下直接问 IMM 要合成串（逐帧轮询）。
   上一版只接了通道 1，在"SDL 不发事件"的机器上组字期间屏幕全空，
   只有按空格上屏才"突然出现"一整段 —— 这就是"中文输入展示框不显示"的真因之一。

另一个真因是**横向溢出**：预编辑串画在"已上屏文字"右侧，
输入框宽 404px ≈ 24 个汉字就填满，之后的组字区被 `set_clip()` 整块裁掉。
现在改成：给组字串预留位置 → 已上屏文字自动向左滚动（尾部可见 + 前置省略号），
组字串永远完整落在框内；预编辑串本身超长时只显示尾部，并把完整内容弹在上方小框里。

其余两条通道：
3. `pygame.KEYDOWN.unicode` —— 有些环境根本不产生 TEXTINPUT（无窗口 / 测试），兜底用；
   一旦见过 TEXTINPUT 就关掉，避免同一个字符被插两次。

另外两个容易漏的点：
- `pygame.key.start_text_input()` 打开输入法，`stop_text_input()` 关闭；
- `pygame.key.set_text_input_rect(rect)` 告诉系统**候选窗该贴在哪**。
  不设的话候选窗可能出现在屏幕角落甚至窗口外，看起来就像"输入法坏了"。
"""

import pygame

from src.ui import ime_win

PAD_L = 10          # 文本左边距
PAD_R = 10
GAP = 2             # 已上屏文字与组字串之间的缝
ELL = "…"           # 溢出时的前置省略号


def _tail(text, font, max_w, ellipsis=False):
    """取 `text` 的尾部（从右往左累加宽度），装进 `max_w` 像素。"""
    if not text:
        return ""
    limit = max_w - (font.size(ELL)[0] if ellipsis else 0)
    if limit <= 0:
        return ELL if ellipsis else ""
    out, w = "", 0
    for ch in reversed(text):
        cw = font.size(ch)[0]
        if w + cw > limit:
            break
        out = ch + out
        w += cw
    if ellipsis and len(out) < len(text):
        out = ELL + out
    return out


class TextInput:
    def __init__(self, max_len=16, mask=False, placeholder=""):
        self.max_len = max_len
        self.mask = mask
        self.placeholder = placeholder
        self.text = ""
        self.active = False
        self._ime = False          # 见过 TEXTINPUT（说明系统在走输入法通道）
        self._caret = 0.0
        self.preedit = ""          # 输入法待上屏串
        self.preedit_caret = 0     # 待上屏串里的光标位置（字符下标）
        self._commit_ms = -1000    # 最近一次上屏时刻（防止"选词的回车"变成发送）
        self._rect = None
        self._imm_trust = False    # IMM 通道已证明能读到组字 → 以它为准
        self.ime_source = ""       # 诊断用：'imm' / 'event' / ''
        self._pre_trunc = False    # 组字串超长、只显示了尾部

    # ---------------------------------------------------------- 状态
    def clear(self):
        self.text = ""
        self.preedit = ""
        self.preedit_caret = 0
        self._caret = 0.0
        self.ime_source = ""

    def set_text(self, text):
        self.text = str(text or "")[: self.max_len]

    @property
    def value(self):
        return self.text.strip()

    def activate(self):
        self.active = True
        self.preedit = ""
        self.preedit_caret = 0
        self._rect = None                 # 重新激活后要再告诉系统一次候选窗位置
        try:
            pygame.key.start_text_input()
        except (pygame.error, AttributeError):
            pass

    def deactivate(self):
        self.active = False
        self.preedit = ""
        self.preedit_caret = 0
        self._rect = None
        self._imm_trust = False
        self.ime_source = ""
        try:
            pygame.key.stop_text_input()
        except (pygame.error, AttributeError):
            pass

    # ---------------------------------------------------------- 输入法组字串
    def poll_ime(self):
        """逐帧拉一次 IMM 组字串（SDL 不发 TEXTEDITING 时的唯一可靠来源）。

        规则：
        - 读到**非空**合成串 → 直接采用，并记住"IMM 通道可用"；
        - 读到空串：只有此前确实读到过组字（`_imm_trust`）才清空，
          否则不动 —— 避免 TSF 类输入法把事件通道刚设好的串误清掉。
        """
        if not self.active:
            return
        text, caret = ime_win.composition()
        if text is None:                  # 平台不支持 / 拿不到窗口
            return
        if text:
            self._imm_trust = True
            self.ime_source = "imm"
            self.preedit = text
            self.preedit_caret = caret
            self._ime = True
        elif self._imm_trust and self.preedit:
            self.preedit = ""
            self.preedit_caret = 0

    # ---------------------------------------------------------- 输入
    def handle_event(self, event):
        """返回 (是否消费, 是否按下回车)。"""
        if not self.active:
            return False, False
        if event.type == pygame.TEXTINPUT:
            self._ime = True
            self._commit_ms = pygame.time.get_ticks()
            self.preedit = ""                  # 上屏即结束组字
            self.preedit_caret = 0
            self._insert(event.text)
            return True, False
        if event.type == pygame.TEXTEDITING:
            # 待上屏区更新：text 为空表示组字结束（取消或已上屏）
            self._ime = True
            if self.ime_source != "imm":       # IMM 正在供数时不让事件反复覆盖
                self.preedit = str(getattr(event, "text", "") or "")
                self.preedit_caret = max(0, int(getattr(event, "start", 0) or 0))
                self.ime_source = "event"
            return True, False
        if event.type != pygame.KEYDOWN:
            return False, False
        if self.preedit:
            # 输入法组字期间，回车/空格/退格/Esc 都属于输入法（选词、删字母、取消组字）
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_BACKSPACE,
                             pygame.K_SPACE, pygame.K_ESCAPE):
                return True, False
        if event.key == pygame.K_BACKSPACE:
            self.text = self.text[:-1]
            return True, False
        if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            # 刚上屏的那一下回车通常是"选第一个候选"，不该顺手把消息发出去
            if pygame.time.get_ticks() - self._commit_ms < 60:
                return True, False
            return True, True
        if event.key in (pygame.K_TAB, pygame.K_UP, pygame.K_DOWN,
                         pygame.K_LEFT, pygame.K_RIGHT):
            return False, False
        if event.key == pygame.K_ESCAPE:
            return False, False                # 交给上层：关闭输入框 / 取消
        if not self._ime and event.unicode and event.unicode.isprintable():
            self._insert(event.unicode)
            return True, False
        return False, False

    def _insert(self, chunk):
        chunk = "".join(ch for ch in str(chunk) if ch.isprintable())
        room = self.max_len - len(self.text)
        if room <= 0 or not chunk:
            return
        self.text += chunk[:room]

    # ---------------------------------------------------------- 布局 / 绘制
    def _shown(self):
        return ("*" * len(self.text)) if self.mask else self.text

    def _layout(self, rect, font):
        """把「已上屏文字 + 组字串」排进输入框。

        返回 (可见已上屏文字, 可见组字串, 组字串是否被截断)。
        规则：组字串优先占位（最多 60% 宽）；剩下的宽度给已上屏文字，
        不够就从左边滚出去（尾部可见 + 前置省略号）—— 光标和正在打的字永远在框内。
        """
        avail = max(16, rect.w - PAD_L - PAD_R)
        shown = self._shown()
        pre = self.preedit if self.active else ""

        self._pre_trunc = False
        if pre:
            max_pre = max(24, int(avail * 0.60))
            if font.size(pre)[0] > max_pre:
                pre = _tail(pre, font, max_pre)
                self._pre_trunc = True

        pre_w = font.size(pre)[0] if pre else 0
        gap = GAP if pre else 0
        if shown:
            room = avail - gap - pre_w
            if font.size(shown)[0] > room:
                shown = _tail(shown, font, room, ellipsis=True)
        return shown, pre, self._pre_trunc

    def draw(self, surface, rect, font, focused, tint=(120, 220, 150)):
        self.poll_ime()                    # 组字串可能在事件通道之外，逐帧补上
        pygame.draw.rect(surface, (18, 22, 28), rect, border_radius=4)
        border = tint if focused else (58, 66, 76)
        pygame.draw.rect(surface, border, rect, 2 if focused else 1, border_radius=4)

        shown, pre, pre_trunc = self._layout(rect, font)
        x = rect.x + PAD_L
        y = rect.y + (rect.height - font.get_height()) // 2

        if shown:
            surface.blit(font.render(shown, True, (225, 235, 240)), (x, y))
        elif not pre:
            # 占位提示只在"既没上屏文字、也没在组字"时出现，否则会和组字框叠字
            surface.blit(font.render(self.placeholder, True, (95, 105, 118)), (x, y))

        if not pre:
            self._sync_input_rect(rect)
            return

        # —— 组字框：浅蓝小牌 + 下划线 + 组字光标（和已上屏文字一眼区分）——
        px = x + (font.size(shown)[0] if shown else 0) + GAP
        pre_w = font.size(pre)[0]
        h = font.get_height()
        clip = surface.get_clip()
        surface.set_clip(rect)
        chip = pygame.Rect(px - 4, y - 3, pre_w + 8, h + 6)
        pygame.draw.rect(surface, (24, 68, 98), chip, border_radius=4)
        pygame.draw.rect(surface, (128, 208, 248), chip, 2, border_radius=4)
        surface.blit(font.render(pre, True, (206, 244, 255)), (px, y))
        pygame.draw.line(surface, (150, 220, 255), (px, y + h - 1),
                         (px + pre_w, y + h - 1), 1)
        # 组字光标：位置要对齐被截断后的可见串
        drop = len(self.preedit) - len(pre)
        caret = max(0, min(len(pre), self.preedit_caret - drop))
        cx = px + font.size(pre[:caret])[0]
        pygame.draw.line(surface, (235, 250, 255), (cx, y),
                         (cx, y + h - 1), 2)
        surface.set_clip(clip)

        if pre_trunc:
            # 组字串太长、框里只放了尾部 → 完整内容弹在输入框上方的小框里
            self._draw_preedit_popup(surface, rect, font, pre_font_color=(206, 244, 255))
        self._sync_input_rect(rect)

    def _draw_preedit_popup(self, surface, rect, font, pre_font_color=(206, 244, 255)):
        text = self.preedit
        w = font.size(text)[0] + 20
        h = font.get_height() + 12
        box = pygame.Rect(0, 0, w, h)
        box.bottomleft = (rect.x, rect.y - 6)
        scr = surface.get_rect()
        box.x = max(4, min(box.x, scr.right - box.w - 4))
        if box.y < 4:
            box.y = 4
        pygame.draw.rect(surface, (18, 42, 58), box, border_radius=5)
        pygame.draw.rect(surface, (128, 208, 248), box, 2, border_radius=5)
        surface.blit(font.render(text, True, pre_font_color),
                     (box.x + 10, box.y + (h - font.get_height()) // 2))
        caret = max(0, min(len(text), self.preedit_caret))
        cx = box.x + 10 + font.size(text[:caret])[0]
        pygame.draw.line(surface, (235, 250, 255),
                         (cx, box.y + 5), (cx, box.bottom - 5), 2)

    def _sync_input_rect(self, rect):
        """把候选窗贴到输入框上（同一个 rect 不重复调用）。"""
        if not self.active:
            return
        if self._rect is not None and tuple(self._rect) == tuple(rect):
            return
        self._rect = pygame.Rect(rect)
        try:
            pygame.key.set_text_input_rect(self._rect)
        except (pygame.error, AttributeError):
            pass

    def draw_caret(self, surface, rect, font, t):
        """光标：只在聚焦、不掩码、没有待上屏串时闪（组字时光标在组字框里）。"""
        if not self.active or self.preedit:
            return
        if int(t * 2) % 2:
            return
        shown, _pre, _tr = self._layout(rect, font)
        w = font.size(shown)[0] if shown else 0
        x = rect.x + PAD_L + w + 1
        y = rect.y + (rect.height - font.get_height()) // 2
        pygame.draw.line(surface, (150, 230, 170), (x, y),
                         (x, y + font.get_height()), 1)
