# SPDX-License-Identifier: MIT
# 本文件为原创新增代码，许可见 LICENSE.MIT.txt；项目其余部分见 LICENSE / HBM_LICENSE.txt。
"""角色头顶提示系统 —— 对齐《余影》(Lingering Shadow) 的引导机制。

逆向参考（仅机制，美术资源全部程序化生成，不使用上游任何贴图）：
  TipSpawnpoint   挂在角色身上的头顶生成点（局部 Y≈20px）
  TipTrigger      tipNo / hideDelay / nextAction 触发与定时隐藏
  UIPlayerTip     按场景分组管理 tip ID（scene000Tips / main_findZhiqing_a_OnTip ...）
  UITips          ShowTipByNo / HideAllTips / spawnpoint
  UIDialogTextBar typingSpeed 打字机逐字显示
  TQTutorial_Flicker  flickerCount / flickerSpeed / minAlpha 闪烁强调
  TQTutorial_Move     targets / moveSpeed / stayDuration 移动指向

配置来自 data/player_tips.json：
  {
    "head_offset": 44,
    "groups": {
      "training_sim": [
        {"id":"move", "text":"...", "trigger":{"type":"always"}, "hide_delay":0,
         "style":{"flicker":true,"arrow":true,"key":"WASD"}}
      ]
    }
  }
trigger.type: always | region | flag | step
"""
from __future__ import annotations
import math
import pygame
from src.ui.fonts import get_font

_FONT = None
_FONT_KEY = None
_FONT_SMALL = None
_ICON_CACHE = {}


def _fonts():
    global _FONT, _FONT_KEY, _FONT_SMALL
    if _FONT is None:
        _FONT = get_font(15)
        _FONT_KEY = get_font(11)
        _FONT_SMALL = get_font(11)
    return _FONT, _FONT_KEY, _FONT_SMALL


# ---------------------------------------------------------------- 图标程序化生成
def _rounded_frame(w, h, color, border, radius=4, fill=(28, 22, 14, 220)):
    """橙色圆角框（对应余影 ButtonPrompt）。"""
    s = pygame.Surface((w, h), pygame.SRCALPHA)
    pygame.draw.rect(s, fill, (0, 0, w, h), border_radius=radius)
    pygame.draw.rect(s, color, (0, 0, w, h), border, border_radius=radius)
    return s


def _down_arrow(size, color):
    """下指三角（对应余影 UIDialogArrow）：指向头顶目标。"""
    s = pygame.Surface((size, size), pygame.SRCALPHA)
    pygame.draw.polygon(s, color, [(1, 0), (size - 1, 0), (size // 2, size - 1)])
    return s


def _keycap(text, font, color=(255, 176, 72)):
    """按键小框（WASD / E / R 等）。"""
    tw, th = font.size(text)
    w, h = tw + 12, th + 8
    s = pygame.Surface((w, h), pygame.SRCALPHA)
    pygame.draw.rect(s, (20, 16, 12, 230), (0, 0, w, h), border_radius=3)
    pygame.draw.rect(s, color, (0, 0, w, h), 2, border_radius=3)
    s.blit(font.render(text, True, color), (6, 4))
    return s


def _icon(key, kind, arg, color):
    ck = (key, kind, arg, color)
    if ck in _ICON_CACHE:
        return _ICON_CACHE[ck]
    f, fk, _ = _fonts()
    if kind == "key":
        img = _keycap(arg, fk, color)
    else:
        img = None
    _ICON_CACHE[ck] = img
    return img


class TipBody:
    """一条正在显示的头顶提示（余影 TipTrigger + TipBody）。"""

    def __init__(self, tip_id, cfg):
        self.id = tip_id
        self.text = str(cfg.get("text", ""))
        self.key = str(cfg.get("key", ""))          # 按键提示（WASD/E/R...）
        self.hide_delay = float(cfg.get("hide_delay", 0))  # 0=常驻直到 hide()
        style = cfg.get("style") or {}
        # 顶层的 flicker/key/hide_delay 与 style 内等价（show_text 直接用顶层参数）
        if "flicker" in cfg:
            style = dict(style)
            style["flicker"] = cfg["flicker"]
        if "flicker_speed" in cfg:
            style = dict(style); style["flicker_speed"] = cfg["flicker_speed"]
        if "min_alpha" in cfg:
            style = dict(style); style["min_alpha"] = cfg["min_alpha"]
        self.flicker = bool(style.get("flicker", False))
        self.flicker_speed = float(style.get("flicker_speed", 4.0))
        self.min_alpha = float(style.get("min_alpha", 0.35))
        self.arrow = bool(style.get("arrow", True))
        self.typing_speed = float(style.get("typing_speed", 28))  # 字/秒
        self.move = bool(style.get("move", False))
        self.stay_duration = float(style.get("stay_duration", 0))
        # 状态
        self.age = 0.0
        self.chars = 0.0
        self.dead = False
        self.move_phase = 0.0

    @property
    def shown_text(self):
        return self.text[:int(self.chars)]

    def update(self, dt):
        self.age += dt
        self.chars = min(len(self.text), self.chars + self.typing_speed * dt)
        if self.hide_delay > 0 and self.age >= self.hide_delay:
            self.dead = True
        if self.move:
            self.move_phase = (self.move_phase + dt * 1.6) % 2.0

    def alpha(self):
        if not self.flicker:
            return 1.0
        wave = (math.sin(self.age * self.flicker_speed * math.pi) + 1.0) / 2.0
        return self.min_alpha + (1.0 - self.min_alpha) * wave

    def raise_offset(self):
        """移动引导：提示框轻微上下浮动，模拟余影 TQTutorial_Move 的目标移动。"""
        if not self.move:
            return 0.0
        return math.sin(self.move_phase * math.pi) * 6.0


class PlayerTipSystem:
    """头顶提示管理器（余影 UIPlayerTip + UITips）。

    - show(id) / show_text(id, text)：按 ID 显示（同 ID 刷新，不重复）
    - hide(id) / hide_all()
    - set_group(name)：切换当前场景提示组
    - update(dt, ctx)：打字机推进 + hideDelay 到期清理
    - draw(view, cam_offset, player)：画在角色头顶，随角色/镜头移动
    """

    ORANGE = (255, 168, 60)
    ORANGE_DIM = (198, 122, 40)

    def __init__(self, config=None):
        self.groups = {}
        self.head_offset = 44
        self.active = []
        self.current_group = None
        self.tip_defs = {}
        self._seen = set()
        self._hit_rects = []      # 本帧每条提示的 (tip_id, 关闭箭头矩形)，供点击检测
        self.load(config)

    def load(self, config):
        raw = (config or {}).get("player_tips.json") or {}
        self.head_offset = float(raw.get("head_offset", 44))
        groups = raw.get("groups") or {}
        self.groups = groups
        # 展平所有 tip 定义（按组名前缀隔离 id）
        self.tip_defs = {}
        for gname, tips in groups.items():
            for t in tips or []:
                tid = str(t.get("id", ""))
                self.tip_defs[(gname, tid)] = t
        # 无组名前缀的默认查找表（show 时可省略组名）
        self._flat = {}
        for (gname, tid), t in self.tip_defs.items():
            self._flat.setdefault(tid, (gname, t))

    # -------------------------------------------------------------- 生命周期
    def reset(self):
        self.active.clear()
        self.current_group = None
        self._seen.clear()

    def set_group(self, name):
        if name != self.current_group:
            self.hide_all()
            self.current_group = name

    # -------------------------------------------------------------- 显示控制
    def show(self, tip_id, group=None, override_text=None):
        """按 ID 显示提示（余影 ShowTipByNo）。同 ID 已存在则刷新。"""
        g = group or self.current_group
        cfg = None
        if g is not None and (g, tip_id) in self.tip_defs:
            cfg = self.tip_defs[(g, tip_id)]
        elif tip_id in self._flat:
            g, cfg = self._flat[tip_id]
        if cfg is None:
            cfg = {"text": str(tip_id)}
        if override_text is not None:
            cfg = dict(cfg)
            cfg["text"] = str(override_text)
        # 同 ID 存在则重置，否则新建
        for b in self.active:
            if b.id == tip_id:
                b.__init__(tip_id, cfg)
                return b
        b = TipBody(tip_id, cfg)
        self.active.append(b)
        return b

    def show_text(self, tip_id, text, **kwargs):
        """直接以文本显示（教学步骤驱动用）。"""
        cfg = dict(kwargs)
        cfg["text"] = str(text)
        for b in self.active:
            if b.id == tip_id:
                b.__init__(tip_id, cfg)
                return b
        b = TipBody(tip_id, cfg)
        self.active.append(b)
        return b

    def hide(self, tip_id):
        self.active = [b for b in self.active if b.id != tip_id]

    def hide_all(self):
        self.active.clear()

    def handle_click(self, pos):
        """点击跳动的关闭箭头 → 关掉该提示。返回是否命中。

        没有点击处理时，hide_delay=0 的提示（如教学 act 提示）只能靠代码 hide，
        玩家盯着看却无法手动关掉。这里给每条提示右下角一个可点的小箭头。
        """
        x, y = pos
        for tid, rect in self._hit_rects:
            r = pygame.Rect(rect)
            if r.collidepoint((x, y)):
                self.hide(tid)
                return True
        return False

    def has(self, tip_id):
        return any(b.id == tip_id for b in self.active)

    def _active_text(self, tip_id):
        """当前活动提示的完整文本（用于判断是否变化，避免每帧重置打字机）。"""
        for b in self.active:
            if b.id == tip_id:
                return b.text
        return None

    # -------------------------------------------------------------- 每帧
    def update(self, dt):
        for b in self.active:
            b.update(dt)
        self.active = [b for b in self.active if not b.dead]

    # -------------------------------------------------------------- 渲染
    def draw(self, view, cam_offset, player):
        """画所有活动提示。cam_offset=(ox,oy)；角色头顶由 head_offset 决定。"""
        self._hit_rects = []
        if not self.active:
            return
        ox, oy = cam_offset
        px = int(player.x - ox)
        py = int(player.y - oy)
        font, fk, small = _fonts()
        vw = view.get_width()

        # 多条提示垂直堆叠（像余影多个 tip 同时挂头顶）
        for i, b in enumerate(self.active):
            alpha = b.alpha()
            text = b.shown_text
            lines = self._wrap(text, 16) or [""]
            line_h = 19
            pad_x, pad_y = 10, 7
            key_icon = _icon(b.id, "key", b.key, self.ORANGE) if b.key else None
            key_w = key_icon.get_width() + 6 if key_icon else 0
            tw = max(font.size(ln)[0] for ln in lines)
            w = max(64, tw + pad_x * 2 + key_w)
            h = len(lines) * line_h + pad_y * 2 + 12

            # TipSpawnpoint：角色头顶 + 浮动偏移 + 堆叠偏移
            lift = self.head_offset + int(b.raise_offset()) + i * (h + 8)
            bx = px - w // 2
            by = py - lift - h
            bx = max(4, min(vw - w - 4, bx))
            by = max(4, by)

            surf = pygame.Surface((w, h + 12), pygame.SRCALPHA)
            a = int(255 * alpha)
            # 橙色圆角框（余影 ButtonPrompt 风格）
            pygame.draw.rect(surf, (24, 18, 12, int(220 * alpha)), (0, 0, w, h), border_radius=4)
            pygame.draw.rect(surf, (*self.ORANGE, a), (0, 0, w, h), 2, border_radius=4)
            # 下指箭头（余影 UIDialogArrow），指向角色
            if b.arrow:
                mid = w // 2
                pygame.draw.polygon(surf, (*self.ORANGE, a),
                                    [(mid - 6, h - 1), (mid + 6, h - 1), (mid, h + 10)])
            # 文字
            yy = pad_y
            for ln in lines:
                surf.blit(font.render(ln, True, (250, 244, 230)), (pad_x, yy))
                yy += line_h
            # 按键提示（右上角小框）
            if key_icon:
                surf.blit(key_icon, (w - key_icon.get_width() - 5, 3))
            # 可点击关闭箭头：右下角，随年龄上下跳动，提示可手动关掉
            arrow_w = 14
            jump = int(math.sin(b.age * 4.0) * 2)   # 跳动 ±2px
            arrow_rect = pygame.Rect(w - arrow_w - 2, h - 15 + jump, arrow_w, 14)
            pygame.draw.polygon(
                surf, (*self.ORANGE, a),
                [(arrow_rect.left, arrow_rect.top),
                 (arrow_rect.right, arrow_rect.top),
                 (arrow_rect.centerx, arrow_rect.bottom)])
            view.blit(surf, (bx, by))
            # 记录屏幕坐标供点击检测（含一个稍大的点击热区）
            hit = pygame.Rect(bx + arrow_rect.left - 5, by + arrow_rect.top - 5,
                              arrow_rect.width + 10, arrow_rect.height + 10)
            self._hit_rects.append((b.id, hit))

    @staticmethod
    def _wrap(text, max_chars):
        out = []
        for raw in str(text).split("\n"):
            if not raw:
                out.append("")
                continue
            while len(raw) > max_chars:
                out.append(raw[:max_chars])
                raw = raw[max_chars:]
            out.append(raw)
        return out or [""]
