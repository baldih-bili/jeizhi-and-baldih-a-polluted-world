"""教学说明卡 / 序章剧情：全屏覆盖，暂停世界（update_world=False），Enter 继续，Esc 跳过。"""

import math

import pygame

from src.core.game_state import State, GameState
from src.ui.fonts import get_font


def _wrap(text, width):
    out = []
    for raw in str(text).split("\n"):
        if not raw:
            out.append("")
            continue
        while len(raw) > width:
            out.append(raw[:width])
            raw = raw[width:]
        out.append(raw)
    return out or [""]


class TutorialCardState(State):
    update_world = False

    def __init__(self, game):
        super().__init__(game)
        self.font_title = get_font(30)
        self.font = get_font(17)
        self.font_small = get_font(14)
        self.t = 0.0

    def on_enter(self, prev_state=None):
        self.t = 0.0
        self.game.audio.play("ui_confirm")

    def handle_event(self, event):
        if event.type != pygame.KEYDOWN:
            return False
        g = self.game
        if event.key == pygame.K_ESCAPE:
            g.skip_tutorial()
            return True
        if g.keys.match(event, "confirm") or event.key == pygame.K_SPACE:
            g.advance_tutorial_card()
            return True
        return True

    def update(self, dt):
        self.t += dt

    def draw(self, surface):
        g = self.game
        s = g.tutorial.step
        if s is None:
            return
        dim = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        dim.fill((0, 0, 0, 216))
        surface.blit(dim, (0, 0))

        w = min(780, g.sw - 100)
        h = min(470, g.sh - 100)
        card = pygame.Rect((g.sw - w) // 2, (g.sh - h) // 2, w, h)

        pygame.draw.rect(surface, (6, 8, 12), card.move(0, 8), border_radius=14)
        pygame.draw.rect(surface, (22, 26, 32), card, border_radius=14)
        pygame.draw.rect(surface, (104, 138, 160), card, 2, border_radius=14)
        pygame.draw.rect(surface, (40, 50, 60), card.inflate(-16, -16), 1, border_radius=10)

        idx, total = g.tutorial.progress()
        tag = self.font_small.render("预演记录", True, (120, 190, 160))
        surface.blit(tag, (card.x + 42, card.y + 24))
        page = self.font_small.render(f"{idx + 1} / {total}", True, (120, 132, 146))
        surface.blit(page, (card.right - 42 - page.get_width(), card.y + 24))

        title = self.font_title.render(s.get("title", ""), True, (156, 232, 184))
        surface.blit(title, (card.x + 42, card.y + 50))
        pygame.draw.line(surface, (64, 96, 112),
                         (card.x + 42, card.y + 96), (card.right - 42, card.y + 96), 1)

        y = card.y + 118
        for line in _wrap(s.get("body", ""), 40):
            if not line:
                y += 16
                continue
            txt = self.font.render(line, True, (206, 216, 228))
            surface.blit(txt, (card.x + 42, y))
            y += 27

        hint = self.font_small.render("[Enter / 空格] 继续        [Esc] 跳过教学",
                                      True, (150, 164, 178))
        surface.blit(hint, (card.x + 42, card.bottom - 40))

        alpha = int(90 + 120 * (0.5 + 0.5 * math.sin(self.t * 3.0)))
        dot = pygame.Surface((12, 12), pygame.SRCALPHA)
        pygame.draw.circle(dot, (150, 230, 180, alpha), (6, 6), 5)
        surface.blit(dot, (card.right - 58, card.bottom - 45))
