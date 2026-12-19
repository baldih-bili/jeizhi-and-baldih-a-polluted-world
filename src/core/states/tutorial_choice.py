"""开局引导选择界面。

开始游戏时先问玩家：进不进训练模拟舱（引导关卡）。
- 选「进入引导关卡」→ start_new_game(tutorial=True, intro=True)
- 选「跳过引导 · 直接开工」→ start_new_game(tutorial=False, intro=True)
- Esc / 返回 → 回主菜单

暂停世界（update_world=False），全屏覆盖。键盘上下选择 + Enter 确认，
鼠标也可直接点选项。
"""

import pygame

from src.core.game_state import State, GameState
from src.ui.fonts import get_font


class TutorialChoiceState(State):
    update_world = False

    # 选项：(标题, 说明, 是否进引导)
    OPTIONS = [
        ("进入引导关卡", "训练模拟舱 · 熟悉操作与剧情，约 5 分钟", True),
        ("跳过引导 · 直接开工", "正式关卡 · 管道入口起步，适合老玩家", False),
    ]

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(38)
        self.font = get_font(22)
        self.font_small = get_font(15)
        self.font_desc = get_font(16)
        self.index = 0
        self.t = 0.0
        self._rects = []

    def on_enter(self, prev_state=None):
        self.t = 0.0
        self.index = 0
        self.game.audio.stop_music(400)
        self.game.audio.play("ui_confirm")

    def handle_event(self, event):
        if event.type == pygame.MOUSEMOTION:
            for i, r in enumerate(self._rects):
                if r.collidepoint(event.pos):
                    if i != self.index:
                        self.index = i
                        self.game.audio.play("ui_move")
                    break
            return True
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for i, r in enumerate(self._rects):
                if r.collidepoint(event.pos):
                    self.index = i
                    self._confirm()
                    return True
            return True
        if event.type != pygame.KEYDOWN:
            return False
        if event.key in (pygame.K_UP, pygame.K_w):
            self.index = (self.index - 1) % len(self.OPTIONS)
            self.game.audio.play("ui_move")
            return True
        if event.key in (pygame.K_DOWN, pygame.K_s):
            self.index = (self.index + 1) % len(self.OPTIONS)
            self.game.audio.play("ui_move")
            return True
        if event.key == pygame.K_ESCAPE:
            self.game.machine.change(GameState.MENU)
            return True
        if self.game.keys.match(event, "confirm") or event.key in (pygame.K_SPACE, pygame.K_RETURN):
            self._confirm()
            return True
        return True

    def _confirm(self):
        do_tutorial = self.OPTIONS[self.index][2]
        self.game.audio.play("ui_confirm")
        self.game.start_new_game(tutorial=do_tutorial, intro=True)

    def update(self, dt):
        self.t += dt

    def draw(self, surface):
        g = self.game
        sw, sh = g.sw, g.sh
        dim = pygame.Surface((sw, sh), pygame.SRCALPHA)
        dim.fill((0, 0, 0, 226))
        surface.blit(dim, (0, 0))

        cx = sw // 2
        title = self.font_title.render("RBMK 显示屏 · 临界值班", True, (220, 232, 240))
        surface.blit(title, title.get_rect(center=(cx, 118)))
        sub = self.font_small.render("开始前，请选择游戏模式", True, (126, 151, 168))
        surface.blit(sub, sub.get_rect(center=(cx, 162)))

        self._rects = []
        box_w, box_h, gap = 620, 84, 18
        top = 224
        for i, (name, desc, _do) in enumerate(self.OPTIONS):
            y = top + i * (box_h + gap)
            rect = pygame.Rect(cx - box_w // 2, y, box_w, box_h)
            self._rects.append(rect)
            selected = (i == self.index)
            border = (255, 176, 72) if selected else (28, 54, 72)
            fill = (24, 18, 12, 235) if selected else (11, 18, 25, 235)
            pygame.draw.rect(surface, fill, rect, border_radius=6)
            pygame.draw.rect(surface, border, rect, 2 if selected else 1, border_radius=6)
            if selected:
                pygame.draw.rect(surface, (255, 176, 72), (rect.left, rect.top, 5, rect.height))
            t = self.font.render(name, True, (250, 244, 230) if selected else (180, 200, 214))
            surface.blit(t, (rect.left + 26, rect.top + 14))
            d = self.font_desc.render(desc, True, (126, 151, 168))
            surface.blit(d, (rect.left + 26, rect.top + 48))

        hint = self.font_small.render(
            "↑↓ 选择   Enter 确认   Esc 返回主菜单", True, (126, 151, 168))
        surface.blit(hint, hint.get_rect(center=(cx, sh - 92)))
