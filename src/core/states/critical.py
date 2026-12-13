"""临界阶段起手演出（CRITICAL_CINEMATIC）。

320 秒紧急关机窗口耗尽、玩家还没关掉反应堆时播放：

    0.0 ~ 1.55   机房暗场，堆芯在中央一下一下地胀大（压力警告字幕）
    1.55         小范围爆炸：橙白闪光 + 扩散冲击环 + 火花，镜头剧震
    2.35 ~ 4.6   白光褪成暗橙，字幕「临界状态 / 堆芯已开始熔毁 · 120 秒内抵达下水道逃生点」
    4.6          回到 PLAYING —— 120 秒逃生倒计时从这一刻开始跑

设计约束
--------
- `update_world = False`：世界冻结，倒计时由 `ReactorSystem.update()` 在回到 PLAYING 后推进，
  所以玩家**不会**在看演出时被扣掉两分钟。
- `handle_event` 无条件吞输入：这是剧情演出，不看就亏了。
- 静态底图 / 暗角 / 径向辉光都在 `on_enter` 烘一次，半透明元素共用一块 `_fx`。
"""

import math

import pygame

from src.core.game_state import State
from src.ui.fonts import get_font


def _clamp01(v):
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)


def _ease_out(t):
    return t ** 0.55 if t < 1.0 else 1.0


class CriticalCinematicState(State):
    update_world = False

    def __init__(self, game):
        super().__init__(game)
        self.cfg = {}
        self.tl = {}
        self.t = 0.0
        self.total = 4.6
        self.done = False
        self._played = set()
        self._core = {}
        self._flash = {}
        self._shake = {}
        self._fx = None
        self._veil = None
        self._vignette = None
        self._glow_base = {}
        self._glow_cache = {}
        self._font_small = get_font(13)
        self._font_mid = get_font(17)
        self._font_big = get_font(34)
        self._font_huge = get_font(46)

    # ------------------------------------------------------------ 生命周期
    def on_enter(self, prev_state=None):
        g = self.game
        self.cfg = g.config.get("critical_cinematic.json") or {}
        self.tl = self.cfg.get("timeline", {}) or {}
        self.total = float(self.cfg.get("total", self.tl.get("end", 4.6)))
        self.t = 0.0
        self.done = False
        self._played = set()
        self._core = self.cfg.get("core", {}) or {}
        self._flash = self.cfg.get("flash", {}) or {}
        self._shake = self.cfg.get("shake", {}) or {}
        self._glow_cache = {}

        self._fx = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        self._vignette = self._make_vignette(g.sw, g.sh)
        try:
            g.audio.stop_music(260)
        except Exception:
            pass
        self._sfx("rumble")
        g.log.warn("紧急关机窗口耗尽 → 临界阶段", tag="SYS")

    def on_exit(self, next_state=None):
        try:
            self.game.shaker.update(10.0)
        except Exception:
            pass

    # ------------------------------------------------------------ 更新
    def update(self, dt):
        g = self.game
        self.t += dt
        try:
            g.shaker.update(dt)
        except Exception:
            pass
        if self.t >= float(self.tl.get("burst", 1.55)):
            self._sfx("burst")
            self._kick()
        if self.t >= self.total and not self.done:
            self.done = True
            g.finish_critical()

    def _kick(self):
        if "kick" in self._played:
            return
        self._played.add("kick")
        try:
            sh = self.game.shaker
            sh.amp = float(self._shake.get("amp", 18.0))
            sh.dur = max(0.05, float(self._shake.get("duration", 0.8)))
            sh.left = sh.dur
            sh.freq = float(self._shake.get("freq", 34.0))
            sh.t = 0.0
        except Exception:
            pass

    def _sfx(self, key):
        if key in self._played:
            return
        name = (self.cfg.get("sfx", {}) or {}).get(key)
        if not name:
            return
        self._played.add(key)
        try:
            self.game.audio.play(name)
        except Exception:
            pass

    def handle_event(self, event):
        return True

    # ------------------------------------------------------------ 绘制
    def draw(self, surface):
        g = self.game
        t = self.t
        burst = float(self.tl.get("burst", 1.55))
        shake = 0.0
        if t >= burst:
            shake = float(self._shake.get("amp", 18.0)) * max(
                0.0, 1.0 - (t - burst) / max(0.05, float(self._shake.get("duration", 0.8)))) ** 1.4
        cx = g.sw * 0.5
        cy = g.sh * 0.47
        if shake > 0.01:
            import random
            cx += random.uniform(-shake, shake)
            cy += random.uniform(-shake, shake)

        surface.fill((4, 4, 6))
        fx = self._fx
        fx.fill((0, 0, 0, 0))
        self._draw_core(surface, fx, cx, cy, t)
        surface.blit(fx, (0, 0))
        self._draw_vignette(surface, t)
        self._draw_flash(surface, t)
        self._draw_text(surface, t)

    def _draw_core(self, surface, fx, cx, cy, t):
        c = self._core
        swell = float(self.tl.get("swell", 0.35))
        burst = float(self.tl.get("burst", 1.55))
        r0 = float(c.get("radius", 96))
        hot = tuple(c.get("hot", (255, 236, 216)))
        metal = tuple(c.get("metal", (116, 104, 104)))

        if t < burst:
            p = _clamp01((t - swell) / max(0.01, burst - swell))
            # 一下一下地胀：整体放大 + 呼吸式搏动
            beat = 1.0 + 0.05 * math.sin(t * 9.0)
            scale = (1.0 + (float(c.get("swell_scale", 1.34)) - 1.0) * p) * beat
            r = r0 * scale
            glow = self._glow((255, 120, 74), int(r * 6.0))
            if glow is not None:
                glow.set_alpha(int(80 + 70 * p))
                surface.blit(glow, glow.get_rect(center=(int(cx), int(cy))))
            pygame.draw.circle(surface, metal, (int(cx), int(cy)), int(r), 3)
            pygame.draw.circle(surface, (40, 34, 34), (int(cx), int(cy)), int(r * 0.72))
            inner = self._glow(hot, int(r * 2.0))
            if inner is not None:
                inner.set_alpha(230)
                surface.blit(inner, inner.get_rect(center=(int(cx), int(cy))))
            pygame.draw.circle(surface, (255, 252, 248), (int(cx), int(cy)),
                               max(3, int(r * 0.30)))
            # 裂纹：随压力增长
            if p > 0.25:
                import random
                random.seed(7)
                for k in range(9):
                    a = math.tau * k / 9
                    ln = r * (0.35 + 0.55 * p) * random.uniform(0.7, 1.1)
                    x1 = cx + math.cos(a) * r * 0.3
                    y1 = cy + math.sin(a) * r * 0.3
                    x2 = cx + math.cos(a) * ln
                    y2 = cy + math.sin(a) * ln
                    pygame.draw.line(surface, (255, int(120 + 80 * p), 90), (x1, y1), (x2, y2), 2)
                random.seed()
        else:
            # 爆炸后：中心塌成一团暗红星云
            k = _clamp01((t - burst) / 1.2)
            r = r0 * (1.0 + 0.6 * k)
            g1 = self._glow(tuple(c.get("burst_color", (255, 148, 74))), int(r * 4.6))
            if g1 is not None:
                g1.set_alpha(int(150 * (1.0 - 0.5 * k)))
                surface.blit(g1, g1.get_rect(center=(int(cx), int(cy))))
            pygame.draw.circle(surface, (60, 26, 18), (int(cx), int(cy)), int(r * 0.55))
            pygame.draw.circle(surface, (150, 60, 36), (int(cx), int(cy)), int(r * 0.55), 2)

        # 冲击环：爆炸瞬间一圈迅速扩散
        if t >= burst:
            st = t - burst
            life = 1.6
            if st <= life:
                pr = st / life
                rad = int(r0 * (1.1 + 3.4 * _ease_out(pr)))
                w = max(1, int(6 * (1.0 - pr) + 1))
                col = (255, 210, 168)
                pygame.draw.circle(fx, (*col, int(210 * (1.0 - pr))), (int(cx), int(cy)), rad, w)
                pygame.draw.circle(fx, (255, 132, 78, int(120 * (1.0 - pr))),
                                   (int(cx), int(cy)), max(2, rad - 10), 1)

    def _draw_flash(self, surface, t):
        f = self._flash
        burst = float(self.tl.get("burst", 1.55))
        if t < burst:
            return
        st = t - burst
        rise = max(0.01, float(f.get("rise", 0.10)))
        fade = max(0.01, float(f.get("fade", 1.15)))
        peak = float(f.get("peak", 236))
        if st < rise:
            a = peak * st / rise
        elif st < rise + fade:
            a = peak * (1.0 - (st - rise) / fade)
        else:
            return
        col = tuple(f.get("color", (255, 232, 206)))
        if self._veil is None or self._veil.get_size() != surface.get_size():
            self._veil = pygame.Surface(surface.get_size())
            self._veil.fill(col)
        self._veil.set_alpha(int(max(0.0, min(255.0, a))))
        surface.blit(self._veil, (0, 0))

    def _draw_text(self, surface, t):
        g = self.game
        texts = self.cfg.get("texts", {}) or {}
        burst = float(self.tl.get("burst", 1.55))
        tin = float(self.tl.get("text_in", 2.55))
        # 爆炸前的压力警告
        if t < burst:
            a = _clamp01((t - 0.35) / 0.5)
            if a > 0.01:
                img = self._font_mid.render(str(texts.get("warn", "")), True, (255, 176, 128))
                img.set_alpha(int(220 * a))
                surface.blit(img, img.get_rect(center=(g.sw // 2, int(g.sh * 0.78))))
        a = _clamp01((t - tin) / 0.55)
        if a <= 0.01:
            return
        title = self._font_huge.render(str(texts.get("title", "临界状态")), True, (255, 172, 130))
        sub = self._font_mid.render(str(texts.get("sub", "")), True, (255, 214, 168))
        cy = int(g.sh * 0.68)
        band = pygame.Surface((max(title.get_width(), sub.get_width()) + 84, 108),
                              pygame.SRCALPHA)
        band.fill((10, 6, 6, int(180 * a)))
        pygame.draw.rect(band, (190, 96, 62, int(150 * a)), band.get_rect(), 1)
        surface.blit(band, band.get_rect(center=(g.sw // 2, cy + 6)))
        title.set_alpha(int(255 * a))
        sub.set_alpha(int(255 * a))
        surface.blit(title, title.get_rect(center=(g.sw // 2, cy - 14)))
        surface.blit(sub, sub.get_rect(center=(g.sw // 2, cy + 32)))

    def _draw_vignette(self, surface, t):
        if self._vignette is None:
            return
        self._vignette.set_alpha(int(140 + 80 * _clamp01(t / 2.0)))
        surface.blit(self._vignette, (0, 0))

    # -------------------------------------------------- 预渲染
    def _glow(self, color, size):
        size = max(6, int(size) // 6 * 6)
        key = (tuple(color), size)
        hit = self._glow_cache.get(key)
        if hit is not None:
            return hit
        base = self._glow_base.get(tuple(color))
        if base is None:
            base = self._make_radial(96, tuple(color))
            self._glow_base[tuple(color)] = base
        surf = base if size == 96 else pygame.transform.smoothscale(base, (size, size))
        if len(self._glow_cache) > 160:
            self._glow_cache.clear()
        self._glow_cache[key] = surf
        return surf

    def _make_radial(self, size, color):
        surf = pygame.Surface((size, size), pygame.SRCALPHA)
        r = size / 2.0
        for y in range(size):
            for x in range(size):
                d = math.hypot(x + 0.5 - r, y + 0.5 - r) / r
                if d >= 1.0:
                    continue
                surf.set_at((x, y), (color[0], color[1], color[2], int(255 * (1.0 - d) ** 2)))
        return surf

    def _make_vignette(self, sw, sh):
        v = pygame.Surface((sw, sh), pygame.SRCALPHA)
        cx, cy = sw / 2.0, sh / 2.0
        maxd = math.hypot(cx, cy)
        step = 8
        for y in range(0, sh, step):
            for x in range(0, sw, step):
                d = math.hypot(x + step / 2 - cx, y + step / 2 - cy) / maxd
                a = int(220 * _clamp01((d - 0.48) / 0.52) ** 1.7)
                if a <= 0:
                    continue
                v.fill((0, 0, 0, a), pygame.Rect(x, y, step, step))
        return v
