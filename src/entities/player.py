import math

import pygame

from src.core.sprites import SpriteAnimator
from src.ui.fonts import get_font


class PlayerController:
    """雷恩·维恩（Rayne Vane）：防护服 + 防辐射护目镜 + 工程师背包。

    视觉架构（本轮重构，废除「炮台」造型）：
      · **身体** 是独立精灵，【不含武器】。按瞄准方向切换 front / back / side 三视图
        （side 朝左时水平翻转），只播放 idle / walk / hurt 动画。
      · **武器** 是独立精灵，绕手部（握把）旋转到鼠标方向，带后坐力与换弹下沉/转动。
      · **子弹** 从枪口世界坐标生成：枪口 = 握把 + 枪管长度 × 瞄准方向（muzzle_world）。

    手感参数全部来自 data/player_config.json（player / gun / body 三段），F5 热重载。
    """

    def __init__(self, config, scene):
        self.config = config
        self.scene = scene
        self.x = float(scene.player_spawn[0])
        self.y = float(scene.player_spawn[1])
        self.health = 0.0
        self.contamination = 0.0
        self.aim_angle = 0.0
        self.faint_timer = 0.0
        self.sprint_allowed = True
        self.move_multiplier = 1.0
        self.color = (200, 220, 240)
        self.font = get_font(14)
        # 贴图（AssetManager 由 GameManager 注入 scene.assets）
        self.assets = getattr(scene, "assets", None)
        ok = bool(self.assets and self.assets.has_sprite("hero"))
        self.animator = SpriteAnimator(self.assets, "hero") if ok else None
        self._view = "front"
        self._flip = False
        self.moving = False
        self.sprinting = False
        self.weapon_move_mult = 1.0   # 当前武器带来的移速系数（重机枪 0.8）
        self.shoot_timer = 0.0
        self.hurt_timer = 0.0
        self.recoil_offset = 0.0     # 枪身后坐位移（像素，沿瞄准反方向）
        self.recoil_lift = 0.0       # 枪口上抬角度（度，回弹后归零）
        self.reload_anim = 0.0       # 换弹进度 0~1（由 GameManager 每帧写入）
        self.reload_config(config)
        self.health = self.max_health

    # ------------------------------------------------------ 配置
    def reload_config(self, config):
        self.config = config
        pc = config.get("player_config.json")
        p = pc.get("player", {})
        self.move_speed = p.get("move_speed", 260.0)
        self.sprint_speed = p.get("sprint_speed", 400.0)
        self.radius = p.get("radius", 14.0)
        self.max_health = p.get("max_health", 100.0)
        self.aim_sensitivity = pc.get("mouse", {}).get("sensitivity", 25.0)
        # 身体视图滞回角（防止瞄准扫过边界时来回抖动）
        self.view_hysteresis = p.get("view_hysteresis_deg", 12.0)
        # 武器挂点与后坐力
        g = pc.get("gun", {})
        self.grip_forward = g.get("grip_forward", 3.0)
        self.grip_side = g.get("grip_side", 3.0)
        self.grip_down = g.get("grip_down", 1.5)
        self.recoil_recover = g.get("recoil_recover", 12.0)
        self.reload_dip = g.get("reload_dip", 5.0)
        self.reload_spin = g.get("reload_spin", 26.0)
        self.default_muzzle_len = g.get("default_muzzle_len", 15.0)
        self.health = min(self.health, self.max_health)

    # ------------------------------------------------------ 每帧
    def update(self, dt, input_state, aim_world):
        # 移动
        dx = (1 if input_state["right"] else 0) - (1 if input_state["left"] else 0)
        dy = (1 if input_state["down"] else 0) - (1 if input_state["up"] else 0)
        if dx or dy:
            length = math.hypot(dx, dy)
            dx /= length
            dy /= length
        sprinting = input_state["sprint"] and self.sprint_allowed
        self.sprinting = sprinting      # 联机上报用（远端据此播跑步动画）
        speed = ((self.sprint_speed if sprinting else self.move_speed)
                 * self.move_multiplier * self.weapon_move_mult)
        if self.faint_timer > 0:
            speed = 0.0
        self.moving = bool(dx or dy) and speed > 0.0
        self._move_with_collision(dx * speed * dt, dy * speed * dt)
        self.x = max(self.radius, min(self.scene.world_width - self.radius, self.x))
        self.y = max(self.radius, min(self.scene.world_height - self.radius, self.y))

        # 瞄准平滑（灵敏度越大跟手越快）
        target = math.atan2(aim_world[1] - self.y, aim_world[0] - self.x)
        diff = (target - self.aim_angle + math.pi) % (2 * math.pi) - math.pi
        f = 1.0 - math.exp(-self.aim_sensitivity * dt)
        self.aim_angle += diff * f

        # 计时器
        if self.shoot_timer > 0:
            self.shoot_timer -= dt
        if self.hurt_timer > 0:
            self.hurt_timer -= dt
        # 后坐力回弹（位移 + 抬枪分别衰减）
        if self.recoil_offset > 0.0:
            self.recoil_offset *= max(0.0, 1.0 - dt * self.recoil_recover)
            if self.recoil_offset < 0.05:
                self.recoil_offset = 0.0
        if self.recoil_lift != 0.0:
            self.recoil_lift *= max(0.0, 1.0 - dt * self.recoil_recover * 0.85)
            if abs(self.recoil_lift) < 0.05:
                self.recoil_lift = 0.0

        # 身体视图 + 动画：受伤 > 行走 > 待机
        self._view, self._flip = self._pick_view()
        # 精细角色动画帧（走路 8fps，待机慢速）
        self._fine_frame = getattr(self, "_fine_frame", 0) + dt * (8.0 if self.moving else 2.0)
        if self.animator is not None:
            if self.hurt_timer > 0:
                anim = "hurt"
            elif self.moving:
                anim = "walk"
            else:
                anim = "idle"
            self.animator.play(f"{self._view}_{anim}")
            self.animator.update(dt)

    # ------------------------------------------------------ 身体视图
    def _pick_view(self):
        """按瞄准角度选 front / back / side 视图，并对边界做滞回。

        屏幕角度约定（y 向下）：0=东、90=南、-90=北、±180=西。
        朝北 → 看到背面(back)；朝南 → 看到正面(front)；朝东/西 → 侧面(side，朝西翻转)。
        """
        a = (math.degrees(self.aim_angle) + 180.0) % 360.0 - 180.0
        m = self.view_hysteresis
        cur = self._view
        if cur == "back" and (-135 - m) <= a <= (-45 + m):
            return "back", False
        if cur == "front" and (45 - m) <= a <= (135 + m):
            return "front", False
        if cur == "side" and not ((-135 + m) < a < (-45 - m)) and not ((45 + m) < a < (135 - m)):
            return "side", abs(a) > 90
        if -135 <= a <= -45:
            return "back", False
        if 45 <= a <= 135:
            return "front", False
        return "side", abs(a) > 90

    # ------------------------------------------------------ 武器挂点 / 枪口
    def _sprite_scale(self):
        if not self.assets:
            return 1.0
        return max(1e-6, self.assets.size / 32.0)

    def weapon_key(self, weapon):
        if weapon is None:
            return None
        return getattr(weapon, "sprite", None) or getattr(weapon, "id", None)

    def muzzle_len(self, weapon):
        """枪口到握把的距离（世界像素），随贴图基准尺寸与武器缩放换算。"""
        key = self.weapon_key(weapon)
        scale = self._sprite_scale() * float(getattr(weapon, "sprite_scale", 1.0) or 1.0)
        if not key or not self.assets or not self.assets.has_weapon(key):
            return self.default_muzzle_len * self._sprite_scale()
        return self.assets.weapon_muzzle_len(key) * scale

    def _reload_k(self):
        r = self.reload_anim
        if r <= 0.0:
            return 0.0
        return math.sin(max(0.0, min(1.0, r)) * math.pi)

    def gun_pose(self, weapon=None):
        """返回 (握把世界坐标 (x, y), 武器渲染角度【度】)。

        含：握把沿瞄准方向前移、开火后坐回推、换弹下沉与转动。
        """
        ang = self.aim_angle
        k = self._reload_k()
        dip = self.reload_dip * k
        back = self.grip_forward - self.recoil_offset
        # 垂直方向：grip_side（持枪侧偏，露出身体）+ 换弹下沉 dip；grip_down 为屏幕空间整体下移
        px_, py_ = -math.sin(ang), math.cos(ang)
        side = self.grip_side + dip
        hx = self.x + math.cos(ang) * back + px_ * side
        hy = self.y + math.sin(ang) * back + py_ * side + self.grip_down
        return (hx, hy), math.degrees(ang) + self.reload_spin * k - self.recoil_lift

    def muzzle_world(self, weapon=None, angle=None):
        """枪口世界坐标。angle 缺省时用当前瞄准角（子弹方向 = 枪管方向 = 鼠标方向）。"""
        (hx, hy), _ = self.gun_pose(weapon)
        a = self.aim_angle if angle is None else angle
        L = self.muzzle_len(weapon)
        return (hx + math.cos(a) * L, hy + math.sin(a) * L)

    def apply_recoil(self, pixels, lift=0.0):
        """开火后坐：位移沿枪身后退，lift 让枪口上抬（负角度），随后平滑回弹。"""
        self.recoil_offset = max(0.0, float(pixels))
        if lift:
            self.recoil_lift = min(12.0, float(lift))

    # ------------------------------------------------------ 碰撞移动
    def _blocked(self, x, y):
        """Tilemap 墙壁层碰撞查询（scene.blocked 采样圆形包围盒）。"""
        blocked = getattr(self.scene, "blocked", None)
        if blocked is None:
            return False
        return blocked(x, y, self.radius)

    def _move_with_collision(self, mx, my):
        """轴分离移动 + 子步细分：撞墙则该轴停下（可沿墙滑动），贴墙间隙 < 4px。

        若当前位置已在墙内（异常/切区落在墙里），放行移动避免卡死。
        """
        if mx == 0 and my == 0:
            return
        if self._blocked(self.x, self.y):
            self.x += mx
            self.y += my
            return
        step = 2.0
        n = max(1, int(math.ceil(max(abs(mx), abs(my)) / step)))
        sx, sy = mx / n, my / n
        for _ in range(n):
            nx = self.x + sx
            if sx and not self._blocked(nx, self.y):
                self.x = nx
            else:
                sx = 0.0
            ny = self.y + sy
            if sy and not self._blocked(self.x, ny):
                self.y = ny
            else:
                sy = 0.0
            if not sx and not sy:
                break

    # ------------------------------------------------------ 绘制
    def _body_surface(self):
        # 代码建模的精细主角（替代原 32x32 圆球精灵）；保留朝向/动画状态机不变
        if getattr(self, "use_fine_hero", True):
            try:
                from src.ui.fine_hero import hero_surface, RENDER_SCALE
                view = getattr(self, "_view", "front") or "front"
                if self.hurt_timer > 0:
                    anim = "hurt"
                elif self.moving:
                    anim = "walk"
                else:
                    anim = "idle"
                frame = int(getattr(self, "_fine_frame", 0)) % 4
                surf = hero_surface(view, anim, frame)
                # 与贴图同尺度体系：assets.size=32 时 1.0，64 时 2.0
                scale = (self._sprite_scale() if hasattr(self, "_sprite_scale") else 1.0) * RENDER_SCALE
                if abs(scale - 1.0) > 1e-3:
                    surf = pygame.transform.smoothscale(
                        surf, (max(1, int(surf.get_width() * scale)),
                               max(1, int(surf.get_height() * scale))))
                return surf
            except Exception:
                pass  # 精细角色不可用时回退原精灵
        if self.animator is None:
            return None
        s = self.animator.surface(None)          # hero 不整体旋转
        if s is None:
            return None
        if self._flip:
            s = self.assets.sprite_flipped(self.animator.key, self.animator.anim, self.animator.idx)
        return s

    def _draw_weapon(self, surface, ox, oy, weapon):
        if weapon is None or self.assets is None:
            return
        key = self.weapon_key(weapon)
        if not key or not self.assets.has_weapon(key):
            return
        anim = "fire" if self.shoot_timer > 0.0 else "idle"
        n = self.assets.weapon_count(key, anim)
        if n <= 0:
            anim, n = "idle", self.assets.weapon_count(key, "idle")
        if n <= 0:
            return
        if anim == "fire" and n > 1:
            idx = 0 if self.shoot_timer > 0.055 else 1
        else:
            idx = 0
        scale = self._sprite_scale() * float(getattr(weapon, "sprite_scale", 1.0) or 1.0)
        (hx, hy), angle_deg = self.gun_pose(weapon)
        surf = self.assets.weapon_frame(key, anim, idx, angle_deg, scale=scale)
        if surf is None:
            return
        surface.blit(surf, surf.get_rect(center=(int(hx - ox), int(hy - oy))))

    def draw(self, surface, ox, oy, weapon=None):
        sx, sy = int(self.x - ox), int(self.y - oy)
        # 1) 身体（独立精灵，缺失时回退色块）
        body = self._body_surface()
        if body is not None:
            surface.blit(body, body.get_rect(center=(sx, sy)))
        else:
            pygame.draw.circle(surface, self.color, (sx, sy), int(self.radius))
            pygame.draw.circle(surface, (40, 50, 60), (sx, sy), int(self.radius), 2)
        # 2) 武器（独立精灵，绕握把旋转到鼠标方向）
        self._draw_weapon(surface, ox, oy, weapon)
        # 3) 晕厥提示
        if self.faint_timer > 0:
            pygame.draw.circle(surface, (255, 60, 60), (sx, sy), int(self.radius + 6), 2)
