"""运行时日志（环形缓冲 + 全屏滚动面板）。

为什么要有它：联机 + 摄像机这类问题，玩家只能描述「相机不动了」，而到底是
clamp 夹住了、dt 变 0、还是玩家坐标被网络包覆盖，光看画面分不出来。有了
持续滚动的日志，按一下 F8 就能把出事前后几十行翻出来。

设计要点：

- **环形缓冲**：只留最近 `MAX_LINES` 行，永不增长，长时间挂着也不吃内存。
- **分类着色**：SYS / REG / CAM / NET / WPN 用不同颜色，一眼能定位。
- **持续滚动**：面板永远贴着最新一行；新行有几帧高亮，滚动发生时不容易漏看。
- **零依赖**：只用 pygame 画字，不引入 logging 模块（那套 handler 在冻结包里
  容易把 stdout 弄丢）。

日志面板本身不参与任何游戏逻辑，`add()` 只是 append 一个字符串到 deque。
"""

import collections
import time

import pygame

from src.ui.fonts import get_font

# 分类 → 颜色（深色主题下的可读配色）
COLORS = {
    "SYS": (148, 168, 190),
    "REG": (140, 210, 255),
    "CAM": (140, 235, 160),
    "NET": (196, 178, 255),
    "WPN": (255, 208, 130),
    "WARN": (250, 200, 90),
    "ERR": (255, 120, 100),
}


class DebugLog:
    MAX_LINES = 400
    PANEL_LINES = 13

    def __init__(self, max_lines=None):
        self.max_lines = int(max_lines or self.MAX_LINES)
        self.lines = collections.deque(maxlen=self.max_lines)
        self.t0 = time.monotonic()
        self.visible = False
        self._last_stamp = -1.0
        self._font = None
        self._font_title = None
        self._render = getattr(self, "_render", {})
        self._panel = None
        self._panel_size = (0, 0)
        self._render = {}      # (行文本, 颜色) → 已渲染表面
        # 统计：让「有没有在滚动」本身可见
        self.dropped = 0

    # ------------------------------------------------------------ 写入
    def add(self, tag, text):
        """追加一行。tag 决定颜色，同时作为筛选依据（如 'CAM'）。"""
        t = time.monotonic() - self.t0
        self.lines.append((t, str(tag).upper(), str(text)))
        if len(self.lines) == self.max_lines:
            self.dropped += 1

    def info(self, text, tag="SYS"):
        self.add(tag, text)

    def warn(self, text, tag="WARN"):
        self.add(tag, text)

    def err(self, text, tag="ERR"):
        self.add(tag, text)

    # 节流版：同一 key 至少间隔 sec 秒才写一行，避免每帧刷屏
    def every(self, key, sec, text, tag="CAM"):
        now = time.monotonic()
        last = getattr(self, "_throttle", None)
        if last is None:
            last = {}
            self._throttle = last
        if now - last.get(key, 0.0) < float(sec):
            return False
        last[key] = now
        self.add(tag, text)
        return True

    def clear(self):
        self.lines.clear()
        self.dropped = 0

    def toggle(self):
        self.visible = not self.visible
        return self.visible

    # ------------------------------------------------------------ 绘制
    def _ensure_fonts(self):
        if self._font is None:
            self._font = get_font(11)
            self._font_title = get_font(13)

    def _ensure_panel(self, w, h):
        if self._panel is None or self._panel_size != (w, h):
            self._panel = pygame.Surface((w, h), pygame.SRCALPHA)
            self._panel.fill((6, 9, 13, 196))
            pygame.draw.rect(self._panel, (70, 96, 118, 255), (0, 0, w, h), 1)
            self._panel_size = (w, h)
        return self._panel

    def draw(self, surface, sw, sh):
        if not self.visible:
            return
        self._ensure_fonts()
        line_h = 15
        pad = 9
        rows = list(self.lines)[-self.PANEL_LINES:]
        # 高度随行数自适应（至少 8 行）：刚开局只有两三行时不会留一大块空面板
        n = max(5, len(rows))
        w = min(500, sw - 56)
        h = pad * 2 + 20 + line_h * n
        # 放右下角偏上：避开屏幕中央（玩家视野）、左上（盖格计数器）、
        # 右上（小地图）与左下（生命/污染条），设置界面那里也是空的
        x = max(12, sw - w - 24)
        y = max(70, sh - h - 250)
        panel = self._ensure_panel(w, h)
        surface.blit(panel, (x, y))

        # 标题行：显示总量与丢弃数，确认它真的在滚
        head = f"运行日志  {len(self.lines)}/{self.max_lines}"
        if self.dropped:
            head += f"  (已滚出 {self.dropped})"
        head += "   F8 关闭"
        surface.blit(self._font_title.render(head, True, (150, 190, 220)),
                     (x + pad, y + 5))
        pygame.draw.line(surface, (48, 62, 78),
                         (x + pad, y + 22), (x + w - pad, y + 22))

        now = time.monotonic() - self.t0
        base_y = y + h - pad - line_h * len(rows) + 2
        for i, (t, tag, text) in enumerate(rows):
            col = COLORS.get(tag, (170, 180, 190))
            # 最近 0.6 秒内的行加亮，滚动更快时也抓得住
            if now - t < 0.6:
                col = tuple(min(255, c + 40) for c in col)
            stamp = f"{int(t // 60):02d}:{t % 60:05.2f}"
            line = f"{stamp} {tag:<4} {text}"[:86]
            surface.blit(self._text(line, col), (x + pad, base_y + i * line_h))

    def _text(self, line, col):
        """渲染结果缓存：日志行内容不变时每帧复用，不重复 render。"""
        key = (line, col)
        surf = self._render.get(key)
        if surf is None:
            if len(self._render) > 900:
                self._render.clear()
            surf = self._font.render(line, True, col)
            self._render[key] = surf
        return surf
