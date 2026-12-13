"""世界层短生命周期特效：墙上弹孔 / 暴击浮动数字 / 枪口焰。

这三样都跟"一次开火"强绑定，但生命周期从 0.07 秒到 1.6 秒不等，
放在粒子系统里会被当成同一类东西；单独拎出来更方便各自调参。

全部尺寸参数来自 `data/gunfeel.json`（枪口焰、弹孔）与调用方传入的数值。
"""

import math
import random

import pygame


class _Hole:
    __slots__ = ("x", "y", "life", "max_life", "size", "seed")

    def __init__(self, x, y, life, size):
        self.x, self.y = x, y
        self.life = self.max_life = life
        self.size = size
        self.seed = random.random() * 100.0


class _Text:
    __slots__ = ("x", "y", "text", "color", "life", "max_life", "size", "vy")

    def __init__(self, x, y, text, color, life, size):
        self.x, self.y = x, y
        self.text = text
        self.color = color
        self.life = self.max_life = life
        self.size = size
        self.vy = -42.0


class _Flash:
    __slots__ = ("x", "y", "angle", "life", "max_life", "color", "core",
                 "cone", "cone_deg", "seed")

    def __init__(self, x, y, angle, life, color, core, cone, cone_deg):
        self.x, self.y = x, y
        self.angle = angle
        self.life = self.max_life = max(0.01, life)
        self.color = tuple(color)
        self.core = core
        self.cone = cone
        self.cone_deg = cone_deg
        self.seed = random.random() * 10.0


class _Arc:
    """电弧：两点之间的一条抖动折线，存活 0.1~0.2 秒。"""
    __slots__ = ("x1", "y1", "x2", "y2", "life", "max_life", "color", "seed")

    def __init__(self, x1, y1, x2, y2, life, color):
        self.x1, self.y1, self.x2, self.y2 = x1, y1, x2, y2
        self.life = self.max_life = max(0.01, life)
        self.color = tuple(color)
        self.seed = random.random() * 100.0


class Decals:
    """弹孔 + 浮动文字 + 枪口焰 + 电弧的统一容器（update/draw 各一次）。"""

    MAX_HOLES = 90
    MAX_TEXTS = 24
    MAX_FLASHES = 16
    MAX_ARCS = 18

    def __init__(self, config=None):
        self.holes = []
        self.texts = []
        self.flashes = []
        self.arcs = []
        self._tick = 0.0
        self.font_small = None
        self.font_big = None
        if config is not None:
            self.load_fonts()

    def load_fonts(self):
        from src.ui.fonts import get_font
        self.font_small = get_font(15)
        self.font_big = get_font(22)

    def clear(self):
        self.holes.clear()
        self.texts.clear()
        self.flashes.clear()
        self.arcs.clear()

    # ---------------------------------------------------------- 生成
    def add_hole(self, x, y, size=5, life=1.6):
        if len(self.holes) >= self.MAX_HOLES:
            self.holes.pop(0)
        self.holes.append(_Hole(x, y, life, size))

    def add_text(self, x, y, text, color=(255, 220, 96), life=0.9, size=20):
        if len(self.texts) >= self.MAX_TEXTS:
            self.texts.pop(0)
        self.texts.append(_Text(x, y, str(text), tuple(color), life, size))

    def add_arc(self, x1, y1, x2, y2, life=0.15, color=(196, 178, 255)):
        """两点之间的一道电弧（链电 / 撞墙反弹用）。"""
        if len(self.arcs) >= self.MAX_ARCS:
            self.arcs.pop(0)
        self.arcs.append(_Arc(x1, y1, x2, y2, life, color))

    def muzzle_flash(self, x, y, angle, cfg):
        """cfg 来自 gunfeel 的 muzzle 段（color/core/cone/cone_deg/duration）。"""
        if len(self.flashes) >= self.MAX_FLASHES:
            self.flashes.pop(0)
        self.flashes.append(_Flash(
            x, y, angle, float(cfg.get("duration", 0.07)),
            cfg.get("color", [255, 232, 170]),
            float(cfg.get("core", 6.0)), float(cfg.get("cone", 26.0)),
            float(cfg.get("cone_deg", 24.0))))

    # ---------------------------------------------------------- 驱动
    def update(self, dt):
        self._tick += dt        # 电弧抖动用（每 1/40 秒换一次形状）
        if self.holes:
            alive = []
            for h in self.holes:
                h.life -= dt
                if h.life > 0:
                    alive.append(h)
            self.holes = alive
        if self.texts:
            alive = []
            for t in self.texts:
                t.life -= dt
                if t.life > 0:
                    t.y += t.vy * dt
                    t.vy *= max(0.0, 1.0 - dt * 2.6)
                    alive.append(t)
            self.texts = alive
        if self.flashes:
            alive = []
            for f in self.flashes:
                f.life -= dt
                if f.life > 0:
                    alive.append(f)
            self.flashes = alive
        if self.arcs:
            alive = []
            for a in self.arcs:
                a.life -= dt
                if a.life > 0:
                    alive.append(a)
            self.arcs = alive

    # ---------------------------------------------------------- 绘制
    def draw(self, surface, ox, oy):
        self._draw_holes(surface, ox, oy)
        self._draw_arcs(surface, ox, oy)
        self._draw_flashes(surface, ox, oy)
        self._draw_texts(surface, ox, oy)

    def _draw_holes(self, surface, ox, oy):
        for h in self.holes:
            k = h.life / h.max_life
            a = min(1.0, k * 2.2)                 # 最后 45% 才开始淡出
            sx, sy = int(h.x - ox), int(h.y - oy)
            s = h.size
            # 外圈烧焦（浅灰），内圈黑洞
            rim = (int(96 * a), int(92 * a), int(88 * a))
            core = (int(22 * a), int(20 * a), int(20 * a))
            pygame.draw.circle(surface, rim, (sx, sy), s)
            pygame.draw.circle(surface, core, (sx, sy), max(1, s - 2))
            # 一点火星残光
            if a > 0.8:
                rnd = random.Random(int(h.seed * 7))
                for _ in range(2):
                    ang = rnd.uniform(0, math.tau)
                    d = rnd.uniform(s + 1, s + 5)
                    px = sx + math.cos(ang) * d
                    py = sy + math.sin(ang) * d
                    pygame.draw.circle(surface, (150, 96, 54), (int(px), int(py)), 1)

    def _draw_arcs(self, surface, ox, oy):
        """抖动的锯齿折线：中点按垂直方向偏移，再分两段递归一次，够像电弧了。"""
        for a in self.arcs:
            k = max(0.0, min(1.0, a.life / a.max_life))
            x1, y1 = a.x1 - ox, a.y1 - oy
            x2, y2 = a.x2 - ox, a.y2 - oy
            dx, dy = x2 - x1, y2 - y1
            dist = math.hypot(dx, dy)
            if dist < 1.0:
                continue
            nx, ny = -dy / dist, dx / dist
            pts = [(x1, y1)]
            segs = max(3, min(10, int(dist / 26)))
            for i in range(1, segs):
                t = i / segs
                amp = (dist * 0.07) * (1.0 - abs(t - 0.5) * 1.5)
                j = math.sin(a.seed + i * 12.9898 + self._tick * 40.0) * amp
                pts.append((x1 + dx * t + nx * j, y1 + dy * t + ny * j))
            pts.append((x2, y2))
            col = tuple(int(c * (0.45 + 0.55 * k)) for c in a.color)
            if len(pts) >= 2:
                pygame.draw.lines(surface, (255, 255, 255) if k > 0.7 else col,
                                  False, [(int(x), int(y)) for x, y in pts], 2)
                pygame.draw.lines(surface, col, False,
                                  [(int(x), int(y)) for x, y in pts], 1)

    def _draw_flashes(self, surface, ox, oy):
        """三层扇形：暗色外焰 → 武器本色 → 白热内核，再加一个中心爆点。

        只用「本色 × 系数」会发灰（背景是中灰水泥），必须有一层接近白的芯，
        看起来才像"刚刚炸出来的一团光"。
        """
        for f in self.flashes:
            k = max(0.0, f.life / f.max_life)
            sx, sy = f.x - ox, f.y - oy
            half0 = math.radians(f.cone_deg) * 0.5
            grow = 0.5 + 0.5 * k              # 生命越短，火焰越缩

            layers = (
                (1.00, 0.30, 0.62),           # (宽度系数, 颜色亮度系数, 长度系数)
                (0.74, 0.85, 0.86),
                (0.46, 1.00, 1.00),
            )
            for wf, bright, lf in layers:
                if bright >= 1.0:
                    # 内层往白里提，模拟高温
                    col = tuple(min(255, int(c + (255 - c) * 0.78)) for c in f.color)
                else:
                    col = tuple(max(0, min(255, int(c * bright))) for c in f.color)
                ln = f.cone * lf * grow
                half = half0 * wf
                p1 = (sx + math.cos(f.angle - half) * ln,
                      sy + math.sin(f.angle - half) * ln)
                p2 = (sx + math.cos(f.angle) * ln * 1.3,
                      sy + math.sin(f.angle) * ln * 1.3)
                p3 = (sx + math.cos(f.angle + half) * ln,
                      sy + math.sin(f.angle + half) * ln)
                pygame.draw.polygon(surface, col, [(sx, sy), p1, p2, p3])

            # 中心爆点：白芯 + 本色光晕
            r = max(2, int(f.core * (0.55 + 0.45 * k)))
            halo = tuple(min(255, int(c + (255 - c) * 0.5)) for c in f.color)
            pygame.draw.circle(surface, halo, (int(sx), int(sy)), r)
            pygame.draw.circle(surface, (255, 255, 248), (int(sx), int(sy)),
                               max(1, r // 2))

    def _draw_texts(self, surface, ox, oy):
        for t in self.texts:
            k = t.life / t.max_life
            alpha = int(255 * min(1.0, k * 2.4))
            font = self.font_big if t.size >= 20 else self.font_small
            if font is None:
                continue
            img = font.render(t.text, True, t.color)
            img.set_alpha(alpha)
            sx = int(t.x - ox - img.get_width() / 2)
            sy = int(t.y - oy - img.get_height() / 2)
            # 描边：先画四向黑字，再叠亮字，暗背景下也能看清
            shadow = font.render(t.text, True, (24, 18, 8))
            shadow.set_alpha(alpha)
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                surface.blit(shadow, (sx + dx, sy + dy))
            surface.blit(img, (sx, sy))
