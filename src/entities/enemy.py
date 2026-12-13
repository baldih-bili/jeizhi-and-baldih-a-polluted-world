import math
import random

import pygame

from src.core.sprites import SpriteAnimator
from src.ui.fonts import get_font

# 敌人状态
IDLE = "idle"
PATROL = "patrol"
CHASE = "chase"
ATTACK = "attack"
DEAD = "dead"


class Enemy:
    """变异生物：巡逻 → 发现 → 追击 → 攻击 → 受击 → 死亡 → 掉落。

    贴图：data/enemies.json 的 sprite 字段指向 assets/sprites/ 中的角色；
    缺失时自动回退为原有几何色块。
    """

    def __init__(self, data, x, y, assets=None):
        self.data = data
        self.id = data.get("id", "enemy")
        self.name = data.get("name", "变异体")
        self.type = data.get("type", "animal")
        self.color = tuple(data.get("color", [200, 100, 100]))
        self.max_health = data.get("health", 50)
        self.health = self.max_health
        self.speed = data.get("speed", 120.0)
        self.chase_speed = data.get("chase_speed", 180.0)
        self.damage = data.get("damage", 10)
        self.radius = data.get("radius", 15)
        self.detect_range = data.get("detect_range", 320)
        self.attack_range = data.get("attack_range", 30)
        self.attack_cooldown = data.get("attack_cooldown", 1.0)
        self.ranged = data.get("ranged", False)
        self.projectile_speed = data.get("projectile_speed", 260.0)
        self.patrol_radius = data.get("patrol_radius", 160)

        self.x = float(x)
        self.y = float(y)
        self.spawn_x = float(x)
        self.spawn_y = float(y)
        self.state = PATROL
        # 减速（霜牙命中）：slow_mult < 1 时移动变慢，slow_timer 归零即恢复
        self.slow_mult = 1.0
        self.slow_timer = 0.0
        self.cooldown = random.uniform(0.0, 0.6)
        self.facing = 0.0
        self.hit_flash = 0.0
        self.patrol_target = (x, y)
        self.patrol_timer = 0.0
        self.attack_anim = 0.0
        # 听觉警觉：听到枪声后前往声源位置（消音器会缩短这个距离）
        self.alert_timer = 0.0
        self.alert_x = 0.0
        self.alert_y = 0.0
        self.font = get_font(11)
        self._repath_timer = 0.0
        self._path = None
        self._path_index = 0
        # ---- 联机（第四阶段）：客户端不跑 AI，只按房主快照插值 ----
        self.net_id = 0
        self.net_target = None      # (x, y)：房主给的目标坐标
        self.is_remote = False

        # 贴图
        self.assets = assets
        self.sprite_key = data.get("sprite")
        self.moving = False
        base = self.radius / 16.0
        self.sprite_scale = data.get("sprite_scale") or max(1.0, round(base * 2) / 2)
        self.animator = (SpriteAnimator(assets, self.sprite_key)
                         if (assets and self.sprite_key and assets.has_sprite(self.sprite_key))
                         else None)

    # ------------------------------------------------------ 受伤 / 死亡
    def take_damage(self, amount):
        if self.state == DEAD:
            return False
        self.health -= amount
        self.hit_flash = 0.12
        if self.health <= 0:
            self.health = 0
            self.state = DEAD
            return True  # 本次击杀
        # 被打后立刻转入追击
        if self.state in (IDLE, PATROL):
            self.state = CHASE
        return False

    @property
    def dead(self):
        return self.state == DEAD

    # ------------------------------------------------------ 听觉
    def alert(self, x, y, duration=6.0):
        """听到噪音（枪声）：记录声源并前往查看。"""
        if self.state == DEAD:
            return
        self.alert_x = float(x)
        self.alert_y = float(y)
        self.alert_timer = max(self.alert_timer, float(duration))

    # ------------------------------------------------------ 更新
    def apply_slow(self, mult=1.0, seconds=0.0):
        """挂减速：多次命中取「更强 + 更长」，不会因为补一枪弱减速而变慢变短。"""
        if seconds <= 0.0:
            return False
        m = max(0.1, min(1.0, float(mult)))
        self.slow_mult = min(getattr(self, "slow_mult", 1.0), m)
        self.slow_timer = max(getattr(self, "slow_timer", 0.0), float(seconds))
        return True

    def move_scale(self):
        """当前移动速度系数（减速到期自动恢复 1.0）。"""
        if self.slow_timer > 0.0 and self.slow_mult < 1.0:
            return self.slow_mult
        return 1.0

    def update(self, dt, player, world):
        if self.state == DEAD:
            return
        if self.slow_timer > 0.0:
            self.slow_timer = max(0.0, self.slow_timer - dt)
            if self.slow_timer <= 0.0:
                self.slow_mult = 1.0
        if self.hit_flash > 0:
            self.hit_flash -= dt
        if self.cooldown > 0:
            self.cooldown -= dt
        if self.attack_anim > 0:
            self.attack_anim -= dt
        if self.alert_timer > 0:
            self.alert_timer = max(0.0, self.alert_timer - dt)
        self.moving = False

        dx = player.x - self.x
        dy = player.y - self.y
        dist = math.hypot(dx, dy)
        self.facing = math.atan2(dy, dx)

        if self.ranged:
            self._update_ranged(dt, player, dist, world)
        else:
            self._update_melee(dt, player, dist, world)

        # 动画状态：攻击 > 移动 > 待机
        if self.animator is not None:
            if self.attack_anim > 0:
                anim = "attack"
            elif self.moving:
                anim = "walk"
            else:
                anim = "idle"
            self.animator.play(anim)
            self.animator.update(dt)

    def _update_melee(self, dt, player, dist, world):
        if dist <= self.detect_range and player.health > 0:
            self.state = CHASE
            self.alert_timer = 0.0
            if dist <= self.attack_range:
                self.state = ATTACK
                self.attack_anim = 0.15
                if self.cooldown <= 0:
                    self.cooldown = self.attack_cooldown
                    world.on_enemy_attack(self, player)
                return
            self._move_towards(player.x, player.y, self.chase_speed * self.move_scale() * dt, world)
        elif self.alert_timer > 0:
            # 听到枪声：前往声源查看（消音器缩短噪音半径 → 更少敌人被惊动）
            self.state = CHASE
            self._move_towards(self.alert_x, self.alert_y, self.chase_speed * self.move_scale() * dt, world)
            if self._reached((self.alert_x, self.alert_y)):
                self.alert_timer = 0.0
        else:
            self._do_patrol(dt, world)

    def _update_ranged(self, dt, player, dist, world):
        # 植物类：静止，远程吐孢子
        if dist <= self.detect_range and player.health > 0:
            self.state = CHASE
            if dist <= self.attack_range:
                self.state = ATTACK
                self.attack_anim = 0.22
                if self.cooldown <= 0:
                    self.cooldown = self.attack_cooldown
                    world.spawn_enemy_projectile(self, player)
                return
        else:
            self.state = PATROL

    def _do_patrol(self, dt, world):
        self.state = PATROL
        self.patrol_timer -= dt
        if self.patrol_timer <= 0 or self._reached(self.patrol_target):
            if self.patrol_radius > 0:
                ang = random.uniform(0, math.tau)
                r = random.uniform(0, self.patrol_radius)
                self.patrol_target = (self.spawn_x + math.cos(ang) * r,
                                      self.spawn_y + math.sin(ang) * r)
            else:
                self.patrol_target = (self.spawn_x, self.spawn_y)
            self.patrol_timer = random.uniform(1.5, 3.5)
        self._move_towards(self.patrol_target[0], self.patrol_target[1], self.speed * self.move_scale() * dt, world)

    def _reached(self, target):
        return math.hypot(target[0] - self.x, target[1] - self.y) < 8

    def _move_towards(self, tx, ty, step, world):
        dx = tx - self.x
        dy = ty - self.y
        d = math.hypot(dx, dy)
        if d < 1e-3:
            return
        dx /= d
        dy /= d
        nx = self.x + dx * step
        ny = self.y + dy * step
        # 简单避墙：分别尝试 x / y 轴
        moved = False
        if not world.blocked(nx, self.y, self.radius):
            self.x = nx
            moved = True
        if not world.blocked(self.x, ny, self.radius):
            self.y = ny
            moved = True
        if moved:
            self.moving = True

    # ------------------------------------------------------ 联机（只插值，不跑 AI）
    def net_set(self, x, y, facing, state=None, hp=None):
        """房主快照写入：只更新目标点，真实坐标由 net_update 平滑逼近。"""
        x = float(x)
        y = float(y)
        if self.net_target is None:
            self.x, self.y = x, y          # 首次出现：直接落位，不要从 (0,0) 飞过来
        self.net_target = (x, y)
        self.facing = float(facing)
        if hp is not None:
            if hp < self.health:
                self.hit_flash = 0.12
            self.health = float(hp)
        if state is not None and state in (IDLE, PATROL, CHASE, ATTACK, DEAD):
            self.state = state
            if state == ATTACK:
                self.attack_anim = 0.15

    def net_update(self, dt, rate=14.0, snap=560.0):
        """客户端每帧：指数插值 + 动画推进（不攻击、不寻路、不掉血）。"""
        if self.net_target is not None:
            tx, ty = self.net_target
            dx = tx - self.x
            dy = ty - self.y
            d2 = dx * dx + dy * dy
            if d2 > snap * snap:
                self.x, self.y = tx, ty
                self.moving = False
            elif d2 > 0.25:
                k = 1.0 - pow(0.5, dt * rate)
                self.x += dx * k
                self.y += dy * k
                self.moving = True
            else:
                self.x, self.y = tx, ty
                self.moving = False
        if self.hit_flash > 0:
            self.hit_flash -= dt
        if self.attack_anim > 0:
            self.attack_anim -= dt
        if self.animator is not None:
            if self.attack_anim > 0:
                anim = "attack"
            elif self.moving:
                anim = "walk"
            else:
                anim = "idle"
            self.animator.play(anim)
            self.animator.update(dt)

    # ------------------------------------------------------ 绘制
    def draw(self, surface, ox, oy):
        if self.state == DEAD:
            return
        sx, sy = int(self.x - ox), int(self.y - oy)
        tint = (150, 150, 150, 0) if self.hit_flash > 0 else None

        # 贴图优先；缺失时回退几何色块
        sprite = None
        if self.animator is not None:
            sprite = self.animator.surface(self.facing, scale=self.sprite_scale, tint=tint)
        if sprite is not None:
            surface.blit(sprite, sprite.get_rect(center=(sx, sy)))
        else:
            color = (255, 255, 255) if self.hit_flash > 0 else self.color
            if self.type == "plant":
                pts = []
                for i in range(6):
                    a = i / 6 * math.tau + self.facing
                    pts.append((sx + math.cos(a) * self.radius, sy + math.sin(a) * self.radius))
                pygame.draw.polygon(surface, color, pts)
                pygame.draw.polygon(surface, (20, 30, 20), pts, 2)
            elif self.type == "humanoid":
                pygame.draw.rect(surface, color, pygame.Rect(
                    sx - self.radius, sy - self.radius, self.radius * 2, self.radius * 2))
                pygame.draw.rect(surface, (30, 20, 25), pygame.Rect(
                    sx - self.radius, sy - self.radius, self.radius * 2, self.radius * 2), 2)
            else:
                pygame.draw.circle(surface, color, (sx, sy), self.radius)
                pygame.draw.circle(surface, (30, 25, 20), (sx, sy), self.radius, 2)

        # 减速状态：脚下一圈冷雾 + 淡蓝描边（不挡贴图，读得清「它被冻住了」）
        if self.slow_timer > 0.0:
            r = int(self.radius + 5)
            pygame.draw.circle(surface, (120, 200, 255), (sx, sy), r, 2)
            for k in range(3):
                a = pygame.time.get_ticks() * 0.0024 + k * math.tau / 3
                px = sx + math.cos(a) * r
                py = sy + math.sin(a) * r
                pygame.draw.circle(surface, (186, 232, 255), (int(px), int(py)), 2)

        # 攻击前摇提示
        if self.attack_anim > 0:
            pygame.draw.circle(surface, (255, 80, 80), (sx, sy), self.radius + 6, 2)

        # 血条
        if self.health < self.max_health:
            w = self.radius * 2
            ratio = self.health / self.max_health
            top = sy - self.radius - (12 if sprite is None else 22)
            pygame.draw.rect(surface, (40, 20, 20), (sx - w // 2, top, w, 4))
            pygame.draw.rect(surface, (220, 60, 60), (sx - w // 2, top, int(w * ratio), 4))

        # 状态标识（调试）
        if self.state == CHASE:
            pygame.draw.circle(surface, (255, 220, 80), (sx, sy - self.radius - 16), 2)


class EnemyProjectile:
    """植物类敌人的远程投射物。支持对象池复用（M14）。"""

    def __init__(self):
        self.active = False
        self.x = self.y = 0.0
        self.vx = self.vy = 0.0
        self.damage = 0.0
        self.color = (200, 200, 200)
        self.radius = 6
        self.life = 3.0

    def spawn(self, x, y, angle, speed, damage, color):
        self.x = float(x)
        self.y = float(y)
        self.vx = math.cos(angle) * speed
        self.vy = math.sin(angle) * speed
        self.damage = damage
        self.color = tuple(color)
        self.radius = 6
        self.life = 3.0
        self.active = True
        return self

    def update(self, dt):
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.life -= dt
        if self.life <= 0:
            self.active = False

    def draw(self, surface, ox, oy):
        pygame.draw.circle(surface, self.color, (int(self.x - ox), int(self.y - oy)), self.radius)
        pygame.draw.circle(surface, (255, 255, 255), (int(self.x - ox), int(self.y - oy)), 2)
