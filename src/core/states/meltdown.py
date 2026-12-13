"""反应堆熔毁专属演出（不可跳过）。

进入条件：`reactor` 的熔毁倒计时归零（或 F7 调试键）。整个过场约 14 秒，
分五个节拍：

    0.0 ~ 2.0   游戏画面快速变黑 + 警告字
    2.0 ~ 5.0   切到反应堆腔室，核心光球持续膨胀（白蓝 → 橙红）
    5.0 ~ 6.0   光球剧烈坍缩，画面压暗
    6.0 ~ 8.0   冲击波环 + 黑洞（紫红光晕），镜头剧震
    8.0 ~ 10.5  中心白点 → 爆炸白屏 → 白屏褪去
    10.5 ~ 14.2 黑屏打字机墓志铭 → 结算

设计约束：
- `update_world = False`，世界里的一切（敌人、辐射、反应堆计时）全部冻结。
- `handle_event` 一律吞掉事件，ESC / Enter 都跳不过去。
- 所有数值在 `data/meltdown_cinematic.json`，本文件不写死时间与颜色。
- 绘制全部在这个状态内部生成，不复用世界渲染：熔毁时场地可能已经崩了，
  与其去调世界层，不如给演出一个独立舞台（也保证 HUD 100% 不出现）。
"""

import math

import pygame

from src.core.game_state import State, GameState
from src.ui.fonts import get_font


def _clamp01(v):
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)


def _lerp(a, b, t):
    return a + (b - a) * t


def _lerp_col(a, b, t):
    return (int(_lerp(a[0], b[0], t)),
            int(_lerp(a[1], b[1], t)),
            int(_lerp(a[2], b[2], t)))


def _ease_out(p):
    """易出：起步快、收尾慢。"""
    p = _clamp01(p)
    return 1.0 - (1.0 - p) ** 3


def _ease_in(p):
    """易入：起步慢、收尾快（坍缩用）。"""
    p = _clamp01(p)
    return p ** 2.4


def _smooth(p):
    p = _clamp01(p)
    return p * p * (3.0 - 2.0 * p)


class MeltdownCinematicState(State):
    """熔毁过场。全局只注册一个实例，`on_enter` 负责重置时间轴。"""

    update_world = False

    def __init__(self, game):
        super().__init__(game)
        self.cfg = {}
        self.t = 0.0
        self.total = 14.2
        self.tl = {}
        self.done = False

        self.font_warn = get_font(30)
        self.font_epi = get_font(26)
        self.font_small = get_font(14)

        self._snapshot = None      # 进入瞬间的世界画面（不含 HUD）
        self._bg = None            # 腔室背景（预渲染）
        self._vignette = None      # 暗角
        self._glow = None          # 白色径向辉光（按需求缩放）
        self._glow_cache = {}      # (直径, 量化颜色) → 已缩放/已染色的辉光
        self._fx = None            # 整屏 alpha 画布（冲击波环用）
        self._veil = None          # 整屏纯黑幕（压暗/淡出用，带 alpha）
        self._played = set()       # 已触发过的一次性音效

    # ------------------------------------------------------------ 进入
    def on_enter(self, prev_state=None):
        g = self.game
        self.cfg = g.config.get("meltdown_cinematic.json") or {}
        self.tl = self.cfg.get("timeline", {}) or {}
        self.total = float(self.cfg.get("total", 14.2))
        self.t = 0.0
        self.done = False
        self._played = set()

        # 进入瞬间的「上一帧」：先按世界层画一遍再拷，这样 HUD 天然不在里面
        self._snapshot = None
        try:
            g.draw_world()
            self._snapshot = g.screen.copy()
        except Exception:
            self._snapshot = None

        # 停掉所有循环声（警报 / 嗡鸣 / BGM / 环境层），演出自己发声。
        # 但**熔毁主题曲要留下**：它是从倒计时一路播过来的，演出开头不能断。
        try:
            g.audio.stop_all(keep_special=True)
            g.audio.set_special_music("meltdown", True)   # F7 调试直接进来时也能起播
        except Exception:
            pass

        self._glow_cache = {}
        self._build_glow()
        self._build_background()

    def handle_event(self, event):
        # 不可跳过：所有输入全部吞掉（QUIT 在 GameManager 里先处理，不受影响）
        return True

    # ------------------------------------------------------------ 预渲染
    def _build_glow(self):
        """128×128 的白色径向渐变，运行时缩放到需要的大小再染色。"""
        n = 128
        s = pygame.Surface((n, n), pygame.SRCALPHA)
        half = n / 2.0
        for i in range(int(half), 0, -1):
            f = i / half
            if f <= 0.30:
                a = 255
            else:
                a = int(255.0 * (1.0 - (f - 0.30) / 0.70) ** 2.0)
            pygame.draw.circle(s, (255, 255, 255, a),
                               (int(half), int(half)), i)
        self._glow = s

    def _build_vignette(self, w, h):
        v = pygame.Surface((w, h), pygame.SRCALPHA)
        steps = 90
        for i in range(steps):
            a = int(200.0 * (1.0 - i / float(steps)) ** 2.6)
            if a <= 0:
                continue
            rect = pygame.Rect(i, i, w - i * 2, h - i * 2)
            if rect.w <= 0 or rect.h <= 0:
                break
            pygame.draw.rect(v, (0, 0, 0, a), rect, width=1)
        return v

    def _build_background(self):
        """反应堆腔室：灰暗几何体 + 管道柱 + 底部 hazard 条。

        只在进入时画一次，之后整场复用（慢速淡入靠 set_alpha）。
        """
        g = self.game
        w, h = int(g.sw), int(g.sh)
        ch = self.cfg.get("chamber", {}) or {}
        wall = tuple(ch.get("wall", [46, 48, 56]))
        wall_dark = tuple(ch.get("wall_dark", [28, 30, 36]))
        floor = tuple(ch.get("floor", [24, 26, 32]))
        pipe = tuple(ch.get("pipe", [58, 62, 72]))
        pipe_hi = tuple(ch.get("pipe_hi", [96, 102, 116]))
        hazard = tuple(ch.get("hazard", [176, 138, 42]))

        bg = pygame.Surface((w, h))
        bg.fill(wall_dark)

        # 后墙：一层更亮的板 + 竖向拼缝
        pygame.draw.rect(bg, wall, pygame.Rect(0, int(h * 0.10), w, int(h * 0.62)))
        for x in range(0, w, 132):
            pygame.draw.line(bg, (wall[0] - 12, wall[1] - 12, wall[2] - 12),
                             (x, int(h * 0.10)), (x, int(h * 0.72)), 2)
        # 后墙上的横向加强梁
        for y in (int(h * 0.18), int(h * 0.44), int(h * 0.68)):
            pygame.draw.line(bg, (wall[0] + 8, wall[1] + 8, wall[2] + 8),
                             (0, y), (w, y), 3)

        # 核心基座：两道同心圆环（腔室的「坑」）
        cx, cy = w // 2, int(h * 0.52)
        for r, col, wd in ((int(min(w, h) * 0.34), (wall[0] - 8,) * 3, 4),
                           (int(min(w, h) * 0.26), (wall[0] + 14, wall[1] + 14, wall[2] + 16), 3),
                           (int(min(w, h) * 0.19), wall_dark, 8)):
            pygame.draw.circle(bg, col, (cx, cy), r, wd)
        # 基座上的径向支撑肋
        for i in range(12):
            ang = i * math.pi / 6.0
            r0 = int(min(w, h) * 0.26)
            r1 = int(min(w, h) * 0.34)
            pygame.draw.line(bg, (wall[0] + 6, wall[1] + 6, wall[2] + 8),
                             (cx + math.cos(ang) * r0, cy + math.sin(ang) * r0),
                             (cx + math.cos(ang) * r1, cy + math.sin(ang) * r1), 4)

        # 地面
        pygame.draw.rect(bg, floor, pygame.Rect(0, int(h * 0.72), w, int(h * 0.28)))
        pygame.draw.line(bg, (floor[0] + 18, floor[1] + 18, floor[2] + 20),
                         (0, int(h * 0.72)), (w, int(h * 0.72)), 3)
        for i in range(1, 9):     # 透视地砖
            y = int(h * 0.72) + int((h * 0.28) * (i / 9.0) ** 1.5)
            pygame.draw.line(bg, (floor[0] + 12, floor[1] + 12, floor[2] + 14),
                             (0, y), (w, y), 1)

        # 立柱（I 字钢剪影）：两侧各两根，避开中心
        cols = int(ch.get("columns", 5))
        for i in range(cols):
            x = int(w * (0.08 + 0.84 * i / max(1, cols - 1)))
            if abs(x - cx) < min(w, h) * 0.22:
                continue
            cw = 46
            top, bot = int(h * 0.06), int(h * 0.78)
            pygame.draw.rect(bg, (wall[0] - 14, wall[1] - 14, wall[2] - 12),
                             pygame.Rect(x - cw // 2, top, cw, bot - top))
            pygame.draw.rect(bg, (wall[0] + 6, wall[1] + 6, wall[2] + 8),
                             pygame.Rect(x - cw // 2, top, 6, bot - top))
            pygame.draw.rect(bg, wall_dark,
                             pygame.Rect(x - cw // 2 - 6, top - 10, cw + 12, 12))

        # 管道：两侧竖管 + 弯头，带高光
        pipes = int(ch.get("pipes", 4))
        for i in range(pipes):
            x = int(w * (0.05 + 0.30 * (i // 2)) + (i % 2) * 26)
            if i >= 2:
                x = w - x - 22
            top, bot = int(h * 0.02), int(h * 0.76)
            pygame.draw.rect(bg, pipe, pygame.Rect(x, top, 22, bot - top))
            pygame.draw.rect(bg, pipe_hi, pygame.Rect(x + 3, top, 4, bot - top))
            for y in range(top + 40, bot, 96):
                pygame.draw.rect(bg, (pipe[0] + 16, pipe[1] + 16, pipe[2] + 18),
                                 pygame.Rect(x - 3, y, 28, 8))

        # 底部 hazard 警戒条
        band = pygame.Rect(0, int(h * 0.88), w, 26)
        pygame.draw.rect(bg, (22, 22, 26), band)
        step = 26
        for i in range(-1, w // step + 2):
            pts = [(i * step, band.bottom), (i * step + step // 2, band.top),
                   (i * step + step, band.top), (i * step + step // 2, band.bottom)]
            pygame.draw.polygon(bg, hazard, pts)

        self._bg = bg
        self._vignette = self._build_vignette(w, h)
        self._fx = pygame.Surface((w, h), pygame.SRCALPHA)
        self._veil = pygame.Surface((w, h))
        self._veil.fill((0, 0, 0))

    # ------------------------------------------------------------ 更新
    def update(self, dt):
        self.t += dt
        tl = self.tl
        # 一次性音效：到点就响，每场只响一次
        cues = (
            ("rumble", float(tl.get("chamber_in", 2.0)), "rumble"),
            ("implode", float(tl.get("expand_end", 5.0)), "implode"),
            ("shock", float(tl.get("hole_in", 6.0)), "shock"),
            ("blast", float(tl.get("blast", 8.5)), "blast"),
            ("tinnitus", float(tl.get("blast", 8.5)) + 0.12, "tinnitus"),
        )
        sfx = self.cfg.get("sfx", {}) or {}
        for key, at, name in cues:
            if self.t >= at and key not in self._played:
                self._played.add(key)
                self.game.audio.play(sfx.get(name, name))

        if not self.done and self.t >= self.total:
            self.done = True
            self._finish()

    def _finish(self):
        g = self.game
        g.reactor.meltdown = True
        try:
            g.trigger_ending("meltdown")
        except Exception:
            g.machine.change(GameState.MENU)

    # ------------------------------------------------------------ 绘制
    def _glow_at(self, radius, color):
        """取一张已缩放 + 已染色的辉光（按尺寸/颜色量化后缓存）。

        熔毁演出里光球每帧都在变大小和颜色，逐帧 smoothscale 太浪费；
        尺寸量化到 6px、颜色量化到 10 级，肉眼看不出台阶，缓存命中率很高。
        """
        if self._glow is None or radius < 1.0:
            return None
        q = max(4, int(radius) // 3 * 3)
        key = (q, color[0] // 10, color[1] // 10, color[2] // 10)
        s = self._glow_cache.get(key)
        if s is None:
            size = max(2, q * 2)
            try:
                s = pygame.transform.smoothscale(self._glow, (size, size)).convert_alpha()
            except (ValueError, pygame.error):
                return None
            s.fill((color[0] // 10 * 10, color[1] // 10 * 10,
                    color[2] // 10 * 10, 255),
                   special_flags=pygame.BLEND_RGBA_MULT)
            if len(self._glow_cache) > 220:
                self._glow_cache.clear()
            self._glow_cache[key] = s
        return s

    def _blit_glow(self, surface, cx, cy, radius, color, alpha=255):
        """把径向辉光缩放到 radius 并染成 color。"""
        s = self._glow_at(radius, color)
        if s is None:
            return
        s.set_alpha(max(0, min(255, int(alpha))))
        surface.blit(s, (int(cx - s.get_width() / 2),
                         int(cy - s.get_height() / 2)))

    def _darken(self, surface, amount):
        """整屏压暗（amount 0~1）。复用同一张黑幕，避免每帧新建 surface。"""
        amount = _clamp01(amount)
        if amount <= 0.002 or self._veil is None:
            return
        self._veil.set_alpha(int(255 * amount))
        surface.blit(self._veil, (0, 0))

    def draw(self, surface):
        g = self.game
        w, h = int(g.sw), int(g.sh)
        cx, cy = w / 2.0, h / 2.0
        surface.fill((0, 0, 0))

        tl = self.tl
        t_chamber = float(tl.get("chamber_in", 2.0))
        t_dot = float(tl.get("dot_in", 8.0))
        t_blast = float(tl.get("blast", 8.5))
        t_wfull = float(tl.get("white_full", 8.95))
        t_whole = float(tl.get("white_hold", 9.7))
        t_wgone = float(tl.get("white_gone", 10.5))
        t_type = float(tl.get("type_in", 10.6))

        if self.t < t_chamber:
            self._draw_blackout(surface, cx, cy)
            return
        if self.t < t_dot:
            self._draw_chamber(surface, w, h, cx, cy)
            return
        if self.t < t_blast:
            self._draw_dot(surface, cx, cy)
            return
        if self.t < t_wgone:
            self._draw_white(surface, w, h, cx, cy, t_blast, t_wfull, t_whole, t_wgone)
            return
        self._draw_epilogue(surface, cx, cy, t_wgone, t_type)

    # -------------------------------------------------- 0~2s：黑场 + 警告
    def _draw_blackout(self, surface, cx, cy):
        fade = self.cfg.get("fade", {}) or {}
        to_black = max(0.01, float(fade.get("to_black", 0.45)))
        p = _clamp01(self.t / to_black)
        if self._snapshot is not None and p < 1.0:
            surface.blit(self._snapshot, (0, 0))
        self._darken(surface, _ease_in(p))

        # 警告字：淡入 → 保持 → 淡出
        t_in = float(fade.get("text_in", 0.55))
        t_mid = float(fade.get("text_hold", 1.15))
        t_out = float(fade.get("text_out", 1.85))
        if self.t < t_in or self.t > t_out:
            return
        if self.t < t_mid:
            a = _clamp01((self.t - t_in) / max(0.01, t_mid - t_in))
        else:
            a = 1.0 - _clamp01((self.t - t_mid) / max(0.01, t_out - t_mid))
        a = _smooth(a)
        if a <= 0.01:
            return
        col = tuple(fade.get("color", [238, 242, 248]))
        txt = self.font_warn.render(str(fade.get("text", "")), True, col)
        txt.set_alpha(int(255 * a))
        surface.blit(txt, txt.get_rect(center=(cx, self.game.sh / 2)))

    # -------------------------------------------------- 2~8s：腔室 / 坍缩 / 黑洞
    def _draw_chamber(self, surface, w, h, cx, cy):
        tl, core = self.tl, (self.cfg.get("core", {}) or {})
        coll = self.cfg.get("collapse", {}) or {}
        hole = self.cfg.get("hole", {}) or {}
        t_chamber = float(tl.get("chamber_in", 2.0))
        t_exp = float(tl.get("expand_end", 5.0))
        t_coll = float(tl.get("collapse_end", 5.9))
        t_hole = float(tl.get("hole_in", 6.0))

        # ---- 背景淡入
        fade_in = max(0.01, float((self.cfg.get("chamber", {}) or {}).get("fade_in", 0.7)))
        bg_a = _smooth(_clamp01((self.t - t_chamber) / fade_in))
        if self._bg is not None:
            self._bg.set_alpha(int(255 * bg_a))
            surface.blit(self._bg, (0, 0))

        # ---- 镜头震动
        if self.t < t_exp:
            amp = float(core.get("shake", 1.8))
            freq = float(core.get("shake_freq", 9.0))
            amp *= 0.4 + 0.6 * _clamp01((self.t - t_chamber) / max(0.01, t_exp - t_chamber))
        elif self.t < t_coll:
            amp = float(coll.get("shake", 3.4))
            freq = float(coll.get("shake_freq", 22.0))
        else:
            amp = float(hole.get("shake", 7.0))
            freq = float(hole.get("shake_freq", 34.0))
        sdx = math.sin(self.t * freq * math.tau * 0.5) * amp
        sdy = math.cos(self.t * freq * math.tau * 0.37) * amp
        bx, by = cx + sdx, cy + sdy

        r_start = float(core.get("r_start", 10.0))
        r_max = float(core.get("r_max", 250.0))
        c_cold = tuple(core.get("color_cold", [206, 236, 255]))
        c_hot = tuple(core.get("color_hot", [255, 118, 42]))
        r_end = float(coll.get("r_end", 16.0))

        if self.t < t_exp:
            # 膨胀：半径按易出曲线冲上去，颜色白蓝 → 橙红
            p = _clamp01((self.t - t_chamber) / max(0.01, t_exp - t_chamber))
            r = _lerp(r_start, r_max, _ease_out(p) ** 0.9)
            hot = _smooth(min(1.0, p * 1.15))
            col = _lerp_col(c_cold, c_hot, hot)
            self._paint_core(surface, bx, by, r, col, 1.0)
            return

        if self.t < t_hole:
            # 坍缩：越缩越快 + 整体压暗
            p = _clamp01((self.t - t_exp) / max(0.01, t_coll - t_exp))
            r = _lerp(r_max, r_end, _ease_in(p))
            col = _lerp_col(c_hot, (255, 236, 214), 0.55 * p)
            self._paint_core(surface, bx, by, r, col, 1.0)
            self._darken(surface, float(coll.get("dim", 0.45)) * _smooth(p))
            return

        # ---- 黑洞：压暗 → 冲击波 → 黑圆 + 紫红光晕
        self._darken(surface, 0.72)

        # 冲击波环
        sp = self.t - t_hole
        shock_r = sp * float(hole.get("shock_speed", 900.0))
        max_r = math.hypot(w, h)
        if shock_r < max_r and self._fx is not None:
            # 冲击波 = 一道很薄的高亮前沿 + 往后拖的柔和尾迹（不是一圈实心圆环）
            self._fx.fill((0, 0, 0, 0))
            a = (1.0 - _clamp01(shock_r / max_r)) ** 1.6
            w0 = float(hole.get("shock_width", 26))
            # 尾迹：从外向内叠加，越靠内越亮，形成由亮到无的渐变带
            steps = 14
            for k in range(steps, 0, -1):
                rr = int(shock_r) + int(w0 * 0.5 * k / steps)
                aa = int(46 * a * (1.0 - k / float(steps)) ** 1.7)
                if aa <= 2:
                    continue
                pygame.draw.circle(self._fx, (150, 200, 255, aa),
                                   (int(bx), int(by)), rr, 2)
            # 前沿：两像素的炽白亮边
            pygame.draw.circle(self._fx, (255, 255, 255, int(210 * a)),
                               (int(bx), int(by)), int(shock_r), 2)
            pygame.draw.circle(self._fx, (255, 232, 208, int(120 * a)),
                               (int(bx), int(by)), int(shock_r) + 3, 2)
            surface.blit(self._fx, (0, 0))

        # 光晕：紫 + 红两层，带呼吸
        pulse = 1.0 + 0.06 * math.sin(self.t * 7.0)
        hr = float(hole.get("r", 66.0)) * pulse
        scale = float(hole.get("halo_scale", 3.6))
        self._blit_glow(surface, bx, by, hr * scale, tuple(hole.get("halo_color", [138, 72, 214])), 150)
        self._blit_glow(surface, bx, by, hr * scale * 0.72,
                        tuple(hole.get("halo_color2", [198, 52, 96])), 120)

        # 红色内晕：贴着视界的第二层光，让黑洞不像「紫色贴纸上的黑圆」
        self._blit_glow(surface, bx, by, hr * 1.9,
                        tuple(hole.get("halo_color2", [198, 52, 96])), 130)

        # 吸积盘：一圈侧视的扁椭圆（画在黑圆之前，会被视界遮掉后半边）
        disk = pygame.Rect(int(bx - hr * 1.85), int(by - hr * 0.46),
                           int(hr * 3.7), int(hr * 0.92))
        pygame.draw.ellipse(surface, (168, 96, 108), disk, 2)
        pygame.draw.ellipse(surface, (232, 150, 132),
                            pygame.Rect(int(bx - hr * 1.62), int(by - hr * 0.38),
                                        int(hr * 3.24), int(hr * 0.76)), 1)

        # 纯黑圆（黑洞本体）+ 视界亮边（引力透镜）
        pygame.draw.circle(surface, (0, 0, 0), (int(bx), int(by)), int(hr))
        pygame.draw.circle(surface, (255, 226, 206), (int(bx), int(by)),
                           int(hr), 2)
        pygame.draw.circle(surface, (120, 60, 150), (int(bx), int(by)),
                           int(hr) + 2, 1)

        if self._vignette is not None:
            surface.blit(self._vignette, (0, 0))

    def _paint_core(self, surface, cx, cy, r, col, bright=1.0):
        """光球：远辉光 → 外晕 → 球体（径向渐变，不是硬边圆）→ 等离子斑 → 白热核。

        全部用同一张径向渐变贴图缩放染色，不做 pygame.draw.circle 的实心圆，
        否则看起来就是「三个同心圆」而不是一团等离子。
        """
        core = self.cfg.get("core", {}) or {}
        halo = float(core.get("halo_scale", 2.6))
        hot = _lerp_col(col, (255, 255, 255), 0.5)
        white = _lerp_col(col, (255, 255, 255), 0.86)

        # 1) 远辉光：把整间腔室照亮
        self._blit_glow(surface, cx, cy, r * halo, col, int(62 * bright))
        # 2) 外晕
        self._blit_glow(surface, cx, cy, r * 1.75, hot, int(88 * bright))
        # 3) 球体：径向渐变的边缘自然衰减
        self._blit_glow(surface, cx, cy, r * 1.30, col, int(255 * bright))
        # 4) 等离子对流：绕心缓慢旋转的亮斑，破掉完美对称
        if r > 20:
            n = 6
            for i in range(n):
                ang = self.t * (0.7 + i * 0.13) + i * math.tau / n
                rr = r * (0.34 + 0.10 * math.sin(self.t * 1.6 + i * 1.7))
                self._blit_glow(surface, cx + math.cos(ang) * rr,
                                cy + math.sin(ang) * rr,
                                r * (0.30 + 0.04 * math.sin(self.t * 2.1 + i)),
                                white, int(72 * bright))
        # 5) 内热区 + 白热核
        self._blit_glow(surface, cx, cy, r * 0.85, white, int(190 * bright))
        self._blit_glow(surface, cx, cy, r * 0.34, (255, 255, 255), int(255 * bright))
        if self._vignette is not None:
            surface.blit(self._vignette, (0, 0))

    # -------------------------------------------------- 8.0~8.5s：白点
    def _draw_dot(self, surface, cx, cy):
        hole = self.cfg.get("hole", {}) or {}
        dr = float(hole.get("dot_r", 3.0))
        pulse = 0.78 + 0.22 * math.sin(self.t * 26.0)
        # 外圈微光 + 内圈炽白：白点要「极小但极亮」，不能糊成一团灰
        self._blit_glow(surface, cx, cy, dr * float(hole.get("dot_glow", 18.0)) * pulse,
                        (255, 244, 226), 120)
        self._blit_glow(surface, cx, cy, dr * 3.2 * pulse, (255, 255, 255), 235)
        pygame.draw.circle(surface, (255, 255, 255), (int(cx), int(cy)),
                           max(2, int(dr * pulse)))

    # -------------------------------------------------- 8.5~10.5s：白屏
    def _draw_white(self, surface, w, h, cx, cy, t_blast, t_wfull, t_whole, t_wgone):
        blast = self.cfg.get("blast", {}) or {}
        diag = math.hypot(w, h) * 0.5 + 8
        grow = max(0.01, float(blast.get("grow_time", 0.45)))
        p = _clamp01((self.t - t_blast) / grow)
        # 白屏：先画黑底（保留黑洞余韵），再盖扩张的白圆
        surface.fill((0, 0, 0))
        if p < 1.0:
            r = diag * (p ** 0.62)
            surface.fill((0, 0, 0))
            pygame.draw.circle(surface, (255, 255, 255), (int(cx), int(cy)), int(r))
            # 边缘的热度
            self._blit_glow(surface, cx, cy, r * 1.25, (255, 244, 226), 120)
        else:
            surface.fill((255, 255, 255))
        # 白屏褪去：黑幕盖上
        if self.t >= t_whole:
            a = _clamp01((self.t - t_whole) / max(0.01, t_wgone - t_whole))
            self._darken(surface, _smooth(a))

    # -------------------------------------------------- 10.5s~：打字机
    def _draw_epilogue(self, surface, cx, cy, t_wgone, t_type):
        ep = self.cfg.get("epilogue", {}) or {}
        text = str(ep.get("text", ""))
        cps = max(0.5, float(ep.get("cps", 9.0)))
        col = tuple(ep.get("color", [226, 230, 238]))

        shown = int(max(0.0, self.t - t_type) * cps)
        shown = min(len(text), shown)
        if shown <= 0:
            return
        line = text[:shown]
        surf = self.font_epi.render(line, True, col)
        surface.blit(surf, surf.get_rect(center=(cx, cy)))

        # 光标：还在打字时闪烁一个下划线
        if shown < len(text):
            if int(self.t * 6.0) % 2 == 0:
                fw = self.font_epi.size(line)[0]
                x0 = cx - self.font_epi.size(text)[0] / 2.0 + fw
                y0 = cy + self.font_epi.size(text)[1] / 2.0
                pygame.draw.line(surface, col, (x0 + 2, y0), (x0 + 14, y0), 2)
        else:
            # 打完之后淡入一条细线，收束画面
            a = _clamp01((self.t - t_type - len(text) / cps) / 0.6)
            if a > 0:
                wid = int(220 * a)
                y = cy + 34
                pygame.draw.line(surface, (86, 96, 112),
                                 (cx - wid, y), (cx + wid, y), 1)
