"""轻量粒子系统：子弹火花 / 命中飞溅 / 枪口焰 / 碎屑。

- 数据驱动：形态参数来自 data/effects.json。
- 对象池复用（M14 预备），避免频繁分配。
- 纯 2D 屏幕空间绘制（摄像机偏移由调用方传入）。
"""

import math
import random


class Particle:
    __slots__ = ("active", "x", "y", "vx", "vy", "life", "max_life",
                 "size", "color", "drag", "gravity",
                 "shape", "bounces", "bounce", "angle", "spin")

    def __init__(self):
        self.active = False
        self.x = self.y = 0.0
        self.vx = self.vy = 0.0
        self.life = 0.0
        self.max_life = 1.0
        self.size = 2
        self.color = (255, 255, 255)
        self.drag = 0.0
        self.gravity = 0.0
        self.shape = "rect"      # rect / dot / streak
        self.bounces = 0         # 剩余弹跳次数（弹壳用）
        self.bounce = 0.45       # 每次弹跳保留的速度比例
        self.angle = 0.0         # 自转角度（弧度）
        self.spin = 0.0          # 自转角速度

    def update(self, dt):
        self.life -= dt
        if self.life <= 0:
            self.active = False
            return
        # 阻力
        if self.drag:
            f = max(0.0, 1.0 - self.drag * dt)
            self.vx *= f
            self.vy *= f
        if self.gravity:
            self.vy += self.gravity * dt
        # 弹壳弹跳：速度掉到阈值以下就反弹一次（俯视角里当作"砸地"）
        if self.bounces > 0:
            spd = math.hypot(self.vx, self.vy)
            if spd < 42.0:
                self.vy = -self.vy * self.bounce
                self.vx *= 0.62
                self.spin *= -0.7
                self.bounces -= 1
        if self.spin:
            self.angle += self.spin * dt
        self.x += self.vx * dt
        self.y += self.vy * dt


class ParticleSystem:
    """粒子池：emit(kind, x, y) 生成一簇，update/draw 逐帧驱动。"""

    MAX = 900

    def __init__(self, config):
        self.config = config
        self.pool = []
        self.active = []
        self.defs = {}
        self.quality_scale = 1.0     # 画质：粒子数量缩放（low/medium/high）
        self.reload_config(config)

    def reload_config(self, config):
        self.config = config
        self.defs = config.get("effects.json") or {}

    def set_quality(self, scale):
        self.quality_scale = max(0.0, min(1.5, float(scale)))

    # -------------------------------------------------- 生成
    @staticmethod
    def _pick(v):
        """支持 [min,max] 区间或单值。"""
        if isinstance(v, (list, tuple)):
            return random.uniform(v[0], v[1])
        return float(v)

    def emit(self, kind, x, y, count=None, color=None, angle=None, spread=math.tau):
        d = self.defs.get(kind)
        if not d:
            return
        n = count if count is not None else int(round(self._pick(d.get("count", [4, 8]))))
        if self.quality_scale != 1.0:
            n = int(round(n * self.quality_scale))
        colors = d.get("colors", [[255, 255, 255]])
        for _ in range(max(0, n)):
            if len(self.active) + len(self.pool) >= self.MAX and self.pool:
                pass
            p = self.pool.pop() if self.pool else Particle()
            if len(self.active) >= self.MAX:
                break
            a = random.uniform(0, spread) + (angle if angle is not None else 0.0)
            spd = self._pick(d.get("speed", [40, 160]))
            p.active = True
            p.x, p.y = x, y
            p.vx = math.cos(a) * spd
            p.vy = math.sin(a) * spd
            p.max_life = p.life = self._pick(d.get("life", [0.15, 0.4]))
            p.size = max(1, int(round(self._pick(d.get("size", [1, 3])))))
            p.color = tuple(color) if color else tuple(random.choice(colors))
            p.drag = d.get("drag", 0.0)
            p.gravity = d.get("gravity", 0.0)
            p.shape = d.get("shape", "rect")
            p.bounces = int(d.get("bounces", 0))
            p.bounce = float(d.get("bounce", 0.45))
            if p.shape == "rect" and d.get("spin"):
                p.angle = random.uniform(0, math.tau)
                p.spin = random.uniform(-1, 1) * float(d["spin"])
            self.active.append(p)

    # -------------------------------------------------- 驱动
    def update(self, dt):
        alive = []
        for p in self.active:
            p.update(dt)
            if p.active:
                alive.append(p)
            else:
                self.pool.append(p)
        self.active = alive

    def clear(self):
        self.pool.extend(self.active)
        self.active = []

    # -------------------------------------------------- 绘制
    def draw(self, surface, ox, oy):
        import pygame
        for p in self.active:
            # 生命越短越暗（简单衰减）
            k = p.life / p.max_life if p.max_life > 0 else 0
            c = p.color
            col = (int(c[0] * (0.5 + 0.5 * k)),
                   int(c[1] * (0.5 + 0.5 * k)),
                   int(c[2] * (0.5 + 0.5 * k)))
            sx, sy = int(p.x - ox), int(p.y - oy)
            if p.shape == "dot":
                pygame.draw.circle(surface, col, (sx, sy), p.size)
            elif p.shape == "streak":
                # 沿速度方向的短线：比方块更像"火花"
                spd = math.hypot(p.vx, p.vy)
                if spd < 1.0:
                    pygame.draw.rect(surface, col, (sx, sy, p.size, p.size))
                else:
                    ln = min(9.0, 1.6 + p.size * 2.0)
                    ex = sx - p.vx / spd * ln
                    ey = sy - p.vy / spd * ln
                    pygame.draw.line(surface, col, (sx, sy), (ex, ey),
                                     max(1, p.size - 1))
            else:
                pygame.draw.rect(surface, col, (sx, sy, p.size, p.size))
