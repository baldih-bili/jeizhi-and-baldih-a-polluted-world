import math

import pygame


class NPC:
    """可对话 NPC。"""

    def __init__(self, data, x, y):
        self.id = data["id"]
        self.name = data.get("name", "NPC")
        self.color = tuple(data.get("color", [180, 220, 180]))
        self.role = data.get("role", "")
        self.x = float(x)
        self.y = float(y)
        self.radius = 14
        self.talked = False
        self.bob = 0.0

    def update(self, dt):
        self.bob += dt * 2.0

    def draw(self, surface, ox, oy, player=None):
        sx, sy = int(self.x - ox), int(self.y - oy)
        bob = int(math.sin(self.bob) * 1.5)
        # 落地阴影
        shadow = pygame.Surface((26, 10), pygame.SRCALPHA)
        pygame.draw.ellipse(shadow, (0, 0, 0, 95), (0, 0, 26, 10))
        surface.blit(shadow, (sx - 13, sy + 4))
        # 立绘贴图（脚底对齐到 NPC 坐标）
        from src.ui import props
        sp = props.npc_sprite(self.id)
        if sp is not None:
            surface.blit(sp, sp.get_rect(midbottom=(sx, sy + 12 + bob)))
        else:
            pygame.draw.circle(surface, self.color, (sx, sy), self.radius)
            pygame.draw.circle(surface, (20, 25, 30), (sx, sy), self.radius, 2)
        # 对话标记
        pygame.draw.circle(surface, (255, 240, 150), (sx + 12, sy - 30), 4)
        pygame.draw.circle(surface, (60, 50, 20), (sx + 12, sy - 30), 4, 1)
        f = _font()
        t = f.render(self.name, True, (232, 238, 246))
        rect = t.get_rect(center=(sx, sy - 42))
        bg = pygame.Surface((rect.width + 8, rect.height + 2), pygame.SRCALPHA)
        bg.fill((8, 10, 14, 170))
        surface.blit(bg, (rect.x - 4, rect.y - 1))
        surface.blit(t, rect)


_F = {}


def _font():
    if 12 not in _F:
        from src.ui.fonts import get_font
        _F[12] = get_font(12)
    return _F[12]
