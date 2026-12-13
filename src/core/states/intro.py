"""开场演出（INTRO_CINEMATIC）：4 台红色 控制棒点火，堆芯在屏幕中央成形。

时间轴（参数在 `data/intro_cinematic.json`，本文件不写死数值）
--------------------------------------------------------------
    0.0  ~ 1.4    机房暗场，4 组控制棒 控制棒驱动机构依次通电（红色指示灯亮起）
    1.4  ~ 8.85   蓄力：红色光芒一下一下地闪，能量顺着导管往枪口收，
                  枪口聚能球越涨越大，四台同时充满（聚能音效整段放完）
    8.85          4 道红色 控制棒同时发射，射向屏幕中央
    9.18          汇聚：满屏白光 + 强烈镜头抖动（重低音）
    9.32 ~ 11.3   白光褪去，中央凝成反应堆核心（裸芯：等离子球 / 日冕 / 白热内芯）
    11.3 ~ 11.9   2 道蓝色 冷却回路从左右锁定核心，形成冷却笼
    11.9 ~ 13.05  字幕：「冷却回路已锁定 / 需前往控制台手动开启」
    13.05 ~ 14.4  画面溶解进真实地图，HUD 与小地图淡入，解除输入锁 → PLAYING

设计约束
--------
- `update_world = False`：演出期间世界冻结（敌人不动、反应堆不计时）。
- `handle_event` 一律吞掉输入 —— 演出期间不能走、不能开枪、不能开背包。
- **纯本地计时**：网络只负责「让大家同时看到」（`start_at` 对齐），
  任何一端的丢包都不会把玩家卡在黑屏里。
- 屏幕上方**整段流程常驻【反应堆温度】**面板（数值取 `game.reactor.temperature`）。
- 绘制不每帧新建全屏 Surface：腔室底图 / 暗角 / 径向辉光都在 `on_enter` 烘一次，
  半透明元素共用一块 `_fx`，辉光按尺寸+颜色缓存。
"""

import math
import random

import pygame

from src.core.game_state import State
from src.ui.fonts import get_font
from src.ui.reactor_fx import ChamberFX, draw_beam, bloom_add


def _clamp01(v):
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)


def _lerp(a, b, t):
    return a + (b - a) * t


def _lerp_col(a, b, t):
    return (int(_lerp(a[0], b[0], t)),
            int(_lerp(a[1], b[1], t)),
            int(_lerp(a[2], b[2], t)))


def _lerp_p(p0, p1, f, nx, ny, off):
    """线段上按比例取点，并沿法线 (nx, ny) 偏移 off 像素。"""
    return (_lerp(p0[0], p1[0], f) + nx * off,
            _lerp(p0[1], p1[1], f) + ny * off)


def _ease_out(t):
    return 1.0 - (1.0 - t) ** 3


class IntroCinematicState(State):
    update_world = False

    def __init__(self, game):
        super().__init__(game)
        self.cfg = {}
        self.tl = {}
        self.t = 0.0
        self.total = 14.4
        self.done = False
        self.skipped = False
        self._played = set()
        self._pl = {}
        self._sl = {}
        self._core = {}
        self._flash_cfg = {}
        self._shake = {}
        self._fx = None
        self._add = None
        self._beam_fx = None
        self._add_bloom_cache = {}
        self._veil = None
        self._snap = None
        self._bg = None
        self._vignette = None
        self._panel = None
        self._hud_surf = None
        self._mini_surf = None
        self._glow_base = {}
        self._glow_cache = {}
        self._spr = {}
        self._render = {}
        self._bloom_q = None
        self._bloom_m = None
        self._bloom_full = None
        self._spiral = None
        self._font_tiny = get_font(11)
        self._font_small = get_font(13)
        self._font_mid = get_font(18)
        self._font_big = get_font(32)
        self._font_huge = get_font(44)

    # ------------------------------------------------------------ 进入
    def on_enter(self, prev_state=None):
        g = self.game
        self.cfg = g.config.get("intro_cinematic.json") or {}
        self.tl = self.cfg.get("timeline", {}) or {}
        self.total = float(self.tl.get("end", self.cfg.get("total", 14.4)))
        # 联机对齐：慢加载的一端从房主的进度接着演（超过总时长就直接跳过）
        start_at = float(getattr(g, "_intro_start_at", 0.0) or 0.0)
        g._intro_start_at = 0.0
        self.t = max(0.0, min(start_at, self.total))
        self.skipped = self.t >= self.total - 0.05
        self.done = False
        self._played = set()
        self._pl = self.cfg.get("pl", {}) or {}
        self._sl = self.cfg.get("sl", {}) or {}
        self._core = self.cfg.get("core", {}) or {}
        self._flash_cfg = self.cfg.get("flash", {}) or {}
        self._shake = self.cfg.get("shake", {}) or {}
        self._snap = None
        self._glow_cache = {}
        self._spr = {}
        self._render = self.cfg.get("render", {}) or {}

        # 摄像机先对齐出生点，「切入地图」那一刻不会先飘一下
        try:
            g.camera.snap(g.player.x, g.player.y)
        except Exception:
            pass

        # 演出期间不要区域 BGM 抢戏
        try:
            g.audio.stop_music(200)
        except Exception:
            pass

        self._fx = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        # 激光专用加色层（黑底不透明）：与反应堆界面同一套贴图 + 同一套泛光，
        # 半透明层做不了加色（alpha=0 的像素最终 blit 会整块消失）。
        self._add = pygame.Surface((g.sw, g.sh))
        self._beam_fx = ChamberFX()
        self._add_bloom_cache = {}
        self._add_bloom = float((self._render.get("beam", {}) or {}).get("bloom", 0.34))
        self._bg = self._make_backdrop(g.sw, g.sh)
        self._vignette = self._make_vignette(g.sw, g.sh)
        self._panel = self._make_panel(312, 44)
        self._hud_surf = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        self._mini_surf = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        # 辉光缓冲：1/22 → 1/11（等比放大 2 倍即模糊）→ 1x 加色刷回，光才有「溢出感」
        # 注意两级必须**等比**：早期版本宽高各用了不同除数，
        # 模糊被拉成横向条纹，画面上会出现一条来路不明的横光带。
        q = int((self._render.get("bloom", {}) or {}).get("div", 22))
        q = max(6, q)
        self._bloom_q = pygame.Surface((max(2, g.sw // q), max(2, g.sh // q)),
                                       pygame.SRCALPHA)
        self._bloom_m = pygame.Surface((max(4, (g.sw // q) * 2),
                                        max(4, (g.sh // q) * 2)), pygame.SRCALPHA)
        self._bloom_full = pygame.Surface((g.sw, g.sh), pygame.SRCALPHA)
        self._spiral = self._make_spiral(192)
        # 预热用到的辉光色，别让第一帧现场烘（会顿一下）
        for col in ((255, 96, 58), (255, 150, 96), (255, 190, 150), (255, 232, 222),
                    (255, 112, 70), (255, 172, 118), (110, 184, 255), (156, 210, 255)):
            self._glow(col, 96)
        # 蓄力音效：整段 8.85 秒，放完正好发射
        if self.t < float(self.tl.get("charge_end", 8.85)):
            self._sfx("charge")
        g.log.add("SYS", f"入场演出开始（控制棒×4 / 冷却×2） region={g.region_mgr.current_id}")

    def on_exit(self, next_state=None):
        # 演出结束后把「震动」清干净，别让玩家一进游戏就站不稳
        try:
            self.game.shaker.update(10.0)
        except Exception:
            pass

    # ------------------------------------------------------------ 更新
    def update(self, dt):
        g = self.game
        if self.skipped:
            self.skipped = False
            self.done = True
            g.finish_intro()
            return
        self.t += dt
        try:
            g.shaker.update(dt)         # 世界没推进，震动得自己衰减
        except Exception:
            pass

        tl = self.tl
        if self.t >= float(tl.get("charge_end", 8.85)):
            self._sfx("fire")
        if self.t >= float(tl.get("impact", 9.18)):
            self._sfx("core")
            self._kick_world(1.0)
        if self.t >= float(tl.get("reveal", 13.05)):
            self._kick_world(0.45)      # 落地时再来一记轻的，接上真实地图

        if self.t >= self.total and not self.done:
            self.done = True
            g.finish_intro()

    def _kick_world(self, scale=1.0):
        """给摄像机一记震动（演出专用，绕过枪感的 4px 上限）。"""
        key = f"kick{scale:.2f}"
        if key in self._played:
            return
        self._played.add(key)
        try:
            sh = self.game.shaker
            sh.amp = float(self._shake.get("world_amp", 10.0)) * scale
            sh.dur = max(0.05, float(self._shake.get("world_duration", 0.45)))
            sh.left = sh.dur
            sh.freq = float(self._shake.get("world_freq", 38.0))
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
        # 演出期间锁死输入（QUIT 由 GameManager 先处理，不受影响）
        return True

    # ------------------------------------------------------------ 绘制
    def draw(self, surface):
        g = self.game
        t = self.t
        reveal = float(self.tl.get("reveal", 13.05))

        if t < reveal:
            surface.fill((3, 4, 7))
            self._draw_stage(surface, t)
        else:
            # 溶解：只把「舞台层」留作残影（不含温度面板/字幕，否则会重影），
            # 底下换成真实地图，核心就在地图上慢慢化开
            if self._snap is None:
                # 只留「核心」这一层（透明底）：控制棒驱动机构与背景直接消失，
                # 免得四个控制棒驱动机构浮在真实地图上，像贴纸
                snap = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
                fx2 = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
                self._draw_core(snap, fx2, g.sw * 0.5, g.sh * 0.47,
                                min(t, reveal - 0.01), ghost=True)
                snap.blit(fx2, (0, 0))
                self._snap = snap
            g.draw_world()
            if self._snap is not None:
                k = 1.0 - _clamp01((t - reveal) / 1.05)
                if k > 0.0:
                    self._snap.set_alpha(int(255 * k))
                    surface.blit(self._snap, (0, 0))

        self._draw_hud_ramp(surface, t)
        self._draw_temp_panel(surface, t)
        self._draw_final_text(surface, t)
        # 白屏画在最后：连温度面板一起糊掉，才像「炸了一下」
        self._draw_flash(surface, t)

    # -------------------------------------------------- 舞台
    def _stage_center(self, t):
        """舞台中心（± 抖动偏移）。整层几何都由它派生，抖动即全局震动。"""
        g = self.game
        cx, cy = g.sw * 0.5, g.sh * 0.47
        fire = float(self.tl.get("charge_end", 8.85))
        impact = float(self.tl.get("impact", 9.18))
        amp = 0.0
        if fire <= t < impact:
            amp = 3.0 * _clamp01((t - fire) / max(0.001, impact - fire))
        elif t >= impact:
            span = max(0.001, float(self._shake.get("stage_ramp", 0.55)))
            amp = float(self._shake.get("stage_amp", 22.0)) * max(
                0.0, 1.0 - (t - impact) / span) ** 1.4
        if amp <= 0.01:
            return cx, cy
        return cx + random.uniform(-amp, amp), cy + random.uniform(-amp, amp)

    def _draw_stage(self, surface, t):
        g = self.game
        cx, cy = self._stage_center(t)
        if self._bg is not None:
            surface.blit(self._bg, (0, 0))

        fx = self._fx
        fx.fill((0, 0, 0, 0))
        add = self._add
        add.fill((0, 0, 0))            # 加色层每帧清零（黑 = 不发光）

        # 顺序：先实体（外壳 / 金属件）后发光件 —— 发光件压在金属上，才像「被照亮」
        self._draw_beams(fx, cx, cy, t)
        for i in range(len(self._pl.get("spots") or [])):
            self._draw_emitter(surface, fx, cx, cy, t, i, is_sl=False)
        for i in range(len(self._sl.get("spots") or [])):
            self._draw_emitter(surface, fx, cx, cy, t, i, is_sl=True)

        # 激光先合上（泛光 + 加色本体），核心再压在光束上面：
        # 球是不透明的，必须盖住光束末端 —— 否则红光/蓝光会从球体中间穿过去。
        bloom_add(surface, add, strength=self._add_bloom, cache=self._add_bloom_cache)
        surface.blit(add, (0, 0), special_flags=pygame.BLEND_RGB_ADD)
        if t >= float(self.tl.get("core", 9.32)):
            self._draw_core(surface, fx, cx, cy, t)
        surface.blit(fx, (0, 0))        # 半透明层（球面亮丝 / 日冕 / 辉光）
        self._bloom(surface)            # 再抽一层模糊加色：光晕溢出到周围
        if self._vignette is not None:
            self._vignette.set_alpha(int(120 + 100 * _clamp01(t / 3.0)))
            surface.blit(self._vignette, (0, 0))

    def _emitter_geom(self, cx, cy, i, is_sl):
        g = self.game
        c = self._sl if is_sl else self._pl
        spots = c.get("spots") or []
        fx_off, fy_off = spots[i % len(spots)]
        mx = cx + fx_off * (g.sw * 0.5)
        my = cy + fy_off * (g.sh * 0.5)
        ang = math.atan2(cy - my, cx - mx)          # 枪口指向中心
        return mx, my, ang

    def _charge_progress(self, i, t):
        """第 i 台的蓄力进度：错峰开始、同时充满（charge_end 那一刻一起满）。"""
        start = float(self._pl.get("poweron_start", 0.35)) + \
            i * float(self._pl.get("poweron_step", 0.24))
        end = float(self.tl.get("charge_end", 8.85))
        return _clamp01((t - start) / max(0.05, end - start))

    def _draw_emitter(self, surface, fx, cx, cy, t, i, is_sl):
        c = self._sl if is_sl else self._pl
        col = tuple(c.get("color", (255, 74, 58)))
        glow = tuple(c.get("glow", (255, 132, 96)))
        hot = tuple(c.get("core", (255, 232, 222)))
        mz_r = int(c.get("muzzle_r", 17))
        L = float(c.get("housing_len", 96))
        hw = float(c.get("housing_half_w", 22))
        mx, my, ang = self._emitter_geom(cx, cy, i, is_sl)

        # PL 蓄力进度；冷却 是「已锁定」的一侧稳定器，随核心成形才给强度
        if is_sl:
            sl_t = float(self.tl.get("sl_lock", 11.3))
            p = _clamp01((t - sl_t + 0.6) / 1.2) if t >= sl_t - 0.6 else 0.0
        else:
            p = self._charge_progress(i, t)

        ux, uy = math.cos(ang), math.sin(ang)       # 朝中心
        px, py = -uy, ux                            # 垂直
        # 外壳：从枪口往外延伸
        bx, by = mx - ux * L, my - uy * L
        body = [(mx + px * hw, my + py * hw),
                (bx + px * hw * 0.82, by + py * hw * 0.82),
                (bx - px * hw * 0.82, by - py * hw * 0.82),
                (mx - px * hw, my - py * hw)]
        # 横向分带画出圆柱明暗：中脊受光、两侧压暗，比一整块深灰有体积感
        bands = 10
        for bi in range(bands):
            f0 = -1.0 + 2.0 * bi / bands
            f1 = -1.0 + 2.0 * (bi + 1) / bands
            fm = (f0 + f1) * 0.5
            k = 1.0 - abs(fm) ** 1.5
            base = 26 + int(40 * k)
            cc = _lerp_col((base, base + 4, base + 11), col, 0.10 + 0.55 * p * k)
            pygame.draw.polygon(surface, cc, [
                (mx + px * hw * f0, my + py * hw * f0),
                (mx + px * hw * f1, my + py * hw * f1),
                (bx + px * hw * 0.82 * f1, by + py * hw * 0.82 * f1),
                (bx + px * hw * 0.82 * f0, by + py * hw * 0.82 * f0)])
        pygame.draw.polygon(surface, _lerp_col((58, 66, 76), col, 0.22 + 0.4 * p),
                            body, 2)
        # 上沿高光：一条极细的亮边，金属才有「折边」
        pygame.draw.line(surface, _lerp_col((104, 114, 128), glow, 0.18 + 0.55 * p),
                         (mx + px * hw * 0.94, my + py * hw * 0.94),
                         (bx + px * hw * 0.77, by + py * hw * 0.77), 1)
        # 散热片（垂直于枪管的三道细线）
        for k in range(3):
            d = L * (0.30 + 0.20 * k)
            ex, ey = mx - ux * d, my - uy * d
            pygame.draw.line(surface, (40, 46, 54),
                             (ex + px * hw * 0.88, ey + py * hw * 0.88),
                             (ex - px * hw * 0.88, ey - py * hw * 0.88), 3)
            pygame.draw.line(surface, (74, 82, 94),
                             (ex + px * hw * 0.88, ey + py * hw * 0.88),
                             (ex - px * hw * 0.30, ey - py * hw * 0.30), 1)
        # 尾部指示灯（通电后常亮）+ 一小团光
        tail = (bx - ux * 4, by - uy * 4)
        if p > 0.02:
            tg = self._glow(glow, int(mz_r * 1.6))
            if tg is not None:
                tg.set_alpha(int(120 * p))
                fx.blit(tg, tg.get_rect(center=(int(tail[0]), int(tail[1]))))
        pygame.draw.circle(surface, col if p > 0.02 else (70, 46, 46),
                           (int(tail[0]), int(tail[1])), 3)

        # 枪口：镜筒 → 镜片 → 聚能球 → 星芒
        flick = 0.72 + 0.28 * math.sin(t * (17.0 + i * 3.1) + i * 1.7)
        flick -= 0.10 * random.random() * p
        flick = _clamp01(flick)
        imx, imy = int(mx), int(my)
        if p > 0.01:
            # 光晕落在 fx 层：不和实体混在一起，还能被 bloom 放大溢出
            gl = self._glow(glow, int(mz_r * (2.2 + 3.4 * p)))
            if gl is not None:
                gl.set_alpha(int((34 + 92 * p) * flick))
                fx.blit(gl, gl.get_rect(center=(imx, imy)))
            gl2 = self._glow(hot, int(mz_r * (1.5 + 1.7 * p)))
            if gl2 is not None:
                gl2.set_alpha(int(120 + 105 * p))
                fx.blit(gl2, gl2.get_rect(center=(imx, imy)))
            # 四芒星：聚到 60% 以后才出来，满蓄力时最亮
            if p > 0.6:
                fl = self._flare(hot, int(mz_r * (2.6 + 2.4 * p)))
                if fl is not None:
                    fl.set_alpha(int(200 * _clamp01((p - 0.6) / 0.4) * flick))
                    fx.blit(fl, fl.get_rect(center=(imx, imy)))

        # 镜筒外圈（两圈：深底 + 亮边）
        pygame.draw.circle(surface, (14, 17, 21), (imx, imy), mz_r + 3)
        pygame.draw.circle(surface, _lerp_col((54, 62, 72), col, 0.2 + 0.6 * p),
                           (imx, imy), mz_r + 3, 1)
        # 镜片：同心圈层，越往里越亮（做出「凹面镜」的纵深）
        for ring_k, ratio in enumerate((1.0, 0.86, 0.72)):
            rr = int(mz_r * ratio)
            tone = _lerp_col((30, 34, 42), col, (0.12 + 0.72 * p) * (0.55 + 0.45 * ring_k / 2))
            pygame.draw.circle(surface, tone, (imx, imy), rr)
        pygame.draw.circle(surface, _lerp_col((70, 56, 56), col, 0.3 + 0.7 * p),
                           (imx, imy), mz_r, 2)
        iris = int(mz_r * 0.54)
        pygame.draw.circle(surface, _lerp_col((26, 20, 22), col, p * flick),
                           (imx, imy), iris)
        if p > 0.05:
            # 内芯：亮心 + 一层白热（不用 draw.circle 硬边，先铺辉光再压小圆）
            core_r = max(2, int(iris * (0.30 + 0.55 * p)))
            pygame.draw.circle(surface, hot if p > 0.8 else glow,
                               (imx, imy), core_r)
            if p > 0.55:
                pygame.draw.circle(surface, (255, 252, 246), (imx, imy),
                                   max(1, int(core_r * 0.5)))
        # 镜面反光：左上角一小片高光，让圆盘不平
        if mz_r >= 8:
            hx = imx - int(mz_r * 0.34)
            hy = imy - int(mz_r * 0.40)
            pygame.draw.circle(surface, (150, 164, 182), (hx, hy),
                               max(1, int(mz_r * 0.16)))

        # 蓄力进度环（细分段画，比 pygame.draw.arc 平滑、也不会有断口）
        if 0.01 < p < 0.999:
            segs = 40
            r_out = mz_r + 7
            lit = int(segs * p)
            for k in range(segs):
                a0 = -math.pi / 2 + math.tau * k / segs
                if k >= lit:
                    c2 = (52, 56, 64)
                    w2 = 1
                else:
                    c2 = _lerp_col(col, hot, min(1.0, k / max(1, lit)) * 0.55)
                    w2 = 2
                a1 = -math.pi / 2 + math.tau * (k + 0.72) / segs
                pygame.draw.line(surface, c2,
                                 (mx + math.cos(a0) * r_out, my + math.sin(a0) * r_out),
                                 (mx + math.cos(a1) * r_out, my + math.sin(a1) * r_out),
                                 w2)

        # 聚能：沿枪管往枪口收的能量点（控制棒 蓄力时 / 冷却 锁定时）
        n = int(c.get("spark_count", 7)) if not is_sl else 5
        for k in range(n):
            ph = (t * (0.55 + 0.10 * k) + k / n + i * 0.13) % 1.0
            a = int(210 * p * ph * flick)
            if a <= 6:
                continue
            # 拖尾：同一颗能量点往前再补两段，看起来在「流」而不是一个个蹦
            for back, mul, rad in ((13.0, 0.26, 1), (6.0, 0.55, 2), (0.0, 1.0, 2)):
                dd = L * (1.0 - ph) + back
                ang2 = (ph - back / max(1.0, L)) * 9.0 + k
                sx = mx - ux * dd + px * math.sin(ang2) * 6.0
                sy = my - uy * dd + py * math.sin(ang2) * 6.0
                pygame.draw.circle(fx, (*glow, int(a * mul)), (int(sx), int(sy)), rad)

        # 外壳受热外溢：沿枪管刷一层很淡的辉光（画在 fx 上，交给 bloom 晕开）
        if p > 0.15:
            pygame.draw.line(fx, (*glow, int(30 * p * flick)),
                             (mx + px * hw * 1.12, my + py * hw * 1.12),
                             (bx + px * hw, by + py * hw), 6)
        # 枪口电弧：蓄到一半以后枪口开始噼啪
        if p > 0.35:
            for k in range(3):
                a0 = ang + random.uniform(-0.9, 0.9)
                l0 = mz_r * random.uniform(0.9, 1.8)
                a1 = ang + random.uniform(-0.9, 0.9)
                l1 = mz_r * random.uniform(2.0, 3.4)
                pygame.draw.line(fx, (*hot, int(120 * p * flick)),
                                 (mx + math.cos(a0) * l0, my + math.sin(a0) * l0),
                                 (mx + math.cos(a1) * l1, my + math.sin(a1) * l1), 1)

        # 铭牌
        label = (c.get("labels") or [])[i] if i < len((c.get("labels") or [])) else ""
        if label:
            img = self._font_tiny.render(label, True,
                                         _lerp_col((92, 100, 110), col, 0.35 + 0.5 * p))
            lx = mx - ux * (L + 18)
            ly = my - uy * (L + 18)
            surface.blit(img, img.get_rect(center=(int(lx), int(ly))))

    def _draw_beams(self, fx, cx, cy, t):
        fire = float(self.tl.get("charge_end", 8.85))
        impact = float(self.tl.get("impact", 9.18))
        sl_t = float(self.tl.get("sl_lock", 11.3))

        # ---- 瞄准虚线：蓄力阶段就画出来，说明四道红光都会打在中心 ----
        pl_n = len(self._pl.get("spots") or [])
        if t < fire:
            for i in range(pl_n):
                mx, my, _ = self._emitter_geom(cx, cy, i, False)
                self._dashed(fx, mx, my, cx, cy, (255, 84, 62),
                             int(26 + 86 * self._charge_progress(i, t)))
            if t < sl_t:
                for i in range(len(self._sl.get("spots") or [])):
                    mx, my, _ = self._emitter_geom(cx, cy, i, True)
                    self._dashed(fx, mx, my, cx, cy, (86, 168, 255), 46)

        # ---- 蓄力时中心也有一点能量在聚（否则中间空着，画面对不上「汇聚」）----
        if t < impact and pl_n:
            avg = sum(self._charge_progress(i, t) for i in range(pl_n)) / pl_n
            if avg > 0.02:
                k = avg ** 1.3
                g = self._glow((255, 92, 64), int(38 + 180 * avg ** 1.5))
                if g is not None:
                    g.set_alpha(int(34 + 92 * k))
                    fx.blit(g, g.get_rect(center=(int(cx), int(cy))))
                g2 = self._glow((255, 186, 140), int(24 + 76 * avg))
                if g2 is not None:
                    g2.set_alpha(int(96 * k))
                    fx.blit(g2, g2.get_rect(center=(int(cx), int(cy))))
                # 满蓄力时中心要「白」：小一颗高亮球压在红晕上，
                # 否则齐射瞬间中心是一团发闷的红，不像要炸
                hot_k = _clamp01((avg - 0.55) / 0.45) ** 1.6
                if hot_k > 0.02:
                    gh = self._glow((255, 244, 232), int(26 + 34 * avg))
                    if gh is not None:
                        gh.set_alpha(int(190 * hot_k))
                        fx.blit(gh, gh.get_rect(center=(int(cx), int(cy))))
                # 三圈向心收缩的能量环：蓄力越满，圈越快越亮
                for ring in range(3):
                    ph = ((t * (0.22 + 0.06 * avg) + ring / 3.0) % 1.0)
                    rad = int(min(self.game.sw, self.game.sh) * (0.62 - 0.50 * ph))
                    if rad > 8:
                        a = int(90 * (1.0 - ph) * avg)
                        if a > 5:
                            pygame.draw.circle(fx, (255, 104, 72, a),
                                               (int(cx), int(cy)), rad, 1)
                # 最后 2 秒：能量脉冲沿着瞄准线往中心跑
                if t > fire - 2.0:
                    for i in range(pl_n):
                        mx, my, _ = self._emitter_geom(cx, cy, i, False)
                        for k2 in range(3):
                            ph = (t * 1.7 + k2 / 3.0 + i * 0.21) % 1.0
                            px_ = _lerp(mx, cx, ph)
                            py_ = _lerp(my, cy, ph)
                            a = int(150 * ph * min(1.0, (t - (fire - 2.0)) / 0.5))
                            if a > 6:
                                pygame.draw.circle(fx, (255, 138, 96, a),
                                                   (int(px_), int(py_)), 2)

        # ---- PL 主光束：从四角射向中心 ----
        if t >= fire:
            span = max(0.001, impact - fire)
            grow = _ease_out(_clamp01((t - fire) / span))
            w = int(self._pl.get("beam_width", 9))
            col = tuple(self._pl.get("color", (255, 74, 58)))
            glow = tuple(self._pl.get("glow", (255, 132, 96)))
            hot = tuple(self._pl.get("core", (255, 232, 222)))
            # 核心成形后转为「持续供能」略降；刚贯穿的 0.2 秒额外过曝一下
            after = _clamp01((t - impact) / 1.6)
            burst = 1.0 + 0.65 * max(0.0, 1.0 - (t - fire) / 0.22)
            a = (1.0 - 0.32 * after) * burst
            stop = 0.0
            core_t0 = float(self.tl.get("core", 9.16))
            if t >= core_t0:
                gc = _ease_out(_clamp01((t - core_t0) / 0.6))
                stop = (float(self._core.get("radius", 92)) * (0.30 + 0.70 * gc)
                        * float(self._core.get("inner_ratio", 0.5)) * 0.94)
            for i in range(len(self._pl.get("spots") or [])):
                mx, my, _ = self._emitter_geom(cx, cy, i, False)
                self._beam(fx, mx, my, cx, cy, grow, w, col, glow, hot,
                           alpha=min(1.0, a * (0.92 + 0.08 * math.sin(t * 30 + i))),
                           t=t, seed=i, stop=stop)

        # ---- 冲击波：贯穿瞬间从中心炸开一圈（白屏之外的第二层交代）----
        self._draw_shock(fx, cx, cy, t, impact)

        # ---- 冷却回路光束：两根细蓝光 ----
        if t >= sl_t:
            g_p = _ease_out(_clamp01((t - sl_t) / 0.4))
            w = int(self._sl.get("beam_width", 5))
            col = tuple(self._sl.get("color", (86, 168, 255)))
            glow = tuple(self._sl.get("glow", (156, 210, 255)))
            hot = tuple(self._sl.get("core", (226, 244, 255)))
            stop_sl = 0.0
            core_t1 = float(self.tl.get("core", 9.16))
            if t >= core_t1:
                gc = _ease_out(_clamp01((t - core_t1) / 0.6))
                stop_sl = (float(self._core.get("radius", 92)) * (0.30 + 0.70 * gc)
                           * float(self._core.get("inner_ratio", 0.5)) * 0.94) * 1.12
            for i in range(len(self._sl.get("spots") or [])):
                mx, my, _ = self._emitter_geom(cx, cy, i, True)
                self._beam(fx, mx, my, cx, cy, g_p, w, col, glow, hot,
                           alpha=0.85 + 0.15 * math.sin(t * 8 + i * 2),
                           t=t, seed=i + 7, spread=2.1, peak=200.0, stop=stop_sl)

    def _beam(self, surf, x1, y1, x2, y2, frac, width, col, glow, hot,
              alpha=1.0, t=0.0, seed=0, spread=4.2, peak=242.0, stop=0.0):
        """一道激光 —— 与反应堆界面**同一套贴图与合成方式**（`reactor_fx.draw_beam`）。

        截面是预渲染的连续渐变（白热芯 → 主色 → 透明），再补 3 段高光白热芯、
        沿束流动的能量脉冲与喷口星芒；画进黑底加色层后统一泛光 + 加色合成。
        以前这里用 10 层 `draw.line` 叠，放大看截面是几条硬边，和观察窗里的光束
        完全不是一个东西 —— 现在两边共用一份实现，观感才对得上。

        `surf` 参数保留只是为了不动调用点：光束一律画到专用的加色层 `_add`
        （半透明层做不了加色，alpha=0 的像素合回画面时会整块消失）。
        """
        if frac <= 0.001 or alpha <= 0.01:
            return
        surf = self._add
        # stop：核心成形后光束只打到球面，不许从球体上穿过去
        if stop > 0.0:
            full = math.hypot(x2 - x1, y2 - y1)
            if full > stop:
                k = (full - stop) / full
                x2 = x1 + (x2 - x1) * k
                y2 = y1 + (y2 - y1) * k
        ex = _lerp(x1, x2, frac)
        ey = _lerp(y1, y2, frac)
        # 原参数里的 spread / peak 控制的是「叠层外宽 / 整体亮度」，
        # 贴图方案下换算成截面宽度与强度：外宽 ≈ width*spread，亮度 ≈ peak/255。
        bw = max(5, int(width * max(1.6, spread * 0.62)))
        k = _clamp01(alpha * min(1.0, peak / 255.0) * 1.35)
        draw_beam(surf, self._beam_fx, x1, y1, ex, ey, col, hot, bw, k,
                  t=t, seed=seed)

    def _draw_shock(self, fx, cx, cy, t, impact):
        """贯穿瞬间的冲击波：两圈同心圆快速扩散、边扩散边变淡。"""
        dt = t - impact
        if dt < 0.0 or dt > 0.95:
            return
        unit = min(self.game.sw, self.game.sh)
        p = _clamp01(dt / 0.95)
        r = unit * (0.05 + 0.72 * _ease_out(p))
        a = int(210 * (1.0 - p) ** 2.1)
        if a <= 4:
            return
        icx, icy = int(cx), int(cy)
        for mul, wid, am in ((1.0, 3, 1.0), (0.74, 2, 0.55), (1.22, 1, 0.4)):
            aa = int(a * am)
            if aa > 3:
                pygame.draw.circle(fx, (255, 214, 186, aa), (icx, icy),
                                   int(r * mul), wid)
        # 冲击波前沿再补一层柔光，避免只有一圈细线
        g = self._glow((255, 170, 130), int(r * 1.5))
        if g is not None:
            g.set_alpha(int(a * 0.45))
            fx.blit(g, g.get_rect(center=(icx, icy)))

    def _dashed(self, surf, x1, y1, x2, y2, col, alpha):
        """虚线瞄准线：短短一截一截，越靠近中心越虚。"""
        if alpha <= 4:
            return
        n = 16
        for k in range(n):
            if k % 2:
                continue
            a0 = k / n
            a1 = (k + 1) / n
            aa = int(alpha * (1.0 - 0.55 * a0))
            if aa <= 4:
                continue
            pygame.draw.line(surf, (*col, aa),
                             (_lerp(x1, x2, a0), _lerp(y1, y2, a0)),
                             (_lerp(x1, x2, a1), _lerp(y1, y2, a1)), 1)

    def _draw_rbmk_structure(self, surface, fx, cx, cy, orb_r, base, grow, t):
        """RBMK 堆芯结构（换皮 DFC→RBMK）：
        方形石墨砌体 + 垂直压力管阵列 + 顶部控制棒驱动机构。
        画在发光球后面，让中央球读成 RBMK 堆芯的发光区，而非RBMK 石墨慢化球。
        """
        icx, icy = int(cx), int(cy)
        half = int(base * 1.45 * (0.4 + 0.6 * grow))
        if half < 10:
            return
        a = int(150 * grow)
        # 石墨砌体外框（RBMK 的方形堆坑轮廓）
        r = pygame.Rect(icx - half, icy - int(half * 0.82), half * 2, int(half * 1.64))
        pygame.draw.rect(surface, (26, 30, 36, a), r, 2)
        # 垂直压力管：RBMK 的标志——一列列从上到下的燃料通道
        cols = 9
        gap = (half * 2 - 16) / cols
        breath = 0.5 + 0.5 * math.sin(t * 2.0)
        for i in range(cols):
            px = int(icx - half + 8 + gap * (i + 0.5))
            top = icy - int(half * 0.78)
            bot = icy + int(half * 0.78)
            # 管壁
            pygame.draw.line(surface, (60, 68, 78, a), (px, top), (px, bot), 3)
            # 管内燃料发光（中间强、边缘弱）
            d = abs(px - icx) / float(half)
            glow_a = int((70 + 60 * breath) * (1.0 - d * 0.7) * grow)
            if glow_a > 4:
                pygame.draw.line(fx, (255, 150, 90, glow_a),
                                 (px, top + 6), (px, bot - 6), 2)
            # 顶部控制棒驱动机构（方块）
            pygame.draw.rect(surface, (48, 56, 66, a),
                             (px - 4, top - 10, 8, 9))
            # 控制棒插入深度（越靠中心插得越浅，示意调节）
            rod_len = int(half * (0.18 + 0.22 * d))
            pygame.draw.line(surface, (150, 165, 180, a),
                             (px, top - 10), (px, top - 10 + rod_len), 2)
        # 横向石墨层板（几道水平线，RBMK 堆芯分层）
        for k in range(1, 6):
            yy = int(icy - half * 0.82 + (half * 1.64) * k / 6.0)
            pygame.draw.line(surface, (40, 46, 54, int(a * 0.7)),
                             (icx - half, yy), (icx + half, yy), 1)
        # 顶部铭牌
        lbl = "RBMK-1000  //  " + ("堆芯功率上升" if t < 12 else "堆芯稳定")
        img = self._font_small.render(lbl, True, (200, 220, 230))
        img.set_alpha(int(200 * grow))
        surface.blit(img, img.get_rect(center=(icx, icy - int(half * 0.82) - 22)))

    def _draw_core(self, surface, fx, cx, cy, t, ghost=False):
        """汇聚成的反应堆核心：只有一颗**裸芯**（等离子球 + 日冕 + 变形光斑）。

        这一型反应堆没有外壳 —— 不画承压环、不画四条支撑臂、不画螺栓与刻度。
        外壳不但不是设定的一部分，还会把球读成「靶心」；六道光束直接停在球面上，
        球自己撑住画面。体积感全部来自球体本身：球缘光、球面湍流、日冕、镜头光斑。

        `ghost=True`：溶解进地图时的残影，只留球与日冕（热的几笔全部省掉）。
        """
        c = self._core
        core_t = float(self.tl.get("core", 9.16))
        grow = _ease_out(_clamp01((t - core_t) / 0.6))
        if grow <= 0.0:
            return
        base = float(c.get("radius", 92)) * (0.30 + 0.70 * grow)
        orb_r = base * float(c.get("inner_ratio", 0.82))
        hot = tuple(c.get("hot", (255, 238, 224)))
        icx, icy = int(cx), int(cy)
        breath = 0.5 + 0.5 * math.sin(t * 2.15)

        # ---- 1 环境光：大范围把整个腔体染色，小范围压出球周围的亮圈 ----
        # 注意：这两层直接画在 surface 上，**不能**进 fx。
        # 直径上千像素的低 alpha 光斑一进 bloom 就会被二次放大，
        # 变成一整块带可见边界的灰罩（试过，很难看）。
        # ---- RBMK 堆芯结构（换皮：把 DFC 暗核球改造成 RBMK 石墨压力管堆） ----
        # 在球体后方画：方形石墨砌体 + 垂直压力管阵列 + 顶部控制棒驱动机构。
        self._draw_rbmk_structure(surface, fx, cx, cy, orb_r, base, grow, t)

        amb = self._glow((255, 96, 58), int(orb_r * 8.2))
        if amb is not None:
            amb.set_alpha(int((13 + 8 * breath) * grow))
            surface.blit(amb, amb.get_rect(center=(icx, icy)))
        amb2 = self._glow((255, 150, 100), int(orb_r * 4.0))
        if amb2 is not None:
            amb2.set_alpha(int((26 + 12 * breath) * grow))
            surface.blit(amb2, amb2.get_rect(center=(icx, icy)))

        # ---- 2 等离子球：预渲染球体（径向渐变 + 球缘光）+ 旋转湍流 ----
        orb_d = max(8, int(orb_r * 2.0))
        orb = self._orb_sprite(hot)
        if orb is not None:
            spr = pygame.transform.smoothscale(orb, (orb_d, orb_d))
            surface.blit(spr, spr.get_rect(center=(icx, icy)))
        if self._spiral is not None:
            sp = pygame.transform.rotozoom(self._spiral, (t * 42.0) % 360.0,
                                           max(0.05, orb_d / self._spiral.get_width()))
            sp.set_alpha(int((58 + 30 * breath) * grow))
            surface.blit(sp, sp.get_rect(center=(icx, icy)))
        fil = self._filaments(hot)
        if fil is not None:
            fi = pygame.transform.rotozoom(fil, (-t * 26.0) % 360.0,
                                           max(0.05, orb_d * 0.98 / fil.get_width()))
            fi = fi.copy()
            fi.fill((int(196 * grow),) * 3, special_flags=pygame.BLEND_RGB_MULT)
            fx.blit(fi, fi.get_rect(center=(icx, icy)),
                    special_flags=pygame.BLEND_RGB_ADD)

        # ---- 3 日冕：贴着球缘的一圈射线，长度各自呼吸 ----
        nray = int(c.get("rays", 16))
        for k in range(nray):
            a = math.tau * k / nray + t * 0.32
            rr = orb_r * (1.00 + 0.05 * math.sin(t * 3.0 + k))
            ln2 = orb_r * (0.12 + 0.12 * (0.5 + 0.5 * math.sin(t * 6.5 + k * 2.3)))
            aa = int((70 + 62 * breath) * grow)
            if aa > 3:
                pygame.draw.line(fx, (255, 188, 148, aa),
                                 (cx + math.cos(a) * rr, cy + math.sin(a) * rr),
                                 (cx + math.cos(a) * (rr + ln2),
                                  cy + math.sin(a) * (rr + ln2)), 2)

        # ---- 4 变形光斑：横长竖短的镜头光晕（光束打在中心才有的味道）----
        streak = self._flare(hot, int(orb_r * 2.6), ratio=3.2)
        if streak is not None:
            streak.set_alpha(int((64 + 26 * breath) * grow))
            fx.blit(streak, streak.get_rect(center=(icx, icy)))

        # ---- 5 内芯白热：两层辉光 + 一颗会呼吸的小白球 ----
        for sc, col, aa in ((0.95, hot, 62), (0.40, (255, 248, 238), 78)):
            gg = self._glow(col, int(max(8, orb_r * sc)))
            if gg is not None:
                gg.set_alpha(int(aa * grow))
                fx.blit(gg, gg.get_rect(center=(icx, icy)))
        pygame.draw.circle(surface, (255, 252, 248), (icx, icy),
                           max(2, int(orb_r * (0.07 + 0.015 * breath))))

        # ---- 6 热浪：球体上方几道扭曲细线，暗示高温空气在抖 ----
        for k in (range(4) if not ghost else ()):
            ph = t * (1.3 + 0.2 * k) + k * 1.7
            yy = cy - orb_r * (0.30 + 0.30 * k)
            amp = 3.0 + 3.0 * math.sin(ph)
            x0 = cx - orb_r * 0.52
            span = orb_r * 1.04
            for s_ in range(6):
                fx0 = x0 + span * s_ / 6.0
                fx1 = x0 + span * (s_ + 1) / 6.0
                pygame.draw.line(fx, (255, 176, 140, int(24 * grow)),
                                 (fx0, yy + math.sin(ph + s_ * 0.7) * amp),
                                 (fx1, yy + math.sin(ph + (s_ + 1) * 0.7) * amp), 1)

        # ---- 7 冷却回路笼：双层椭圆（柔光 + 硬边）+ 四个节点依次点亮 ----
        # 这是 冷却回路的稳定场，不是反应堆外壳，保留；跟着 base 缩放。
        sl_t = float(self.tl.get("sl_lock", 11.3))
        if t >= sl_t:
            k2 = _clamp01((t - sl_t) / 0.7)
            for idx, rr in enumerate((1.62, 2.02)):
                phase = t * (0.6 + 0.22 * idx)
                sq = 0.34 + 0.10 * math.sin(phase)
                rect = pygame.Rect(0, 0, int(base * rr * 2), int(base * rr * 2 * sq))
                rect.center = (icx, icy)
                try:
                    pygame.draw.ellipse(fx, (96, 172, 255, int(64 * k2)), rect, 5)
                    pygame.draw.ellipse(fx, (192, 226, 255, int(150 * k2)), rect, 1)
                except Exception:
                    pass
            for k3 in range(4):
                blaze = _clamp01((t - sl_t - k3 * 0.09) / 0.5)
                if blaze <= 0.0:
                    continue
                a3 = math.tau * k3 / 4 + t * 0.25
                nx = icx + math.cos(a3) * base * 2.02
                ny = icy + math.sin(a3) * base * 2.02 * 0.34
                gg = self._glow((156, 210, 255), 26)
                if gg is not None:
                    gg.set_alpha(int(205 * blaze))
                    fx.blit(gg, gg.get_rect(center=(int(nx), int(ny))))

    # -------------------------------------------------- 白屏 / 温度 / 字幕
    def _flash_alpha(self, t):
        f = self._flash_cfg
        impact = float(self.tl.get("impact", 9.18))
        if t < impact:
            return 0
        rise = max(0.01, float(f.get("rise", 0.06)))
        hold = max(0.0, float(f.get("hold", 0.16)))
        fade = max(0.01, float(f.get("fade", 0.95)))
        st = t - impact
        if st < rise:
            return int(255 * st / rise)
        if st < rise + hold:
            return 255
        if st < rise + hold + fade:
            return int(255 * (1.0 - (st - rise - hold) / fade))
        return 0

    def _draw_flash(self, surface, t):
        a = self._flash_alpha(t)
        if a <= 0:
            return
        col = tuple(self._flash_cfg.get("color", (255, 255, 255)))
        if self._veil is None or self._veil.get_size() != surface.get_size():
            self._veil = pygame.Surface(surface.get_size())
            self._veil.fill(col)
        self._veil.set_alpha(a)
        surface.blit(self._veil, (0, 0))

    def _draw_temp_panel(self, surface, t):
        """屏幕上方常驻【反应堆温度】—— 整段流程都在（溶解后淡出，交给 HUD）。"""
        g = self.game
        cfg = self.cfg.get("temp_ui", {}) or {}
        r = getattr(g, "reactor", None)
        temp = float(getattr(r, "temperature", cfg.get("fallback", 300.0)) or 0.0)
        if temp <= 0.0:
            temp = float(cfg.get("fallback", 300.0))
        reveal = float(self.tl.get("reveal", 13.05))
        fade = 1.0
        if t >= reveal:
            fade = 1.0 - _clamp01((t - reveal) / 0.5)
            if fade <= 0.01:
                return
        w, h = 312, 44
        # 画到独立小面上再整体设 alpha：文字和底衬一起淡，不会出现「板子淡了字还在」
        panel = self._panel
        if panel is None or panel.get_width() != w:
            panel = pygame.Surface((w, h), pygame.SRCALPHA)
            self._panel = panel
        panel.fill((0, 0, 0, 0))
        panel.fill((12, 14, 18, 212))
        pygame.draw.line(panel, (58, 64, 74, 210), (0, h - 1), (w, h - 1), 1)
        pulse = 0.5 + 0.5 * math.sin(t * 6.0)
        hot = t >= float(self.tl.get("charge_end", 8.85))
        border = (255, int(84 + 70 * pulse), 66) if hot else (126, 70, 62)
        pygame.draw.rect(panel, border, (0, 0, w, h), 2)

        panel.blit(self._font_small.render(str(cfg.get("label", "反应堆温度")), True,
                                           (176, 154, 150)), (12, 5))
        img = self._font_big.render(f"{temp:.0f}", True, (255, 226, 200))
        panel.blit(img, (12, 14))
        unit = self._font_mid.render("°C", True, (255, 168, 132))
        panel.blit(unit, (16 + img.get_width(), 24))
        hint = str(cfg.get("hint", "持续上升"))
        himg = self._font_tiny.render(hint, True, (206, 138, 118))
        panel.blit(himg, (w - himg.get_width() - 12, 16))
        tri_x = w - himg.get_width() - 10
        ty = 9 + int(2 * pulse)
        pygame.draw.polygon(panel, (255, 120, 96),
                            [(tri_x, ty), (tri_x - 5, ty + 6), (tri_x + 5, ty + 6)])
        panel.set_alpha(int(255 * fade))
        surface.blit(panel, ((g.sw - w) // 2, 12))

    def _draw_final_text(self, surface, t):
        texts = self.cfg.get("texts", {}) or {}
        tin = float(self.tl.get("text_in", 11.9))
        end = float(self.tl.get("end", 14.4))
        a = _clamp01((t - tin) / 0.5) * (1.0 - _clamp01((t - (end - 0.6)) / 0.5))
        if a <= 0.01:
            return
        g = self.game
        title = self._font_big.render(str(texts.get("title", "")), True, (214, 240, 255))
        sub = self._font_mid.render(str(texts.get("sub", "")), True, (255, 208, 132))
        cy = int(g.sh * 0.68)
        band = pygame.Surface((max(title.get_width(), sub.get_width()) + 76, 96),
                              pygame.SRCALPHA)
        band.fill((6, 10, 14, int(168 * a)))
        pygame.draw.rect(band, (86, 150, 190, int(120 * a)), band.get_rect(), 1)
        surface.blit(band, band.get_rect(center=(g.sw // 2, cy + 8)))
        title.set_alpha(int(255 * a))
        sub.set_alpha(int(255 * a))
        surface.blit(title, title.get_rect(center=(g.sw // 2, cy - 12)))
        surface.blit(sub, sub.get_rect(center=(g.sw // 2, cy + 26)))

    def _draw_hud_ramp(self, surface, t):
        """HUD 与小地图先后淡入 —— 溶解进真实地图后「UI 元素逐一亮起」。"""
        g = self.game
        ui_in = float(self.tl.get("ui_in", 13.2))
        ui_full = float(self.tl.get("ui_full", 13.95))
        a = _clamp01((t - ui_in) / max(0.001, ui_full - ui_in))
        if a <= 0.0:
            return
        try:
            self._hud_surf.fill((0, 0, 0, 0))
            g.hud.draw(self._hud_surf, g)
            self._hud_surf.set_alpha(int(255 * a))
            surface.blit(self._hud_surf, (0, 0))
        except Exception:
            pass
        b = _clamp01((t - ui_in - 0.2) / max(0.001, ui_full - ui_in))
        if b <= 0.0:
            return
        try:
            self._mini_surf.fill((0, 0, 0, 0))
            g.minimap.draw(self._mini_surf)
            self._mini_surf.set_alpha(int(255 * b))
            surface.blit(self._mini_surf, (0, 0))
        except Exception:
            pass

    # -------------------------------------------------- 预渲染工具
    def _bloom(self, surface):
        """辉光合成：把 fx 层缩到 1/8 再放大 1/4（放大即廉价模糊），加色刷回画面。

        没有这一步，激光只是「画上去的色带」；有了它，光才会溢出到周围、
        相邻光束叠加处自然过曝成白色 —— 这是整段演出「像光」的关键。
        """
        cfg = self._render.get("bloom", {}) or {}
        if not cfg.get("enabled", True):
            return
        q, m, full = self._bloom_q, self._bloom_m, self._bloom_full
        if q is None or m is None or full is None:
            return
        try:
            pygame.transform.smoothscale(self._fx, q.get_size(), q)
            pygame.transform.smoothscale(q, m.get_size(), m)     # 放大 = 模糊
            # 先把 RGB 乘上 alpha（预乘），否则透明区会把整块颜色加进去
            m.fill((255, 255, 255, 0), special_flags=pygame.BLEND_RGBA_MULT)
            m.fill((0, 0, 0, 255), special_flags=pygame.BLEND_RGBA_MAX)
            k = int(255 * _clamp01(float(cfg.get("strength", 0.34))))
            if k < 255:
                m.fill((k, k, k, 255), special_flags=pygame.BLEND_RGBA_MULT)
            pygame.transform.smoothscale(m, full.get_size(), full)
            surface.blit(full, (0, 0), special_flags=pygame.BLEND_RGB_ADD)
        except Exception:
            pass

    def _flare(self, color, size, ratio=1.0):
        """四芒星 / 变形光斑：径向辉光 + 一横一竖两条光条 + 白心。

        光条由一串半径与亮度递减的小光斑叠出来，两端自然收细。
        早期版本用直边矩形拼，放大看是「楔子」，不像光。
        """
        size = max(12, int(size) // 8 * 8)
        rk = round(float(ratio), 2)
        key = ("flare", tuple(color), size, rk)
        hit = self._spr.get(key)
        if hit is not None:
            return hit
        if len(self._spr) > 160:
            self._spr.clear()
        w = max(size, int(size * rk))
        s = pygame.Surface((w, size), pygame.SRCALPHA)
        ccx, ccy = w // 2, size // 2

        # 横向光条：14 颗小球，越靠两端越小越淡
        n = 14
        for i in range(n):
            f = -1.0 + 2.0 * i / (n - 1)
            k = (1.0 - abs(f)) ** 1.5
            if k <= 0.02:
                continue
            rad = max(4, int(size * 0.30 * k))
            spr = self._glow(color, rad)
            if spr is None:
                continue
            spr.set_alpha(int(150 * k ** 1.2))
            x = ccx + int(f * (w / 2.0 - rad / 2.0))
            s.blit(spr, spr.get_rect(center=(x, ccy)))

        # 竖向光条（短一些）
        n2 = 9
        for i in range(n2):
            f = -1.0 + 2.0 * i / (n2 - 1)
            k = (1.0 - abs(f)) ** 1.5
            if k <= 0.02:
                continue
            rad = max(4, int(size * 0.22 * k))
            spr = self._glow(color, rad)
            if spr is None:
                continue
            spr.set_alpha(int(130 * k ** 1.2))
            y = ccy + int(f * (size / 2.0 - rad / 2.0))
            s.blit(spr, spr.get_rect(center=(ccx, y)))

        # 中心主辉光 + 白心
        base = self._glow(color, size)
        if base is not None:
            s.blit(base, base.get_rect(center=(ccx, ccy)))
        pygame.draw.circle(s, (255, 255, 255, 190), (ccx, ccy),
                           max(1, size // 16))
        self._spr[key] = s
        return s

    def _orb_sprite(self, hot):
        """等离子球贴图：径向色阶 + 湍流扰动 + 球缘光（limb brighten）。

        球缘比球心略亮一圈，是人眼判断「这是个球」而不是「这是个圆」的关键。
        """
        key = ("orb", tuple(hot))
        hit = self._spr.get(key)
        if hit is not None:
            return hit
        N = 160
        s = pygame.Surface((N, N), pygame.SRCALPHA)
        cc = N / 2.0
        R = N / 2.0 - 1.0
        stops = ((0.00, (255, 250, 240)), (0.15, (255, 232, 198)),
                 (0.33, (255, 190, 130)), (0.55, (255, 132, 70)),
                 (0.78, (196, 62, 30)), (1.00, (86, 20, 12)))
        for y in range(N):
            for x in range(N):
                d = math.hypot(x + 0.5 - cc, y + 0.5 - cc) / R
                if d > 1.0:
                    continue
                col = stops[-1][1]
                for i in range(len(stops) - 1):
                    d0, c0 = stops[i]
                    d1, c1 = stops[i + 1]
                    if d0 <= d <= d1:
                        kk = (d - d0) / max(1e-6, d1 - d0)
                        col = (int(c0[0] + (c1[0] - c0[0]) * kk),
                               int(c0[1] + (c1[1] - c0[1]) * kk),
                               int(c0[2] + (c1[2] - c0[2]) * kk))
                        break
                # 三个正弦叠出来的伪湍流：角度转 + 半径转，看着像在翻滚
                ang = math.atan2(y + 0.5 - cc, x + 0.5 - cc)
                tur = (math.sin(ang * 4.0 + d * 11.0) * 0.46
                       + math.sin(ang * 9.0 - d * 18.0) * 0.30
                       + math.sin(ang * 15.0 + d * 7.0) * 0.16
                       + math.sin(d * 31.0) * 0.18)
                # 湍流对亮度、也对着色起作用：热斑偏白黄，冷斑偏深红
                f = 1.0 + 0.26 * tur * (0.30 + 0.70 * d)
                heat = max(0.0, tur) ** 2
                rim = math.exp(-((d - 0.90) ** 2) / 0.0130) * 0.40
                col = (min(255, int(col[0] * f + 255 * rim + 26 * heat)),
                       min(255, int(col[1] * f + 208 * rim + 16 * heat)),
                       min(255, int(col[2] * f + 176 * rim + 6 * heat)))
                # 边缘柔和收弧（球缘是渐隐的，不能是剪出来的圆）
                edge = _clamp01((1.0 - d) / 0.10)
                aa = int(255 * edge ** 1.4)
                s.set_at((x, y), (col[0], col[1], col[2], max(0, aa)))
        self._spr[key] = s
        return s

    def _filaments(self, hot, size=256):
        """球面等离子亮丝（预乘）：与暗涡旋反向旋转。

        用**连续线段**而不是一串小圆点 —— 点串在放大后是一团团斑点，像球上长了霉；
        线段才是「丝」。加色 blit 不看 alpha，所以颜色必须先按亮度乘好再画。
        """
        key = ("fil", tuple(hot), size)
        hit = self._spr.get(key)
        if hit is not None:
            return hit
        s = pygame.Surface((size, size))
        s.fill((0, 0, 0))
        cc = size / 2.0
        R = size / 2.0
        rnd = random.Random(20261206)
        warm = (255, 188, 138)
        for i in range(9):
            col = hot if i % 3 == 0 else warm
            a0 = rnd.uniform(0.0, math.tau)
            span = rnd.uniform(0.9, 1.9)
            rr0 = R * rnd.uniform(0.26, 0.80)
            wd = max(1, int(R * rnd.uniform(0.008, 0.018)))
            gain = rnd.uniform(0.70, 1.25)
            steps = 20
            prev = None
            for j in range(steps):
                f = j / (steps - 1.0)
                a = a0 + span * f
                rr = rr0 * (1.0 + 0.12 * math.sin(f * 4.4 + i))
                px = cc + math.cos(a) * rr
                py = cc + math.sin(a) * rr * 0.94          # 纵向压一点 = 贴着球面
                if prev is not None:
                    k = (math.sin(math.pi * f) ** 0.9) * gain
                    k *= 1.0 - 0.62 * _clamp01((rr / R - 0.55) / 0.45)   # 球缘自遮挡
                    if k > 0.03:
                        pygame.draw.line(s, (min(255, int(col[0] * k)),
                                             min(255, int(col[1] * k)),
                                             min(255, int(col[2] * k))),
                                         (int(prev[0]), int(prev[1])),
                                         (int(px), int(py)), wd)
                prev = (px, py)
        self._spr[key] = s
        return s

    def _make_spiral(self, size):
        """球面上的湍流涡旋：三条旋臂，旋转起来就是「等离子在流」。"""
        s = pygame.Surface((size, size), pygame.SRCALPHA)
        cc = size / 2.0
        R = size / 2.0
        for arm in range(3):
            for i in range(64):
                f = i / 64.0
                rr = R * (0.20 + 0.74 * f)
                a = math.tau * arm / 3.0 + f * 4.4
                aa = int(120 * math.sin(math.pi * f) ** 1.2)
                if aa <= 3:
                    continue
                x = cc + math.cos(a) * rr
                y = cc + math.sin(a) * rr
                pygame.draw.circle(s, (96, 34, 18, aa), (int(x), int(y)),
                                   max(1, int(2.6 * (0.45 + f))))
        return s

    def _glow(self, color, size):
        """按 (颜色, 尺寸) 缓存的径向辉光（尺寸量化到 6px，避免逐帧 smoothscale）。"""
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
        if len(self._glow_cache) > 220:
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
                a = int(255 * (1.0 - d) ** 2)
                surf.set_at((x, y), (color[0], color[1], color[2], a))
        return surf

    def _make_backdrop(self, sw, sh):
        """机房底图（一次烘好）：安全壳八边形 + 放射状加强筋 + 地面网格 + 角部警示条。

        演出主体只有六个控制棒驱动机构和中央核心，底图要把「腔体很大、很工业」垫出来，
        否则画面会显得空。
        """
        s = pygame.Surface((sw, sh), pygame.SRCALPHA)
        cx, cy = sw / 2.0, sh * 0.47
        unit = min(sw, sh)

        # ---- 安全壳：两层八边形 + 8 根辐射状加强筋 + 螺栓 ----
        for rr, a, w in ((0.92, 54, 2), (0.66, 34, 1)):
            r = unit * 0.5 * rr
            pts = [(cx + math.cos(math.tau * k / 8 + math.pi / 8) * r,
                    cy + math.sin(math.tau * k / 8 + math.pi / 8) * r * 0.86)
                   for k in range(8)]
            pygame.draw.polygon(s, (74, 92, 110, a), pts, w)
            for px, py in pts:
                pygame.draw.circle(s, (86, 104, 122, a), (int(px), int(py)), 3, 1)
        for k in range(8):
            a = math.tau * k / 8 + math.pi / 8
            pygame.draw.line(s, (60, 76, 92, 26),
                             (cx + math.cos(a) * unit * 0.30, cy + math.sin(a) * unit * 0.26),
                             (cx + math.cos(a) * unit * 0.46, cy + math.sin(a) * unit * 0.40), 1)

        # ---- 远处三道椭圆（腔体纵深）----
        for rr, a in ((0.30, 26), (0.46, 18), (0.62, 12)):
            r = int(unit * rr * 2.0)
            rect = pygame.Rect(0, 0, r, int(r * 0.62))
            rect.center = (int(cx), int(cy))
            try:
                pygame.draw.ellipse(s, (78, 96, 112, a), rect, 1)
            except Exception:
                pass

        # ---- 地面网格（越往下越疏）----
        gap = 34
        y = int(sh * 0.60)
        i = 0
        while y < sh + gap:
            a = max(0, 38 - i * 6)
            if a <= 0:
                break
            pygame.draw.line(s, (56, 70, 86, a), (0, y), (sw, y), 1)
            y += gap
            gap = int(gap * 1.15)
            i += 1
        for x in range(-60, sw + 60, 88):
            pygame.draw.line(s, (52, 66, 82, 14), (x, int(sh * 0.56)), (x, sh), 1)

        # ---- 左右主输送管 ----
        for sx in (int(sw * 0.10), int(sw * 0.90)):
            pygame.draw.rect(s, (44, 54, 66, 40), pygame.Rect(sx - 9, 0, 18, sh))
            pygame.draw.line(s, (72, 88, 104, 60), (sx - 9, 0), (sx - 9, sh), 1)
            pygame.draw.line(s, (72, 88, 104, 60), (sx + 9, 0), (sx + 9, sh), 1)
            for yy in range(20, sh, 74):
                pygame.draw.line(s, (72, 88, 104, 44), (sx - 9, yy), (sx + 9, yy), 1)

        # ---- 角部警示条（工业黄黑，压得很暗只作质感）----
        for ox in (0, sw):
            for oy in (0, sh):
                for k in range(7):
                    d = 26 + k * 15
                    pygame.draw.line(s, (92, 76, 34, 40),
                                     (ox, oy + d * (1 if oy == 0 else -1)),
                                     (ox + d * (1 if ox == 0 else -1), oy), 5)
        return s

    def _make_vignette(self, sw, sh):
        v = pygame.Surface((sw, sh), pygame.SRCALPHA)
        cx, cy = sw / 2.0, sh / 2.0
        maxd = math.hypot(cx, cy)
        step = 8
        for y in range(0, sh, step):
            for x in range(0, sw, step):
                d = math.hypot(x + step / 2 - cx, y + step / 2 - cy) / maxd
                a = int(215 * _clamp01((d - 0.52) / 0.48) ** 1.6)
                if a <= 0:
                    continue
                v.fill((0, 0, 0, a), pygame.Rect(x, y, step, step))
        return v

    def _make_panel(self, w, h):
        p = pygame.Surface((w, h), pygame.SRCALPHA)
        p.fill((12, 14, 18, 212))
        pygame.draw.line(p, (58, 64, 74, 210), (0, h - 1), (w, h - 1), 1)
        return p
