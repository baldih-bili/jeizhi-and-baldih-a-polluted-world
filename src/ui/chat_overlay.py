"""联机聊天浮层：左侧消息列表 + 底部输入框。

设计要求（主控原话）：**文字要清晰显眼、便于阅读**。
所以这里刻意不跟 HUD 抢地方：

- 整块消息区贴左边缘，深色底板 + 1px 描边，标题行写「队伍频道」；
- 正文 16px 近白色，昵称用该玩家的专属色，长句按像素宽度折行、续行缩进；
- 超过 `hold` 秒开始淡出（对话打开时不淡出），不会一直糊在屏幕上；
- 输入框固定在最下面，和消息区之间留 8px，绝不重叠。
"""

import pygame

from src.ui.fonts import get_font

PAD = 8
LINE_H = 20
WIDTH = 404
TEXT_COL = (238, 244, 250)


class ChatOverlay:
    def __init__(self, config, screen_size):
        self.sw, self.sh = screen_size
        self.font = get_font(16)
        self.font_small = get_font(13)
        self.font_hint = get_font(14)
        self.width = min(WIDTH, max(280, self.sw - 120))
        self.x = 18
        self.input_h = 34

    # ---------------------------------------------------------- 布局
    def _input_rect(self):
        return pygame.Rect(self.x, self.sh - 198, self.width, self.input_h)

    def _wrap(self, text, first_w, next_w):
        """按像素宽度折行：中文逐字、英文按空格，够简单且不会溢出。"""
        out, cur, w, limit = [], "", 0, first_w
        for ch in text:
            cw = self.font.size(ch)[0]
            if w + cw > limit and cur:
                out.append(cur)
                cur, w, limit = "", 0, next_w
            cur += ch
            w += cw
        if cur:
            out.append(cur)
        return out or [""]

    def _rows(self, msgs, max_lines):
        avail = self.width - PAD * 2
        rows = []
        for m, alpha in msgs:
            prefix = f"{m['name']} "
            pw = self.font.size(prefix)[0]
            for i, chunk in enumerate(self._wrap(m["text"], avail - pw, avail - 12)):
                rows.append({"prefix": prefix if i == 0 else "",
                             "indent": 0 if i == 0 else 12,
                             "text": chunk, "name_col": m["color"], "alpha": alpha})
        if len(rows) > max_lines:
            rows = rows[-max_lines:]
        return rows

    # ---------------------------------------------------------- 绘制
    def draw(self, surface, game, chat_open):
        log = game.lan.chat_log
        rows = self._rows(log.visible(game.time, hold_all=chat_open), log.max_lines)
        self._draw_rows(surface, rows)
        if chat_open:
            self._draw_input(surface, game)

    def _draw_rows(self, surface, rows):
        if not rows:
            return
        h = len(rows) * LINE_H + PAD * 2 + 18
        bottom = self.sh - 206
        panel = pygame.Rect(self.x, bottom - h, self.width, h)
        if panel.y < 120:                    # 太高会顶到盖格计数器，往下让
            panel.y = 128
        top_a = max(r["alpha"] for r in rows)
        layer = pygame.Surface(panel.size, pygame.SRCALPHA)
        pygame.draw.rect(layer, (8, 12, 17, int(200 * top_a / 255)),
                         layer.get_rect(), border_radius=7)
        pygame.draw.rect(layer, (84, 104, 122, int(180 * top_a / 255)),
                         layer.get_rect(), 1, border_radius=7)
        surface.blit(layer, panel.topleft)

        head = self.font_small.render("队伍频道", True, (128, 156, 176))
        head.set_alpha(top_a)
        surface.blit(head, (panel.x + PAD, panel.y + 5))

        y = panel.y + 20
        for r in rows:
            x = panel.x + PAD + r["indent"]
            if r["prefix"]:
                img = self.font.render(r["prefix"], True, r["name_col"])
                img.set_alpha(r["alpha"])
                surface.blit(img, (x, y))
                x += img.get_width()
            img = self.font.render(r["text"], True, TEXT_COL)
            img.set_alpha(r["alpha"])
            surface.blit(img, (x, y))
            y += LINE_H

    def _draw_input(self, surface, game):
        rect = self._input_rect()
        # 输入框底衬：比消息区更实一点，正在打字时一眼能看到
        layer = pygame.Surface(rect.inflate(8, 8).size, pygame.SRCALPHA)
        pygame.draw.rect(layer, (6, 10, 14, 215), layer.get_rect(), border_radius=7)
        surface.blit(layer, rect.inflate(8, 8).topleft)
        ti = game.chat_input
        ti.draw(surface, rect, self.font, True, tint=(120, 200, 240))
        ti.draw_caret(surface, rect, self.font, game.time)
        if ti.preedit:
            # 组字中：提示当下按键归输入法，避免玩家以为 Enter 能发送
            text = "输入法组字中 · 空格/数字选词 · 上屏后再按 Enter 发送"
            col = (150, 214, 246)
        else:
            text = (f"聊天 · Enter 发送 · Esc 取消 · "
                    f"{len(ti.text)}/{ti.max_len}")
            col = (150, 176, 196)
        hint = self.font_hint.render(text, True, col)
        surface.blit(hint, (rect.x + 2, rect.bottom + 6))
