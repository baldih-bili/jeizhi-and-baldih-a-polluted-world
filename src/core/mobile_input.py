"""移动端触屏控制层（pygame-ce / Android）。

设计原则：**不碰游戏逻辑**，只把触摸翻译成现有输入管线认识的东西：

- 左半屏虚拟摇杆 → 每帧 ``axis`` 由 ``GameManager.update_world`` 合入 ``input_state``；
- 右半屏拖动 → 写 ``aim``（像素坐标，走 screen_to_world 换算）；
- 右下「火」键 / 右半屏按住 → ``fire=True``，由 ``GameManager`` 与鼠标左键取或；
- 「换/交/枪/扫/冲/背包/暂停」→ 合成 ``KEYDOWN``（复用 Keymap）/ ``MOUSEWHEEL`` 事件；
- 其它区域触摸 → 合成 ``MOUSEBUTTONDOWN/MOTION/UP``，菜单、拖拽机关等无需改动。

pygame-ce 在 Android 上的 FINGER* 事件 ``x/y`` 是 **0~1 归一化**；
桌面测试若直接给像素坐标（>1）本模块也能识别。
"""

import sys
from collections import deque

import pygame

try:
    _FINGER_DOWN = pygame.FINGERDOWN
    _FINGER_MOTION = pygame.FINGERMOTION
    _FINGER_UP = pygame.FINGERUP
except AttributeError:  # 极老的 pygame 构建
    _FINGER_DOWN = _FINGER_MOTION = _FINGER_UP = -1


def is_touch_platform():
    """Android / iOS 自动开启；桌面可用 settings.json 的 touch.force 强制打开做测试。"""
    return sys.platform in ("android", "ios")


def _key_event(key):
    return pygame.event.Event(pygame.KEYDOWN, key=key, unicode="", mod=0,
                              scancode=0, window=None)


class TouchControls:
    """每局一个实例，由 GameManager 持有。所有方法在主线程调用。"""

    def __init__(self, size, keymap=None, force=False, enabled=None):
        self.sw, self.sh = int(size[0]), int(size[1])
        self.keymap = keymap
        self.enabled = is_touch_platform() if enabled is None else bool(enabled)
        if force:
            self.enabled = True

        self.stick_id = None
        self.stick_origin = (0.0, 0.0)
        self.axis = (0.0, 0.0)
        self.stick_radius = max(64.0, min(self.sw, self.sh) * 0.13)

        self.aim_id = None
        self.aim = None                 # 逻辑屏幕像素坐标 or None
        self._fire_ids = set()          # 同时按住「火」键和右半屏都算开火
        self._sprint_ids = set()

        self._button_ids = {}           # finger_id -> 按钮名
        self._events = deque()          # 本帧合成事件（process 返回后由 GameManager post）

        self.buttons = self._layout()
        self._font = None
        self._panel = None

    # ------------------------------------------------------------ 布局
    def _layout(self):
        w, h = self.sw, self.sh
        stick = (max(110.0, w * 0.11), h - max(125.0, h * 0.19))
        return {
            "fire":     {"pos": (w - max(84.0, w * 0.068), h - max(80.0, h * 0.12)),
                         "r": max(50.0, h * 0.085), "label": "火", "kind": "fire"},
            "reload":   {"pos": (w - max(205.0, w * 0.16), h - max(44.0, h * 0.065)),
                         "r": 34.0, "label": "换", "kind": "action", "action": "reload"},
            "weapon":   {"pos": (w - max(120.0, w * 0.095), h - max(185.0, h * 0.26)),
                         "r": 34.0, "label": "枪", "kind": "wheel"},
            "interact": {"pos": (w - max(218.0, w * 0.17), h - max(145.0, h * 0.20)),
                         "r": 36.0, "label": "交", "kind": "action", "action": "interact"},
            "scan":     {"pos": (w - max(292.0, w * 0.23), h - max(90.0, h * 0.13)),
                         "r": 30.0, "label": "扫", "kind": "action", "action": "scan"},
            "sprint":   {"pos": (stick[0] + self.stick_radius + 46.0,
                                 stick[1] - self.stick_radius * 0.85),
                         "r": 32.0, "label": "冲", "kind": "sprint"},
            "inventory":{"pos": (w * 0.62, 46.0), "r": 28.0, "label": "包",
                         "kind": "action", "action": "inventory"},
            "pause":    {"pos": (w - 46.0, 46.0), "r": 28.0, "label": "Ⅱ",
                         "kind": "action", "action": "pause"},
        }

    @property
    def stick_center(self):
        w, h = self.sw, self.sh
        return (max(110.0, w * 0.11), h - max(125.0, h * 0.19))

    @property
    def fire(self):
        return bool(self._fire_ids)

    @property
    def sprint(self):
        return bool(self._sprint_ids)

    # ------------------------------------------------------------ 工具
    @staticmethod
    def _finger_id(event):
        return getattr(event, "finger_id", getattr(event, "touch_id", 0))

    def _pos(self, event):
        x = float(getattr(event, "x", 0.5))
        y = float(getattr(event, "y", 0.5))
        # 归一化坐标 0~1；>1 视为桌面合成事件的像素坐标
        if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
            return x * self.sw, y * self.sh
        return x, y

    def _hit_button(self, x, y):
        for name, b in self.buttons.items():
            bx, by = b["pos"]
            if (x - bx) ** 2 + (y - by) ** 2 <= (b["r"] + 10.0) ** 2:
                return name
        return None

    def _action_event(self, action):
        """用 Keymap 找配置里的键位，合成 KEYDOWN；找不到就返回 None。"""
        if self.keymap is not None:
            codes = self.keymap.codes(action)
            if codes:
                key = next(iter(codes))
                if isinstance(key, int):
                    return _key_event(key)
        return None

    def release_all(self):
        """界面切换 / 退出时清空按住状态，避免「手指松开事件丢了→一直开火」。"""
        self.stick_id = None
        self.aim_id = None
        self.aim = None
        self.axis = (0.0, 0.0)
        self._fire_ids.clear()
        self._sprint_ids.clear()
        self._button_ids.clear()

    # ------------------------------------------------------------ 事件
    def process(self, event):
        """处理一个 FINGER* 事件，返回本帧要 post 的合成事件列表。"""
        if not self.enabled:
            return []
        if event.type not in (_FINGER_DOWN, _FINGER_MOTION, _FINGER_UP):
            return []

        pid = self._finger_id(event)
        x, y = self._pos(event)
        out = []
        if event.type == _FINGER_DOWN:
            name = self._hit_button(x, y)
            if name:
                self._button_ids[pid] = name
                kind = self.buttons[name]["kind"]
                if kind == "fire":
                    self._fire_ids.add(pid)
                elif kind == "sprint":
                    self._sprint_ids.add(pid)
                elif kind == "wheel":
                    out.append(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=1))
                elif kind == "action":
                    ev = self._action_event(self.buttons[name]["action"])
                    if ev is not None:
                        out.append(ev)
                return out
            cx, cy = self.stick_center
            in_stick = (x < self.sw * 0.42 and y > self.sh * 0.30
                        and (x - cx) ** 2 + (y - cy) ** 2 <= (self.stick_radius * 1.5) ** 2)
            if in_stick and self.stick_id is None:
                self.stick_id = pid
                self.stick_origin = (x, y)
                return out
            # 其余区域：瞄准 + 开火 + 菜单点击（合成鼠标）
            self.aim_id = pid
            self.aim = (x, y)
            self._fire_ids.add(pid)
            out.append(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1,
                                          pos=(x, y), touch=True))
            return out

        if event.type == _FINGER_MOTION:
            if pid == self.stick_id:
                dx, dy = x - self.stick_origin[0], y - self.stick_origin[1]
                r = (dx * dx + dy * dy) ** 0.5
                if r > self.stick_radius:
                    dx *= self.stick_radius / r
                    dy *= self.stick_radius / r
                nx, ny = dx / self.stick_radius, dy / self.stick_radius
                if abs(nx) < 0.16:
                    nx = 0.0
                if abs(ny) < 0.16:
                    ny = 0.0
                self.axis = (max(-1.0, min(1.0, nx)), max(-1.0, min(1.0, ny)))
            elif pid == self.aim_id:
                self.aim = (x, y)
                out.append(pygame.event.Event(pygame.MOUSEMOTION, pos=(x, y),
                                              rel=(0, 0), buttons=(0, 0, 0)))
            return out

        # FINGERUP
        name = self._button_ids.pop(pid, None)
        if name:
            self._fire_ids.discard(pid)
            self._sprint_ids.discard(pid)
            return out
        if pid == self.stick_id:
            self.stick_id = None
            self.axis = (0.0, 0.0)
            return out
        if pid == self.aim_id:
            self.aim_id = None
            self.aim = None
            self._fire_ids.discard(pid)
            out.append(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1,
                                          pos=(x, y), touch=True))
        return out

    # ------------------------------------------------------------ 绘制
    def draw(self, surface, playing=False):
        if not self.enabled or not playing:
            return
        if self._panel is None or self._panel.get_size() != (self.sw, self.sh):
            self._panel = pygame.Surface((self.sw, self.sh), pygame.SRCALPHA)
        p = self._panel
        p.fill((0, 0, 0, 0))
        cx, cy = self.stick_center
        r = self.stick_radius
        pygame.draw.circle(p, (180, 210, 230, 42), (int(cx), int(cy)), int(r), 2)
        pygame.draw.circle(p, (12, 20, 26, 110), (int(cx), int(cy)), int(r - 2))
        ax, ay = self.axis
        if ax or ay:
            pygame.draw.circle(p, (120, 235, 190, 150),
                               (int(cx + ax * r * 0.62), int(cy + ay * r * 0.62)),
                               int(r * 0.34))
        for name, b in self.buttons.items():
            x, y = b["pos"]
            active = ((name == "fire" and self.fire)
                      or (name == "sprint" and self.sprint))
            color = (160, 220, 180, 105) if active else (180, 200, 215, 62)
            pygame.draw.circle(p, color, (int(x), int(y)), int(b["r"]))
            pygame.draw.circle(p, (235, 245, 250, 105), (int(x), int(y)),
                               int(b["r"]), 2)
            if self._font is None:
                self._font = pygame.font.Font(None, max(18, int(b["r"] * 0.72)))
            txt = self._font.render(b["label"], True, (245, 250, 255))
            rect = txt.get_rect(center=(int(x), int(y)))
            p.blit(txt, rect)
        surface.blit(p, (0, 0))
