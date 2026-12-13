import math
import random

import pygame

from src.entities.enemy import Enemy, DEAD, CHASE, ATTACK, PATROL


class Boss(Enemy):
    """Boss：多阶段转换 + 专属攻击模式 + 专属掉落。"""

    def __init__(self, data, x, y, assets=None):
        super().__init__(data, x, y, assets)
        self.phases = data.get("phases", [])
        self.phase_index = 0
        self.damage_mult = 1.0
        self.speed_mult = 1.0
        self.current_attack = self.phases[0].get("attack", "melee") if self.phases else "melee"
        self.phase_banner = 0.0
        self.attack_timer = 0.0
        self.dash_vx = 0.0
        self.dash_vy = 0.0

    # ------------------------------------------------------ 阶段
    def _update_phase(self):
        ratio = self.health / self.max_health
        new_index = 0
        for i, ph in enumerate(self.phases):
            if ratio <= ph.get("hp_ratio", 1.0):
                new_index = i
        if new_index != self.phase_index:
            self.phase_index = new_index
            ph = self.phases[new_index]
            self.speed_mult = ph.get("speed_mult", 1.0)
            self.damage_mult = ph.get("damage_mult", 1.0)
            self.current_attack = ph.get("attack", "melee")
            self.phase_banner = 2.0
            self.cooldown = 1.0  # 阶段转换缓冲

    @property
    def boss_phase(self):
        return self.phase_index + 1

    def take_damage(self, amount):
        before = self.phase_index
        killed = super().take_damage(amount)
        if not killed:
            self._update_phase()
        return killed

    def reset_boss(self):
        """玩家倒下后复活时调用：Boss 不消失，而是重置为满血 / 一阶段 / 出生点，重新挑战。"""
        self.health = self.max_health
        self.state = PATROL
        self.phase_index = 0
        self.phase_banner = 0.0
        self.damage_mult = 1.0
        self.speed_mult = 1.0
        self.current_attack = self.phases[0].get("attack", "melee") if self.phases else "melee"
        self.cooldown = 1.0
        self.attack_timer = 0.0
        self.dash_vx = 0.0
        self.dash_vy = 0.0
        self.hit_flash = 0.0
        self.attack_anim = 0.0
        self.x = self.spawn_x
        self.y = self.spawn_y

    # ------------------------------------------------------ 攻击
    def _attack_damage(self):
        return self.damage * self.damage_mult

    def _update_melee(self, dt, player, dist, world):
        if dist > self.detect_range or player.health <= 0:
            self.state = PATROL
            return
        self.state = CHASE
        atk = self.current_attack
        if dist <= self.attack_range:
            self.state = ATTACK
            self.attack_anim = 0.18
            if self.cooldown <= 0:
                self.cooldown = self.attack_cooldown
                if atk in ("slam", "slam_burst", "ring_slam"):
                    world.boss_area_attack(self, player, self.attack_range + 40)
                elif atk in ("lunge", "lunge_dash"):
                    self._start_dash(player, 420)
                elif atk == "charge":
                    self._start_dash(player, 560)
                else:
                    world.on_enemy_attack(self, player)
            return
        self._move_towards(player.x, player.y, self.chase_speed * self.speed_mult * self.move_scale() * dt, world)

    def _start_dash(self, player, speed):
        ang = math.atan2(player.y - self.y, player.x - self.x)
        self.dash_vx = math.cos(ang) * speed
        self.dash_vy = math.sin(ang) * speed
        self.attack_timer = 0.28

    def _update_ranged(self, dt, player, dist, world):
        if dist > self.detect_range or player.health <= 0:
            self.state = PATROL
            return
        self.state = CHASE
        if dist <= self.attack_range:
            self.state = ATTACK
            self.attack_anim = 0.22
            if self.cooldown <= 0:
                self.cooldown = self.attack_cooldown
                world.boss_ranged_attack(self, player)
            return
        # 远程 Boss 缓慢靠近
        if self.chase_speed > 0:
            self._move_towards(player.x, player.y, self.chase_speed * self.speed_mult * self.move_scale() * dt, world)

    def update(self, dt, player, world):
        super().update(dt, player, world)
        if self.phase_banner > 0:
            self.phase_banner -= dt
        # 冲刺位移
        if self.attack_timer > 0:
            self.attack_timer -= dt
            self.x += self.dash_vx * dt
            self.y += self.dash_vy * dt
            self.dash_vx *= 0.9
            self.dash_vy *= 0.9

    def draw(self, surface, ox, oy):
        if self.state == DEAD:
            return
        sx, sy = int(self.x - ox), int(self.y - oy)
        # Boss 光环（先画，避免压住贴图）
        pygame.draw.circle(surface, (255, 60, 60), (sx, sy), self.radius + 8, 3)
        super().draw(surface, ox, oy)
        if self.phase_banner > 0:
            font = _boss_font()
            t = font.render(f"阶段 {self.boss_phase}", True, (255, 220, 120))
            surface.blit(t, t.get_rect(center=(sx, sy - self.radius - 34)))


_BF = {}


def _boss_font():
    if 20 not in _BF:
        from src.ui.fonts import get_font
        _BF[20] = get_font(20)
    return _BF[20]
