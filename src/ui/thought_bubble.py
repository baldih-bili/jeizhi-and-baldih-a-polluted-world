# SPDX-License-Identifier: MIT
# 本文件为原创新增代码，许可见 LICENSE.MIT.txt；项目其余部分见 LICENSE / HBM_LICENSE。
"""《余影》式角色头顶引导气泡：思考泡 + 逐字显示，跟随角色。

画在世界视口 view 上（用玩家世界坐标 - ox/oy），会随视口一起放大，
像角色头顶冒出的自言自语。仅教学 act 步骤显示。
"""
from __future__ import annotations
import pygame
from src.ui.fonts import get_font

_FONT = None
_FONT_SMALL = None


def _fonts():
    global _FONT, _FONT_SMALL
    if _FONT is None:
        _FONT = get_font(15)
        _FONT_SMALL = get_font(11)
    return _FONT, _FONT_SMALL


def _wrap(text, max_chars):
    out, line = [], ""
    for ch in text:
        line += ch
        if len(line) >= max_chars:
            out.append(line)
            line = ""
    if line:
        out.append(line)
    return out


class ThoughtBubble:
    """管理气泡状态（逐字显示），每帧 draw。"""

    def __init__(self):
        self.current_key = None
        self.t = 0.0
        self.chars = 0

    def reset(self):
        self.current_key = None
        self.t = 0.0
        self.chars = 0

    def draw(self, view, cam_offset, player, hint, progress=(0, 1)):
        """在 view 上画气泡。cam_offset=(ox,oy)；player 用 .x/.y；hint=当前提示文本。"""
        if not hint:
            return
        font, small = _fonts()
        key = hint
        if key != self.current_key:
            self.current_key = key
            self.chars = 0
        self.chars = min(len(hint), self.chars + 1)  # 每帧多显示1字（typewriter）
        shown = hint[:self.chars]
        self.t += 0.016

        lines = _wrap(shown, 16)
        line_h = 20
        pad = 12
        w = max(80, max(font.size(ln)[0] for ln in lines) + pad * 2)
        h = len(lines) * line_h + pad * 2 + 16
        # 角色头顶（世界坐标 → 视口坐标），再往上偏移角色高度
        ox, oy = cam_offset
        px = int(player.x - ox)
        py = int(player.y - oy) - 44
        bx = px - w // 2
        by = py - h
        # 边界夹取（视口内）
        bx = max(4, min(view.get_width() - w - 4, bx))
        by = max(4, by)

        # 气泡底（圆角思考泡）
        bubble = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.ellipse(bubble, (248, 250, 240, 238), (0, 0, w, h - 8))
        pygame.draw.ellipse(bubble, (70, 96, 84, 255), (0, 0, w, h - 8), 2)
        # 小尾巴（指向角色）
        tail_x = max(10, min(w - 10, px - bx))
        pygame.draw.ellipse(bubble, (248, 250, 240, 238), (tail_x - 7, h - 18, 14, 12))
        pygame.draw.ellipse(bubble, (70, 96, 84, 255), (tail_x - 7, h - 18, 14, 12), 1)
        view.blit(bubble, (bx, by))

        yy = by + pad
        for ln in lines:
            img = font.render(ln, True, (32, 46, 40))
            view.blit(img, (bx + pad, yy))
            yy += line_h
        # 进度点（右下）
        done, need = progress
        if need:
            tag = small.render("%d/%d" % (min(int(done), int(need)), int(need)), True, (90, 120, 100))
            view.blit(tag, (bx + w - tag.get_width() - 8, by + h - 22))
