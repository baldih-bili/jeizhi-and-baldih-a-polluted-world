"""调试控制台浮层（v7.3）：按 `/` 弹出文本框，输入指令即时生效。

权限（主控原话）：**单人可用；多人仅房主可用** —— 客户端按 `/` 会被拒绝。
指令一览（不区分大小写，参数多余忽略、缺失报用法）：

    /temp <int>   设置反应堆温度（°C）
    /wuxian       无限子弹开关（不耗弹、无需换弹；再次输入关闭）
    /dun <int>    设置护盾百分比（0~100）
    /tp           传送到反应堆控制室（站在长控制面板交互范围内）
    /lh           锁血无敌开关（再次输入关闭）
    /help         指令一览

设计：不换状态、不暂停世界（单人暂停无所谓，联机房主开着框也能继续看
反应堆快照）；输入框底部居中，上方保留最近几条执行结果（成功绿 / 失败红），
Esc 关闭。执行逻辑在 `GameManager.run_debug_command`，这里只管画。
"""

import pygame

from src.ui.fonts import get_font

PAD = 8
INPUT_H = 34
HIST_MAX = 7
OK = (150, 230, 180)
ERR = (245, 140, 120)
WARN = (250, 205, 120)


class DebugConsole:
    def __init__(self, screen_size):
        self.sw, self.sh = screen_size
        self.font = get_font(16)
        self.font_small = get_font(13)
        self.width = 480
        self.x = (self.sw - self.width) // 2
        self.input_h = INPUT_H
        self.history = []                  # [(text, color)]

    # ------------------------------------------------------------ 输出
    def print(self, text, color=OK):
        self.history.append((str(text), color))
        if len(self.history) > HIST_MAX:
            self.history.pop(0)

    def reset(self):
        self.history.clear()

    # ------------------------------------------------------------ 布局
    def _input_rect(self):
        return pygame.Rect(self.x, self.sh - 168, self.width, self.input_h)

    def _hist_rect(self, n):
        h = n * 22 + PAD * 2
        return pygame.Rect(self.x, self.sh - 168 - 8 - h, self.width, h)

    # ------------------------------------------------------------ 绘制
    def draw(self, surface, g, focused):
        if not getattr(g, "debug_open", False):
            return
        inp = self._input_rect()
        rows = self.history[-HIST_MAX:]
        # 结果区：贴在输入框上方，绝不重叠
        if rows:
            box = self._hist_rect(len(rows))
            panel = pygame.Surface((box.width, box.height), pygame.SRCALPHA)
            panel.fill((10, 14, 18, 208))
            pygame.draw.rect(panel, (70, 96, 84), panel.get_rect(), 1)
            surface.blit(panel, box.topleft)
            y = box.y + PAD
            for text, col in rows:
                surface.blit(self.font_small.render(text, True, col), (box.x + PAD, y))
                y += 22
        # 输入框
        pygame.draw.rect(surface, (14, 18, 22), inp, border_radius=4)
        pygame.draw.rect(surface, (110, 150, 128) if focused else (62, 74, 70),
                         inp, 1, border_radius=4)
        surface.blit(self.font_small.render("调试", True, (120, 200, 160)),
                     (inp.x + 10, inp.y + 9))
        g.debug_input.draw(surface, inp, self.font, focused, tint=(170, 240, 200))
        # 用法提示一行
        hint = "/temp <度> · /wuxian · /dun <0-100> · /tp · /lh · /help · Esc 关闭"
        surface.blit(self.font_small.render(hint, True, (110, 128, 124)),
                     (self.x, inp.y + inp.h + 6))
