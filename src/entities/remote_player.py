"""远端玩家（第四阶段）：复用主角的身体/武器绘制，但不跑任何本地模拟。

为什么复用 `PlayerController`：
- 身体是三视图精灵（front/back/side），这套视角选择逻辑和本地主角必须完全一致，
  否则两个人站在一起时朝向规则会打架；
- 武器绕握把旋转 + 开火帧 + 换弹下沉，全部已经写好，重写一遍只会写出两套 bug。

所以这里只做三件事：
1. 把网络坐标喂进 `PlayerController`（不调用它的 update，避免远端抢本地输入）；
2. 头顶昵称（居中对齐，带专属色描边）；
3. 脚下编号箭头（P2 / P3）——**本地玩家自己脚下不画**，由调用方保证不传自己。
"""

import pygame

from src.entities.player import PlayerController
from src.ui.fonts import get_font


class _GunStub:
    """给 PlayerController._draw_weapon 用的最小武器替身（只需要三个字段）。"""

    __slots__ = ("id", "sprite", "sprite_scale")

    def __init__(self, key, scale=1.0):
        self.id = key
        self.sprite = key
        self.sprite_scale = scale


class RemotePlayer:
    """一个远端玩家的可视化实体。坐标由 `sync.NetPlayer` 插值后写入。"""

    def __init__(self, config, scene, pid, slot, name, color, max_hp=100.0):
        self.pid = pid
        self.slot = int(slot)
        self.name = name or f"P{slot}"
        self.color = tuple(color)
        self.max_hp = float(max_hp)
        self.hp = float(max_hp)
        self.alive = True
        self.weapon_id = None
        self.moving = False
        self.hurt_timer = 0.0
        # 分图探索：不在同一张图的队友不渲染（坐标属于另一张地图）
        self.visible = True

        self.pc = PlayerController(config, scene)
        self.pc.color = self.color
        self.pc.health = self.max_hp
        self.radius = float(getattr(self.pc, "radius", 14.0))
        self._gun = None
        # 名字牌尺寸缓存（render 出来的 surface 每帧重建太浪费）
        self._plate_key = None
        self._plate = None
        self._name_font = get_font(13)
        self._tiny = get_font(11)

    # ------------------------------------------------------------ 网络写入
    def sync(self, net):
        """把 `sync.NetPlayer` 的状态搬进来（每帧调用，必须廉价）。"""
        self.pc.x = net.x
        self.pc.y = net.y
        self.pc.aim_angle = net.aim
        self.hp = net.hp
        self.alive = net.alive and net.hp > 0
        self.moving = net.moving
        if net.shoot_timer > 0:
            self.pc.shoot_timer = max(self.pc.shoot_timer, net.shoot_timer)

    def set_weapon(self, weapon_id):
        if weapon_id and weapon_id != self.weapon_id:
            self.weapon_id = weapon_id
            self._gun = _GunStub(weapon_id, 1.15)

    def flash_hurt(self, seconds=0.16):
        self.pc.hurt_timer = max(self.pc.hurt_timer, seconds)
        self.hurt_timer = max(self.hurt_timer, seconds)

    # ------------------------------------------------------------ 每帧
    def update(self, dt):
        pc = self.pc
        if pc.shoot_timer > 0:
            pc.shoot_timer = max(0.0, pc.shoot_timer - dt)
        if pc.hurt_timer > 0:
            pc.hurt_timer = max(0.0, pc.hurt_timer - dt)
        pc._view, pc._flip = pc._pick_view()
        if pc.animator is not None:
            if not self.alive:
                anim = "idle"
            elif pc.hurt_timer > 0:
                anim = "hurt"
            elif self.moving:
                anim = "walk"
            else:
                anim = "idle"
            pc.animator.play(f"{pc._view}_{anim}")
            pc.animator.update(dt)

    @property
    def x(self):
        return self.pc.x

    @property
    def y(self):
        return self.pc.y

    # ------------------------------------------------------------ 绘制
    def draw(self, surface, ox, oy):
        sx, sy = int(self.pc.x - ox), int(self.pc.y - oy)
        # 脚下编号箭头（贴地，先在身体下面画，避免压住脚）
        self._draw_foot_arrow(surface, sx, sy)
        # 身体 + 武器：阵亡后压暗，但不清空（队友要知道人倒在哪）
        if not self.alive:
            gw = max(48, int(self.radius * 5))
            ghost = pygame.Surface((gw, gw), pygame.SRCALPHA)
            self.pc.draw(ghost, self.pc.x - gw / 2.0, self.pc.y - gw / 2.0, self._gun)
            ghost.set_alpha(115)
            surface.blit(ghost, (sx - gw // 2, sy - gw // 2))
        else:
            self.pc.draw(surface, ox, oy, self._gun)
        # 头顶昵称
        self._draw_nameplate(surface, sx, sy)

    def _draw_foot_arrow(self, surface, sx, sy):
        col = self.color if self.alive else (120, 128, 136)
        base_y = sy + int(self.radius) + 14
        pts = [(sx, base_y - 9), (sx - 7, base_y), (sx + 7, base_y)]
        pygame.draw.polygon(surface, col, pts)
        pygame.draw.polygon(surface, (12, 16, 20), pts, 1)
        tag = self._tiny.render(f"P{self.slot}", True, col)
        surface.blit(tag, tag.get_rect(center=(sx, base_y + 10)))

    def _plate_surface(self, text, col, alpha):
        key = (text, col, alpha)
        if key == self._plate_key and self._plate is not None:
            return self._plate
        t = self._name_font.render(text, True, (232, 240, 248))
        w, h = t.get_width() + 14, t.get_height() + 6
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(surf, (10, 14, 18, int(alpha * 0.78)), surf.get_rect(),
                         border_radius=4)
        pygame.draw.rect(surf, (*col, alpha), surf.get_rect(), 1, border_radius=4)
        surf.blit(t, (7, 3))
        self._plate_key = key
        self._plate = surf
        return surf

    def _draw_nameplate(self, surface, sx, sy):
        col = self.color if self.alive else (110, 116, 124)
        alpha = 235 if self.alive else 150
        plate = self._plate_surface(self.name, col, alpha)
        top = sy - int(self.radius) - (34 if self.alive else 30)
        surface.blit(plate, plate.get_rect(center=(sx, top)))
        if not self.alive:
            dead = self._tiny.render("已阵亡", True, (220, 120, 110))
            surface.blit(dead, dead.get_rect(center=(sx, top - 13)))
