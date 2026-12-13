import math

import pygame


class Bullet:
    """子弹：直线飞行，带拖尾视觉。支持对象池复用（M14 优化）。"""

    def __init__(self, x=0.0, y=0.0, angle=0.0, speed=0.0, damage=0.0, color=(255, 255, 255)):
        self.active = True
        self.x = self.y = 0.0
        self.prev_x = self.prev_y = 0.0
        self.vx = self.vy = 0.0
        self.damage = 0.0
        self.color = (255, 255, 255)
        self.radius = 3
        self.length = 16
        self.life = 0.0
        self.trail = True
        self.owner = "player"
        # 维度四：穿透剩余次数 / 撞墙反弹剩余次数 / 跳电次数
        self.pierce = 0
        self.bounces = 0
        self.chain = 0
        self.chain_falloff = 0.6
        self.chain_radius = 170.0
        self.hits = set()          # 已经打过的敌人 id（穿透时防止重复命中）
        # 距离衰减：远距离命中只剩 falloff_far 倍伤害（霰弹枪近距离才疼）
        self.falloff_far = 1.0
        self.falloff_range = 0.0
        self.origin_x = 0.0
        self.origin_y = 0.0
        # 命中减速（霜牙）：slow_mult < 1 时给命中的敌人挂减速
        self.slow_mult = 1.0
        self.slow_time = 0.0
        # 纯视觉弹（队友子弹轨迹）：不参与伤害判定，只飞行 + 撞墙出火花
        self.cosmetic = False
        # 爆炸弹：撞墙时以命中点为中心炸开（半径 0 = 普通子弹）
        self.explode_radius = 0.0
        self.explode_damage = 0.0
        if speed:
            self.spawn(x, y, angle, speed, damage, color)

    def spawn(self, x, y, angle, speed, damage, color, radius=3, length=16, trail=True,
              owner="player", life=2.0, pierce=0, bounces=0, chain=0,
              chain_falloff=0.6, chain_radius=170.0,
              falloff_far=1.0, falloff_range=0.0, cosmetic=False,
              slow_mult=1.0, slow_time=0.0,
              explode_radius=0.0, explode_damage=0.0):
        self.active = True
        self.x, self.y = x, y
        self.prev_x, self.prev_y = x, y
        self.vx = math.cos(angle) * speed
        self.vy = math.sin(angle) * speed
        self.damage = damage
        self.color = tuple(color)
        self.radius = radius
        self.length = length
        self.trail = trail
        self.owner = owner
        self.life = float(life)      # 有效射程 = 弹速 × life（由武器 range 换算）
        self.pierce = int(pierce)
        self.bounces = int(bounces)
        self.chain = int(chain)
        self.chain_falloff = float(chain_falloff)
        self.chain_radius = float(chain_radius)
        self.falloff_far = float(falloff_far)
        self.falloff_range = float(falloff_range)
        self.slow_mult = float(slow_mult)
        self.slow_time = float(slow_time)
        self.origin_x, self.origin_y = x, y
        self.cosmetic = bool(cosmetic)
        self.explode_radius = float(explode_radius)
        self.explode_damage = float(explode_damage)
        self.hits = set()

    def damage_at(self, x=None, y=None):
        """命中点的实际伤害：按飞行距离在 1 ~ falloff_far 之间线性衰减。"""
        if self.falloff_range <= 0.0 or self.falloff_far >= 0.999:
            return self.damage
        px = self.x if x is None else x
        py = self.y if y is None else y
        d = math.hypot(px - self.origin_x, py - self.origin_y)
        k = min(1.0, d / self.falloff_range)
        return self.damage * (1.0 - (1.0 - self.falloff_far) * k)

    def update(self, dt):
        self.prev_x, self.prev_y = self.x, self.y
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.life -= dt
        if self.life <= 0:
            self.active = False

    def draw(self, surface, ox, oy):
        sx, sy = self.x - ox, self.y - oy
        if self.trail:
            speed = math.hypot(self.vx, self.vy)
            if speed > 1:
                tx = sx - self.vx / speed * self.length
                ty = sy - self.vy / speed * self.length
                pygame.draw.line(surface, self.color, (tx, ty), (sx, sy), max(1, self.radius - 1))
        pygame.draw.circle(surface, self.color, (int(sx), int(sy)), self.radius)
        if self.radius >= 3:
            pygame.draw.circle(surface, (255, 255, 255), (int(sx), int(sy)), max(1, self.radius - 2))
