import math

import pygame


class Drop:
    """敌人死亡后掉落的物品拾取物。"""

    def __init__(self, item_id, amount, x, y, color, name, category="material"):
        self.item_id = item_id
        self.amount = amount
        self.x = float(x)
        self.y = float(y)
        self.color = tuple(color)
        self.name = name
        self.category = category
        self.radius = 10
        self.bob = 0.0
        self.life = 0.0
        self.collected = False

    def update(self, dt):
        self.bob += dt * 4.0

    def draw(self, surface, ox, oy):
        sx, sy = int(self.x - ox), int(self.y - oy) + int(math.sin(self.bob) * 3)
        # 落地阴影
        shadow = pygame.Surface((22, 9), pygame.SRCALPHA)
        pygame.draw.ellipse(shadow, (0, 0, 0, 90), (0, 0, 22, 9))
        surface.blit(shadow, (sx - 11, int(self.y - oy) + 6))
        # 贴图（tool/generate_props.py 生成）；缺失时回退色块
        from src.ui import props
        sp = props.item_sprite(self.item_id, self.category)
        if sp is not None:
            surface.blit(sp, sp.get_rect(center=(sx, sy)))
        else:
            pygame.draw.circle(surface, self.color, (sx, sy), self.radius)
            pygame.draw.circle(surface, (20, 20, 25), (sx, sy), self.radius, 2)
        # 数量角标
        if self.amount > 1:
            font = _get_font(12)
            t = font.render(str(self.amount), True, (255, 255, 255))
            surface.blit(t, (sx + 6, sy + 4))


_FONT_CACHE = {}


def _get_font(size):
    if size not in _FONT_CACHE:
        from src.ui.fonts import get_font
        _FONT_CACHE[size] = get_font(size)
    return _FONT_CACHE[size]
