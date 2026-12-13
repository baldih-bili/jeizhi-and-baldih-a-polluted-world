"""关机演出（SHUTDOWN_CINEMATIC）。

触发链路：护盾破裂 → 控制棒阵列全部自动引爆（热源清零）→ 温度降到
`thermal.shutdown_temp` 以下 → 本演出。**全程不需要玩家操作**，是「成功关机」的奖励镜头。

    0.0 ~ 1.3    两侧 冷却回路发生器从画面外滑入，绿色指示灯亮起
    1.0 ~ 8.85   蓄能：镜头发绿、聚能环向镜头收缩、屏震逐渐增强（蓄力音效）
    8.85         两道绿色激光同时发射，对射向堆芯（发射音效）
    13.85        发射后 5.0 秒：核心小爆炸，绿白闪 + 冲击环 + 剧震（爆炸音效）
    14.45        字幕「关机成功 / 反应堆已安全停堆 · 危机解除」
    16.2         收尾：调用 `GameManager.finish_shutdown()`

设计约束
--------
- `update_world = False`：世界与温度都冻结，演完才结算。
- 事件默认全吞；**Esc 可以跳过**（这是奖励镜头，不该强迫玩家看完 16 秒）。
- 底图 / 暗角 / 辉光贴图在 `on_enter` 烘一次，半透明元素共用一块 `_fx`。
"""

import math

import pygame

from src.core.game_state import State
from src.ui.fonts import get_font
from src.ui.reactor_fx import ChamberFX, draw_beam, bloom_add


def _clamp01(v):
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)


def _ease_out(t):
    return 1.0 - (1.0 - t) ** 3


def _lerp(a, b, t):
    return a + (b - a) * t


class ShutdownCinematicState(State):
    update_world = False

    def __init__(self, game):
        super().__init__(game)
        self.cfg = {}
        self.tl = {}
        self.t = 0.0
        self.total = 16.2
        self.done = False
        self._played = set()
        self._core = {}
        self._sl = {}
        self._beam = {}
        self._flash = {}
        self._shake = {}
        self._fx = None
        self._add = None            # 激光专用加色层（黑底，最后 BLEND_RGB_ADD 合回）
        self._afx = None            # 光束贴图 / 星芒缓存（与反应堆界面同一份实现）
        self._add_cache = {}
        self._veil = None
        self._vignette = None
        self._glow_base = {}
        self._glow_cache = {}
        self._spr = {}
        self._font_small = get_font(13)
        self._font_mid = get_font(17)
        self._font_big = get_font(30)
        self._font_huge = get_font(46)

    # ------------------------------------------------------------ 生命周期
    def on_enter(self, prev_state=None):
        g = self.game
        self.cfg = g.config.get("shutdown_cinematic.json") or {}
        self.tl = self.cfg.get("timeline", {}) or {}
        self.total = float(self.cfg.get("total", self.tl.get("end", 16.2)))
        self.t = 0.0
        self.done = False
        self._played = set()
        self._core = self.cfg.get("core", {}) or {}
        self._sl = self.cfg.get("sl", {}) or {}
        self._beam = self.cfg.get("beam", {}) or {}
        self._flash = self.cfg.get("flash", {}) or {}
        self._shake = self.cfg.get("shake", {}) or {}
        self._glow_cache = {}

        self._fx = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        self._add = pygame.Surface((g.sw, g.sh))
        self._afx = ChamberFX()
        self._add_cache = {}
        self._beam_bloom = float(self._beam.get("bloom", 0.40))
        self._vignette = self._make_vignette(g.sw, g.sh)
        try:
            g.audio.set_special_music("meltdown", False)
            g.audio.stop_music(600)
        except Exception:
            pass
        g.log.add("SYS", "温度已压到关机阈值 → 自动关机演出")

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
        tl = self.tl
        if self.t >= float(tl.get("charge_start", 1.0)):
            self._sfx("charge")
        if self.t >= float(tl.get("fire", 8.85)):
            self._sfx("fire")
        if self.t >= float(tl.get("burst", 13.85)):
            self._sfx("burst")
            self._kick()
        if self.t >= self.total and not self.done:
            self.done = True
            g.finish_shutdown()

    def _kick(self):
        if "kick" in self._played:
            return
        self._played.add("kick")
        try:
            sh = self.game.shaker
            sh.amp = float(self._shake.get("amp", 17.0))
            sh.dur = max(0.05, float(self._shake.get("duration", 0.95)))
            sh.left = sh.dur
            sh.freq = float(self._shake.get("freq", 35.0))
            sh.t = 0.0
        except Exception:
            pass

    def _sfx(self, key):
        if key in self._played:
            return
        name = (self.cfg.get("sfx", {}) or {}).get(key)
        self._played.add(key)
        if not name:
            return
        try:
            self.game.audio.play(name)
        except Exception:
            pass

    def handle_event(self, event):
        # Esc 直接跳到收尾（奖励镜头，不强迫看完）
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.t = max(self.t, self.total - 0.01)
        return True

    # ------------------------------------------------------------ 绘制
    def draw(self, surface):
        g = self.game
        t = self.t
        tl = self.tl
        burst = float(tl.get("burst", 13.85))
        fire = float(tl.get("fire", 8.85))

        shake = 0.0
        if t >= burst:
            shake = float(self._shake.get("amp", 17.0)) * max(
                0.0, 1.0 - (t - burst) / max(0.05, float(self._shake.get("duration", 0.95)))
            ) ** 1.4
        elif t >= fire:
            # 对射期间轻微高频抖动
            shake = 1.6 + 1.2 * math.sin(t * 40.0)

        surface.fill((5, 8, 7))
        self._draw_chamber(surface, t)

        fx = self._fx
        fx.fill((0, 0, 0, 0))
        add = self._add
        add.fill((0, 0, 0))             # 加色层每帧清零（黑 = 不发光）
        cx, cy = g.sw * 0.5, g.sh * 0.47
        if shake > 0.01:
            import random
            cx += random.uniform(-shake, shake)
            cy += random.uniform(-shake, shake)

        left = self._emitter_pos(surface, 0)
        right = self._emitter_pos(surface, 1)
        self._draw_beam(surface, fx, left, (cx, cy), t)
        self._draw_beam(surface, fx, right, (cx, cy), t)
        self._draw_core(surface, fx, cx, cy, t)
        # 激光：泛光 + 加色本体（与 ChamberFX.draw_light 同一条路径）
        bloom_add(surface, add, strength=self._beam_bloom, cache=self._add_cache)
        surface.blit(add, (0, 0), special_flags=pygame.BLEND_RGB_ADD)
        # 核心与发生器压在光束之上：球是不透明的，束根也要被镜头咬住
        surface.blit(fx, (0, 0))
        self._draw_emitters(surface, left, right, t, fire, burst)
        self._draw_vignette(surface, t)
        self._draw_flash(surface, t)
        self._draw_text(surface, t, fire, burst)

    # -------------------------------------------------- 场景
    def _draw_chamber(self, surface, t):
        g = self.game
        w, h = g.sw, g.sh
        # 纵向渐变底（上暗下更暗）
        for i in range(0, h, 4):
            k = i / max(1, h)
            col = (int(9 + 6 * (1 - k)), int(14 + 8 * (1 - k)), int(12 + 7 * (1 - k)))
            pygame.draw.rect(surface, col, (0, i, w, 4))
        # 安全壳网格
        grid = pygame.Surface((w, h), pygame.SRCALPHA)
        step = 64
        for x in range(0, w + step, step):
            pygame.draw.line(grid, (36, 62, 46, 30), (x, 0), (x, h), 1)
        for y in range(0, h + step, step):
            pygame.draw.line(grid, (36, 62, 46, 24), (0, y), (w, y), 1)
        surface.blit(grid, (0, 0))
        # 地面线 + 格栅（近大远小的疏密差，暗示这是俯视的机房）
        fy = int(h * 0.78)
        pygame.draw.line(surface, (34, 52, 42), (0, fy), (w, fy), 2)
        for i in range(1, 9):
            gy = fy + int((h - fy) * (i / 9.0) ** 1.5)
            pygame.draw.line(surface, (18, 26, 21), (0, gy), (w, gy), 1)
        for gx in range(0, w, 48):
            pygame.draw.line(surface, (16, 24, 19), (gx, fy), (gx + (gx - w // 2) // 6, h), 1)
        # 顶部管路：两条横贯的冷却主管 + 吊架
        for i, py in enumerate((int(h * 0.055), int(h * 0.105))):
            pygame.draw.line(surface, (26, 34, 30), (0, py), (w, py), 12 - i * 3)
            pygame.draw.line(surface, (46, 60, 50), (0, py), (w, py), 8 - i * 2)
            pygame.draw.line(surface, (64, 82, 68), (0, py - (5 - i)), (w, py - (5 - i)), 1)
            for hx in range(60, w, 150):
                pygame.draw.rect(surface, (22, 30, 26), (hx, py - 10, 8, 20))
        # 两侧立柱：竖到底，把画面框住
        for sx in (int(w * 0.06), int(w * 0.94)):
            pygame.draw.rect(surface, (20, 27, 23), (sx - 9, 0, 18, fy + 8))
            pygame.draw.rect(surface, (34, 45, 37), (sx - 9, 0, 18, fy + 8), 1)
            for ky in range(20, fy, 46):
                pygame.draw.line(surface, (14, 20, 16), (sx - 9, ky), (sx + 9, ky), 2)
        # 中心地面光池：让「堆芯立在地上」这件事成立
        pool = self._glow((60, 160, 100), int(max(80, h * 0.5)))
        if pool is not None:
            pool = pygame.transform.smoothscale(pool, (int(max(80, w * 0.30)),
                                                       int(max(30, h * 0.10))))
            pool.set_alpha(46)
            surface.blit(pool, pool.get_rect(center=(w // 2, fy + 8)))
        # 两侧警示条
        for sx in (0, w - 46):
            for i in range(0, h, 36):
                col = (168, 196, 96) if (i // 36) % 2 == 0 else (44, 52, 40)
                pygame.draw.rect(surface, col, (sx, i, 46, 18))

    def _emitter_pos(self, surface, side):
        """发生器镜头的位置（side 0 = 左，1 = 右）。滑入动画在这里算。"""
        g = self.game
        tl = self.tl
        p = _ease_out(_clamp01((self.t - float(tl.get("emerge", 0.0)))
                               / max(0.01, float(tl.get("emerge_end", 1.3))
                                     - float(tl.get("emerge", 0.0)))))
        in_x = float(self._sl.get("in_x", 0.115)) * g.sw
        out_x = float(self._sl.get("out_x", -0.09)) * g.sw
        y = g.sh * 0.47
        if side == 0:
            x = _lerp(out_x, in_x, p)
        else:
            x = _lerp(g.sw - out_x, g.sw - in_x, p)
        return (x, y)

    # -------------------------------------------------- 发生器
    def _draw_emitters(self, surface, left, right, t, fire, burst):
        for side, (x, y) in ((0, left), (1, right)):
            self._draw_one_emitter(surface, side, x, y, t, fire, burst)

    def _draw_one_emitter(self, surface, side, x, y, t, fire, burst):
        g = self.game
        bw = int(self._sl.get("body_w", 118))
        bh = int(self._sl.get("body_h", 74))
        lens_r = int(self._sl.get("lens_r", 22))
        tl = self.tl
        charge_start = float(tl.get("charge_start", 1.0))
        charge_end = float(tl.get("charge_end", 8.85))

        # 机身在外侧，镜头正好落在 (x, y) —— 光束从这里射出
        sgn = 1 if side == 0 else -1
        body = pygame.Rect(0, 0, bw, bh)
        body.center = (int(x - sgn * (bw // 2 + 8)), int(y))
        pygame.draw.rect(surface, (28, 36, 32), body, border_radius=8)
        pygame.draw.rect(surface, (86, 108, 92), body, 2, border_radius=8)
        # 散热格栅
        for i in range(5):
            lx = body.x + 14 + i * 18
            pygame.draw.line(surface, (58, 74, 64), (lx, body.y + 14),
                             (lx, body.bottom - 14), 3)
        # 状态灯
        lamp = (120, 250, 150) if t >= charge_start else (60, 90, 70)
        pygame.draw.circle(surface, lamp, (body.centerx, body.y + 10), 4)

        # 镜头
        lens = (int(x), int(y))
        pygame.draw.circle(surface, (44, 56, 48), lens, lens_r)
        pygame.draw.circle(surface, (120, 148, 126), lens, lens_r, 2)

        charge = _clamp01((t - charge_start) / max(0.01, charge_end - charge_start))
        firing = t >= fire
        if t >= charge_start:
            # 镜头核心亮度：蓄能渐强 + 呼吸
            pulse = 0.82 + 0.18 * math.sin(t * 9.0)
            if firing:
                power = 1.0 if t < burst else max(0.0, 1.0 - (t - burst) / 1.2)
            else:
                power = charge * pulse
            if power > 0.02:
                glow = self._glow((110, 250, 145), int(lens_r * 7.0))
                if glow is not None:
                    glow.set_alpha(int(min(255, 210 * power)))
                    surface.blit(glow, glow.get_rect(center=lens))
                r = int(lens_r * (0.30 + 0.55 * power))
                pygame.draw.circle(surface, (226, 255, 232), lens, max(2, r))

        # 聚能环：三圈向镜头收缩
        if charge_start <= t < fire + 0.1:
            for k in range(3):
                ph = ((t - charge_start) * 0.9 + k * 0.33) % 1.0
                rr = int(lens_r * (5.2 - 4.2 * ph))
                if rr <= lens_r:
                    continue
                alpha = int(180 * (1.0 - ph) * (0.4 + 0.6 * charge))
                ring = pygame.Surface((rr * 2 + 4, rr * 2 + 4), pygame.SRCALPHA)
                pygame.draw.circle(ring, (130, 252, 164, alpha),
                                   (rr + 2, rr + 2), rr, 2)
                surface.blit(ring, ring.get_rect(center=lens))

    # -------------------------------------------------- 光束
    def _draw_beam(self, surface, fx, origin, target, t):
        """两道绿色对射激光 —— 与反应堆界面**完全同款**（`reactor_fx.draw_beam`）。

        截面是预渲染的连续渐变（白热芯 → 主色 → 透明），叠 3 段高光白热芯、
        沿束流动的能量脉冲与喷口星芒；画进黑底加色层后统一泛光 + 加色合成，
        与观察窗 / 控制台 / K 视图 / 开场演出同一条代码路径。
        末端停在球面上（光束压在核心之上，但不许从球体中间穿过去）。
        """
        tl = self.tl
        fire = float(tl.get("fire", 8.85))
        beam_hold = float(tl.get("beam_hold", 13.2))
        burst = float(tl.get("burst", 13.85))
        if t < fire:
            return
        # 强度：0.12s 冲到满，beam_hold 后快速收束
        if t < fire + 0.12:
            power = (t - fire) / 0.12
        elif t < beam_hold:
            power = 1.0
        else:
            power = _clamp01(1.0 - (t - beam_hold) / max(0.05, burst - beam_hold))
        if power <= 0.01:
            return
        w = float(self._beam.get("width", 13))
        col = tuple(self._beam.get("color", (110, 250, 142)))
        core_col = tuple(self._beam.get("core_color", (236, 255, 240)))
        ox, oy = origin
        tx, ty = target
        # 光束略抖（能量不稳）
        oy += math.sin(t * 26.0) * 1.6 * power
        ty += math.sin(t * 19.0 + 1.3) * 1.2 * power
        dx, dy = tx - ox, ty - oy
        ln = math.hypot(dx, dy)
        if ln < 4.0:
            return
        ux, uy = dx / ln, dy / ln
        # 停在球面上：核心半径按同一份配置算（球越大，束越短）
        cr = float(self._core.get("radius", 92))
        stop = min(ln * 0.90, cr * 0.94)
        ex, ey = tx - ux * stop, ty - uy * stop
        side = 0 if ox < tx else 1
        draw_beam(self._add, self._afx, ox, oy, ex, ey, col, core_col,
                  max(5, int(w * 2.2)), power, t=t, seed=side)
        # 镜头前的冲击光晕（大范围软光，压在画面上而不是加色层里）
        halo = self._glow(col, int(w * 12))
        if halo is not None:
            halo.set_alpha(int(150 * power))
            surface.blit(halo, halo.get_rect(center=(int(ox), int(oy))))

    def _swirl(self, color, size=96):
        """球面上的暗色旋臂（缓存）：叠在白热内芯上，看起来像等离子在翻腾。"""
        key = ("swirl", tuple(color), size)
        hit = self._spr.get(key)
        if hit is not None:
            return hit
        s2 = pygame.Surface((size, size), pygame.SRCALPHA)
        cc = size / 2.0
        R = size / 2.0
        for arm in range(3):
            for i in range(48):
                f = i / 48.0
                rr = R * (0.12 + 0.80 * f)
                a = math.tau * arm / 3.0 + f * 4.8
                aa = int(105 * math.sin(math.pi * f) ** 1.2)
                if aa <= 4:
                    continue
                pygame.draw.circle(s2, (*color, aa),
                                   (int(cc + math.cos(a) * rr), int(cc + math.sin(a) * rr)),
                                   max(1, int(3.2 * (0.3 + f))))
        self._spr[key] = s2
        return s2

    # -------------------------------------------------- 堆芯
    def _draw_core(self, surface, fx, cx, cy, t):
        c = self._core
        tl = self.tl
        fire = float(tl.get("fire", 8.85))
        burst = float(tl.get("burst", 13.85))
        r0 = float(c.get("radius", 92))
        hot = tuple(c.get("hot", (230, 255, 232)))
        metal = tuple(c.get("metal", (104, 120, 110)))

        if t < burst:
            load = _clamp01((t - float(tl.get("charge_start", 1.0)))
                            / max(0.01, fire - float(tl.get("charge_start", 1.0))))
            if t >= fire:
                load = 1.0
            beat = 1.0 + 0.035 * math.sin(t * 7.0)
            r = r0 * beat
            glow = self._glow((110, 250, 150), int(r * 5.4))
            if glow is not None:
                glow.set_alpha(int(70 + 130 * load))
                surface.blit(glow, glow.get_rect(center=(int(cx), int(cy))))
            # 承压壳 + 螺栓
            pygame.draw.circle(surface, (34, 42, 38), (int(cx), int(cy)), int(r))
            pygame.draw.circle(surface, metal, (int(cx), int(cy)), int(r), 3)
            for k in range(8):
                a = math.tau * k / 8 + math.pi / 8
                bx = cx + math.cos(a) * r * 0.82
                by = cy + math.sin(a) * r * 0.82
                pygame.draw.circle(surface, (150, 170, 154), (int(bx), int(by)), 3)
            # 内芯
            inner = self._glow(hot, int(r * 1.9))
            if inner is not None:
                inner.set_alpha(int(120 + 110 * load))
                surface.blit(inner, inner.get_rect(center=(int(cx), int(cy))))
            core_r = max(4, int(r * (0.26 + 0.14 * load)))
            pygame.draw.circle(surface, (240, 255, 244), (int(cx), int(cy)), core_r)
            if core_r >= 10:
                sw = self._swirl((28, 84, 46), 96)
                swr = pygame.transform.rotozoom(sw, t * 22.0, (core_r * 2.0) / 96.0)
                surface.blit(swr, swr.get_rect(center=(int(cx), int(cy))))
                pygame.draw.circle(surface, (252, 255, 250), (int(cx), int(cy)),
                                   max(2, int(core_r * 0.42)))
            # 被对射时的变形光斑：横向长、纵向短，用拉伸的辉光叠，
            # 不能拿 draw.line 画实线 —— 那会变成一根贯穿全屏的白线
            if t >= fire:
                k = _clamp01((t - fire) / 0.2)
                for (sx, sy, a) in ((r * 6.0, r * 0.55, 0.55), (r * 3.4, r * 0.34, 0.85),
                                    (r * 1.6, r * 0.20, 1.0)):
                    spr = self._glow(hot, int(max(16, sx)))
                    if spr is None:
                        continue
                    spr = pygame.transform.smoothscale(spr, (int(max(16, sx)),
                                                             int(max(8, sy))))
                    spr.set_alpha(int(140 * a * k))
                    fx.blit(spr, spr.get_rect(center=(int(cx), int(cy))))
        else:
            # 小爆炸之后：核心塌成一团暗绿余烬
            k = _clamp01((t - burst) / 1.4)
            r = r0 * (1.0 - 0.35 * k)
            g1 = self._glow(tuple(c.get("burst_color", (150, 255, 178))), int(r0 * 4.4))
            if g1 is not None:
                g1.set_alpha(int(170 * (1.0 - 0.55 * k)))
                surface.blit(g1, g1.get_rect(center=(int(cx), int(cy))))
            # 停堆后的承压壳：暗绿内胆 + 缓慢呼吸的余辉（不要留一个空圈）
            dim = 0.5 + 0.5 * math.sin(t * 1.8)
            pygame.draw.circle(surface, (30, 46, 38), (int(cx), int(cy)), int(r))
            pygame.draw.circle(surface, (34, 54, 44), (int(cx), int(cy)), int(r), 3)
            for n in range(8):
                a = math.tau * n / 8 + math.pi / 8
                bx = cx + math.cos(a) * r * 0.82
                by = cy + math.sin(a) * r * 0.82
                pygame.draw.circle(surface, (84, 110, 92), (int(bx), int(by)), 3)
            pygame.draw.circle(surface, (18, 30, 24), (int(cx), int(cy)), int(r * 0.72))
            halo = self._glow((70, 190, 110), int(r * 1.7))
            if halo is not None:
                halo.set_alpha(int(26 + 16 * dim))
                surface.blit(halo, halo.get_rect(center=(int(cx), int(cy))))
            # 余烬：中心白点随时间熄灭
            ember = max(0.0, 1.0 - k * 1.15)
            if ember > 0.02:
                ec = int(150 + 105 * ember)
                pygame.draw.circle(surface, (200, 255, 210),
                                   (int(cx), int(cy)), max(2, int(r * 0.22 * ember)))
                for n in range(8):
                    a = math.tau * n / 8 + t * 0.6
                    ex = cx + math.cos(a) * r * (0.85 + 0.25 * math.sin(t * 3 + n))
                    ey = cy + math.sin(a) * r * (0.85 + 0.25 * math.cos(t * 3 + n))
                    pygame.draw.circle(surface, (ec, 255, min(255, ec + 30)),
                                       (int(ex), int(ey)), 2)
            # 冲击环
            st = t - burst
            life = 1.7
            if st <= life:
                pr = st / life
                rad = int(r0 * (1.1 + 3.6 * _ease_out(pr)))
                w = max(1, int(7 * (1.0 - pr) + 1))
                pygame.draw.circle(fx, (206, 255, 220, int(220 * (1.0 - pr))),
                                   (int(cx), int(cy)), rad, w)
                pygame.draw.circle(fx, (130, 250, 160, int(120 * (1.0 - pr))),
                                   (int(cx), int(cy)), max(2, rad - 12), 1)

    # -------------------------------------------------- 光/字
    def _draw_flash(self, surface, t):
        f = self._flash
        burst = float(self.tl.get("burst", 13.85))
        if t < burst:
            return
        st = t - burst
        rise = max(0.01, float(f.get("rise", 0.10)))
        fade = max(0.01, float(f.get("fade", 1.35)))
        peak = float(f.get("peak", 238))
        if st < rise:
            a = peak * st / rise
        elif st < rise + fade:
            a = peak * (1.0 - (st - rise) / fade)
        else:
            return
        col = tuple(f.get("color", (214, 255, 222)))
        if self._veil is None or self._veil.get_size() != surface.get_size():
            self._veil = pygame.Surface(surface.get_size())
            self._veil.fill(col)
        self._veil.set_alpha(int(max(0.0, min(255.0, a))))
        surface.blit(self._veil, (0, 0))

    def _draw_text(self, surface, t, fire, burst):
        g = self.game
        texts = self.cfg.get("texts", {}) or {}
        tl = self.tl
        # 蓄能阶段：底部一行进度
        if float(tl.get("charge_start", 1.0)) <= t < fire:
            p = _clamp01((t - float(tl.get("charge_start", 1.0)))
                         / max(0.01, fire - float(tl.get("charge_start", 1.0))))
            a = _clamp01((t - float(tl.get("charge_start", 1.0))) / 0.6)
            tip = f"{texts.get('warn', '')}　{texts.get('charge', '蓄能中')} {int(p * 100)}%"
            img = self._font_small.render(tip, True, (150, 240, 176))
            img.set_alpha(int(230 * a))
            surface.blit(img, img.get_rect(center=(g.sw // 2, int(g.sh * 0.80))))
            # 进度条
            bw = 360
            bx = g.sw // 2 - bw // 2
            by = int(g.sh * 0.845)
            pygame.draw.rect(surface, (20, 32, 26), (bx, by, bw, 8), border_radius=4)
            pygame.draw.rect(surface, (110, 250, 145), (bx, by, int(bw * p), 8),
                             border_radius=4)
        a = _clamp01((t - float(tl.get("text_in", 14.45))) / 0.6)
        if a <= 0.01:
            return
        title = self._font_huge.render(str(texts.get("title", "关机成功")), True,
                                       (198, 255, 214))
        sub = self._font_mid.render(str(texts.get("sub", "")), True, (176, 240, 194))
        cy = int(g.sh * 0.68)
        band = pygame.Surface((max(title.get_width(), sub.get_width()) + 88, 112),
                              pygame.SRCALPHA)
        band.fill((6, 16, 10, int(184 * a)))
        pygame.draw.rect(band, (110, 230, 150, int(150 * a)), band.get_rect(), 1)
        surface.blit(band, band.get_rect(center=(g.sw // 2, cy + 6)))
        title.set_alpha(int(255 * a))
        sub.set_alpha(int(255 * a))
        surface.blit(title, title.get_rect(center=(g.sw // 2, cy - 14)))
        surface.blit(sub, sub.get_rect(center=(g.sw // 2, cy + 34)))

    def _draw_vignette(self, surface, t):
        if self._vignette is None:
            return
        self._vignette.set_alpha(int(130 + 70 * _clamp01(t / 2.5)))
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
                surf.set_at((x, y), (color[0], color[1], color[2],
                                     int(255 * (1.0 - d) ** 2)))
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
