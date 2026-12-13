"""反应堆腔室的「过场级」渲染层（观察窗 / 控制台 / K 键只读视图共用）。

旧画法的硬伤：光束是三条同心直线（截面只有 3 级色阶，还带锯齿），
堆芯是一个 16 层同心圆叠出来的粉色圆饼，腔室是纯黑矩形，全画面没有一次泛光。
本模块按参考视频的思路重做四件事：

1. **腔室底**：深色竖渐变 + 体积尘雾 + 中心环境光 + 四角遮光板，按 (尺寸, 色调) 烘一次复用；
2. **光束**：预渲染「垂直渐变 + 端部收细」的光束贴图，缩放/旋转后一次加色 blit，
   再沿轴补能量脉冲 —— 光是有体积的，不是一条线；
3. **堆芯**：逐像素等离子球（径向色阶 + 伪湍流 + 球缘光）+ 日冕射线 + 变形光斑；
   **没有反应堆外壳**——这一型是「裸芯」堆，四周不画承压环、桁架与导轨，
   光束直接从腔体里射进来打亮核心，画面上只留核心本身（外壳会把核心挤成一个靶心）；
4. **泛光**：加色层 1/8 降采样后放大回叠，光束交汇处自然过曝成白 —— 这一步是
   「像光」和「像贴纸」的分界。

所有贴图都带缓存，逐帧只做合成与少量缩放。颜色一律**预乘**（RGB 已乘 alpha），
这样加色 blit 不会把透明区的整块颜色也加进去。
"""

import math
import random

import pygame


def _clamp01(v):
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)


def _lerp(a, b, f):
    return a + (b - a) * f


def _lerp_col(c0, c1, f):
    return (int(c0[0] + (c1[0] - c0[0]) * f),
            int(c0[1] + (c1[1] - c0[1]) * f),
            int(c0[2] + (c1[2] - c0[2]) * f))


# ---------------------------------------------------------------------------
# 共用激光（观察窗 / 控制台 / K 视图 / 开场演出 / 关机演出）
# ---------------------------------------------------------------------------
def draw_beam(layer, fx, x1, y1, x2, y2, color, hot, width, k, t=0.0, seed=0,
              core=True, pulse=True, nozzle=True):
    """画一道**与反应堆界面完全同款**的激光，直接加色累加到 `layer` 上。

    `layer` 必须是**黑底不透明**的加色层（最后用 `BLEND_RGB_ADD` 合回画面）。
    坐标为 layer 本地坐标（调用方自己扣掉偏移）。

    截面来自 `fx.beam_img()`：白热芯 → 主色 → 边缘透明，是一段连续渐变，
    不是几条叠起来的直线；缩放到任意长度都不会出现刀切边。
    再补三样东西，少了任何一样都会从「激光」退化成「光柱」：

    - **白热芯**：3 段几乎笔直的细线，只在两端各留极小抖动（段数一多就成折角楼梯）；
    - **能量脉冲**：一颗沿束流动的低亮度大光斑，表示这条束在「供能」；
    - **喷口星芒**：束根的横向镜头光，让光束从发生器里「长出来」而不是凭空出现。

    开场演出与关机演出都走这一个函数 —— 三处界面共用一份实现，画质才不会各自跑偏。
    """
    dx, dy = x2 - x1, y2 - y1
    seg = math.hypot(dx, dy)
    k = _clamp01(k)
    if seg < 6.0 or k <= 0.02:
        return
    ux, uy = dx / seg, dy / seg
    bw = max(4, int(width))
    ang = -math.degrees(math.atan2(dy, dx))
    img = fx.beam_img(color, hot, seg, bw, ang, k)
    layer.blit(img, img.get_rect(center=(int((x1 + x2) * 0.5), int((y1 + y2) * 0.5))),
               special_flags=pygame.BLEND_RGB_ADD)

    if core:
        core_w = max(1, min(2, bw // 7))
        ck = int(140 + 80 * k)
        n_seg = 3
        jt = bw * 0.055
        for si in range(n_seg):
            f0 = si / n_seg
            f1 = (si + 1) / n_seg
            j0 = math.sin(t * 9.0 + si * 2.1 + seed) * jt
            j1 = math.sin(t * 9.0 + (si + 1) * 2.1 + seed) * jt
            pygame.draw.line(layer, (ck, ck, ck),
                             (int(x1 + dx * f0 - uy * j0), int(y1 + dy * f0 + ux * j0)),
                             (int(x1 + dx * f1 - uy * j1), int(y1 + dy * f1 + ux * j1)),
                             core_w)
    if pulse:
        ph = (t * 0.62 + seed * 0.17) % 1.0
        fx.add_glow(layer, hot, int(max(10, bw * 3.6)),
                    (x1 + dx * ph, y1 + dy * ph), 0.12 + 0.20 * ph, 2.1)
    if nozzle:
        fl = fx.flare(color, int(max(16, bw * 5.0)), 1.0)
        layer.blit(fl, fl.get_rect(center=(int(x1), int(y1))),
                   special_flags=pygame.BLEND_RGB_ADD)


def bloom_add(surface, layer, strength=0.5, div=8, cache=None):
    """把黑底加色层降采样再放大（放大即廉价模糊），按强度加色叠回画面。

    `cache` 传一个 dict 可以复用中间 Surface，避免每帧 1080p 重新分配。
    """
    if strength <= 0.01 or layer is None:
        return
    w, h = surface.get_size()
    q = max(4, int(div))
    sw, sh = max(2, w // q), max(2, h // q)
    small = mid = None
    if cache is not None:
        if cache.get("size") != (w, h):
            cache.clear()
            cache["size"] = (w, h)
            cache["small"] = pygame.Surface((sw, sh))
            cache["mid"] = pygame.Surface((w, h))
        small, mid = cache["small"], cache["mid"]
    try:
        if small is None:
            small = pygame.transform.scale(layer, (sw, sh))
            mid = pygame.transform.smoothscale(small, (w, h))
        else:
            pygame.transform.scale(layer, (sw, sh), small)
            pygame.transform.smoothscale(small, (w, h), mid)
        k = int(255 * _clamp01(strength))
        if k < 255:
            mid.fill((k, k, k), special_flags=pygame.BLEND_RGB_MULT)
        surface.blit(mid, (0, 0), special_flags=pygame.BLEND_RGB_ADD)
    except Exception:
        pass


class ChamberFX:
    """腔室渲染器：无状态（除缓存外），可以挂在状态对象上长期复用。"""

    _GAS_TINTS = ((28, 34, 68), (18, 44, 62), (46, 30, 62))

    def __init__(self, quality=1.0):
        self.quality = float(quality)
        self._spr = {}          # 通用贴图缓存
        self._glow = {}         # 预乘径向辉光
        self._bg = {}           # 腔室底图（含尘雾层）

    # ---------------------------------------------------------------- 基础贴图
    def _glow_base(self, color, power):
        key = (tuple(color), round(float(power), 2))
        hit = self._spr.get(key)
        if hit is not None:
            return hit
        n = 96
        s = pygame.Surface((n, n))
        r = n / 2.0
        for y in range(n):
            for x in range(n):
                d = math.hypot(x + 0.5 - r, y + 0.5 - r) / r
                if d >= 1.0:
                    continue
                a = (1.0 - d) ** power
                s.set_at((x, y), (int(color[0] * a), int(color[1] * a),
                                  int(color[2] * a)))
        self._spr[key] = s
        return s

    def glow(self, color, size, power=2.0):
        """预乘径向辉光（尺寸量化到 6px，避免逐帧 smoothscale）。"""
        size = max(8, int(size) // 6 * 6)
        key = (tuple(color), size, round(float(power), 2))
        hit = self._glow.get(key)
        if hit is not None:
            return hit
        base = self._glow_base(color, power)
        surf = base if size == 96 else pygame.transform.smoothscale(base, (size, size))
        if len(self._glow) > 260:
            self._glow.clear()
        self._glow[key] = surf
        return surf

    def add_glow(self, target, color, size, center, alpha=1.0, power=2.0):
        """往加色层贴一颗辉光。"""
        if size < 4 or alpha <= 0.01:
            return
        g = self.glow(color, size, power)
        if alpha < 0.999:
            g = g.copy()
            k = int(255 * _clamp01(alpha))
            g.fill((k, k, k), special_flags=pygame.BLEND_RGB_MULT)
        target.blit(g, g.get_rect(center=(int(center[0]), int(center[1]))),
                    special_flags=pygame.BLEND_RGB_ADD)

    def flare(self, color, size, ratio=1.0):
        """四芒星（预乘）。光条由一串半径递减的小光斑串出来，两端自然收细。"""
        size = max(16, int(size) // 8 * 8)
        rk = round(float(ratio), 2)
        key = ("flare", tuple(color), size, rk)
        hit = self._spr.get(key)
        if hit is not None:
            return hit
        w = max(size, int(size * rk))
        s = pygame.Surface((w, size))
        ccx, ccy = w // 2, size // 2
        tmp = pygame.Surface((w, size), pygame.SRCALPHA)
        n = 13
        for i in range(n):
            f = -1.0 + 2.0 * i / (n - 1)
            k = (1.0 - abs(f)) ** 1.6
            if k <= 0.03:
                continue
            rad = max(4, int(size * 0.26 * k))
            spr = self.glow(color, rad)
            sp = spr.copy()
            sp.fill((int(255 * 0.72 * k), ) * 3, special_flags=pygame.BLEND_RGB_MULT)
            tmp.blit(sp, sp.get_rect(center=(ccx + int(f * (w / 2.0 - rad / 2.0)), ccy)),
                     special_flags=pygame.BLEND_RGB_ADD)
        n2 = 8
        for i in range(n2):
            f = -1.0 + 2.0 * i / (n2 - 1)
            k = (1.0 - abs(f)) ** 1.6
            if k <= 0.03:
                continue
            rad = max(4, int(size * 0.19 * k))
            spr = self.glow(color, rad)
            sp = spr.copy()
            sp.fill((int(255 * 0.6 * k), ) * 3, special_flags=pygame.BLEND_RGB_MULT)
            tmp.blit(sp, sp.get_rect(center=(ccx, ccy + int(f * (size / 2.0 - rad / 2.0)))),
                     special_flags=pygame.BLEND_RGB_ADD)
        base = self.glow(color, size)
        tmp.blit(base, base.get_rect(center=(ccx, ccy)), special_flags=pygame.BLEND_RGB_ADD)
        pygame.draw.circle(tmp, (255, 255, 255, 150), (ccx, ccy), max(1, size // 20))
        s.blit(tmp, (0, 0))
        self._spr[key] = s
        return s

    def beam(self, color, hot):
        """光束贴图（预乘）：横轴 = 沿光束方向，纵轴 = 截面亮度分布。

        截面：白热芯 → 主色 → 边缘透明；端部各留 10% 淡出，避免缩放后出现刀切边。
        """
        key = ("beam", tuple(color), tuple(hot))
        hit = self._spr.get(key)
        if hit is not None:
            return hit
        w, h = 192, 64
        s = pygame.Surface((w, h))
        s.fill((0, 0, 0))
        hh = h / 2.0
        for y in range(h):
            dy = abs(y + 0.5 - hh) / hh
            if dy >= 1.0:
                continue
            fall = (1.0 - dy) ** 1.75
            core = max(0.0, 1.0 - dy / 0.42) ** 1.9      # 白热芯
            col = _lerp_col(color, hot, core)
            for x in range(w):
                fx = x / (w - 1.0)
                taper = min(1.0, fx / 0.07) ** 0.6
                a = fall * taper
                if a <= 0.004:
                    continue
                s.set_at((x, y), (int(col[0] * a), int(col[1] * a), int(col[2] * a)))
        self._spr[key] = s
        return s

    def orb(self, color, hot):
        """等离子球（预乘）：径向色阶 + 伪湍流 + 球缘光 + 边缘柔收。"""
        key = ("orb", tuple(color), tuple(hot))
        hit = self._spr.get(key)
        if hit is not None:
            return hit
        n = 128
        s = pygame.Surface((n, n), pygame.SRCALPHA)
        cc = n / 2.0
        r = n / 2.0 - 1.0
        # 暗边必须**保留色相**：早期写死「红多绿少」做暖暗部，紫白核心就被套了一圈
        # muddy 的棕环，缩到窗口里像球上糊了层泥。这里按主色整体压暗，暗部仍读作同色。
        dark = (int(color[0] * 0.30), int(color[1] * 0.26), int(color[2] * 0.34))
        for y in range(n):
            for x in range(n):
                dx, dy = x + 0.5 - cc, y + 0.5 - cc
                d = math.hypot(dx, dy) / r
                if d > 1.0:
                    continue
                # 径向色阶：心白 → 主色 → 暗边
                if d < 0.20:
                    col = _lerp_col(hot, color, (d / 0.20) ** 1.4)
                elif d < 0.78:
                    col = _lerp_col(color, dark, max(0.0, (d - 0.20) / 0.58))
                else:
                    col = _lerp_col(dark, (int(color[0] * 0.17), int(color[1] * 0.13),
                                           int(color[2] * 0.20)), (d - 0.78) / 0.22)
                # 伪湍流：角度 + 半径两个方向的正弦叠加，看着像在翻滚
                ang = math.atan2(dy, dx)
                tur = (math.sin(ang * 3.0 + d * 13.0) * 0.44
                       + math.sin(ang * 7.0 - d * 21.0) * 0.30
                       + math.sin(ang * 12.0 + d * 9.0) * 0.16
                       + math.sin(d * 33.0) * 0.18)
                f = 1.0 + 0.30 * tur * (0.25 + 0.75 * d)
                # 球缘光：贴着边缘反而更亮一圈 —— 人眼判断「这是个球」的关键。
                # 但强度必须克制：过强会在球外缘烧出一圈「生硬白环」。
                rim = math.exp(-((d - 0.88) ** 2) / 0.0150) * 0.34
                col = (min(255, int(col[0] * f + hot[0] * rim)),
                       min(255, int(col[1] * f + hot[1] * rim * 0.9)),
                       min(255, int(col[2] * f + hot[2] * rim * 0.8)))
                # 边缘宽收弧（0.09 太窄，缩小后就是「剪出来的圆」）
                aa = int(255 * _clamp01((1.0 - d) / 0.22) ** 1.8)
                s.set_at((x, y), (col[0], col[1], col[2], aa))
        self._spr[key] = s
        return s

    def swirl(self, color, size=128):
        """球面上的湍流涡旋：三条旋臂，旋转起来就是「等离子在流」。"""
        key = ("swirl", tuple(color), size)
        hit = self._spr.get(key)
        if hit is not None:
            return hit
        s = pygame.Surface((size, size), pygame.SRCALPHA)
        cc = size / 2.0
        R = size / 2.0
        dark = (int(color[0] * 0.34), int(color[1] * 0.16), int(color[2] * 0.26))
        for arm in range(3):
            for i in range(56):
                f = i / 56.0
                rr = R * (0.18 + 0.72 * f)
                a = math.tau * arm / 3.0 + f * 4.6
                aa = int(110 * math.sin(math.pi * f) ** 1.3)
                if aa <= 3:
                    continue
                pygame.draw.circle(s, (*dark, aa),
                                   (int(cc + math.cos(a) * rr), int(cc + math.sin(a) * rr)),
                                   max(1, int(2.4 * (0.4 + f))))
        self._spr[key] = s
        return s

    def filaments(self, color, hot, size=160):
        """球面等离子细丝（预乘）：几条弯折的亮丝，与暗涡旋反向旋转。

        只有暗涡旋时球面是一块「脏糖霜」；补上亮丝才看得出等离子在球面上流动，
        这也是参考视频里堆芯最抓眼的一层。
        """
        key = ("fil", tuple(color), tuple(hot), size)
        hit = self._spr.get(key)
        if hit is not None:
            return hit
        s = pygame.Surface((size, size))
        s.fill((0, 0, 0))
        cc = size / 2.0
        R = size / 2.0
        rnd = random.Random(31337)
        for i in range(11):
            bright = hot if i % 3 == 0 else color
            a0 = rnd.uniform(0.0, math.tau)
            span = rnd.uniform(0.55, 1.50)
            rr0 = R * rnd.uniform(0.22, 0.86)
            wd = max(1, int(R * rnd.uniform(0.018, 0.045)))
            gain = rnd.uniform(0.34, 0.78)
            steps = 24
            for j in range(steps):
                f = j / (steps - 1.0)
                a = a0 + span * f
                rr = rr0 * (1.0 + 0.10 * math.sin(f * 5.2 + i))
                px = int(cc + math.cos(a) * rr)
                py = int(cc + math.sin(a) * rr * 0.94)      # 纵向压一点 = 贴着球面
                k = (math.sin(math.pi * f) ** 1.1) * gain
                k *= 1.0 - 0.55 * _clamp01((rr / R - 0.55) / 0.45)   # 球缘自遮挡
                if k <= 0.03:
                    continue
                pygame.draw.circle(s, (int(bright[0] * k), int(bright[1] * k),
                                       int(bright[2] * k)), (px, py), wd)
        self._spr[key] = s
        return s

    def rays(self, color, count=18):
        """日冕射线（预乘）：径向尖刺，中心强、外圈消失，整体可缓慢旋转。"""
        key = ("rays", tuple(color), count)
        hit = self._spr.get(key)
        if hit is not None:
            return hit
        n = 224
        s = pygame.Surface((n, n))
        s.fill((0, 0, 0))
        cc = n / 2.0
        for y in range(n):
            for x in range(n):
                dx, dy = x + 0.5 - cc, y + 0.5 - cc
                d = math.hypot(dx, dy) / cc
                if d >= 1.0 or d < 0.06:
                    continue
                ang = math.atan2(dy, dx)
                spike = max(0.0, math.cos(ang * count * 0.5)) ** 14
                if spike <= 0.01:
                    continue
                a = spike * ((1.0 - d) ** 2.2) * min(1.0, (d - 0.06) / 0.18 + 0.35)
                if a <= 0.004:
                    continue
                s.set_at((x, y), (int(color[0] * a), int(color[1] * a),
                                  int(color[2] * a)))
        self._spr[key] = s
        return s

    # ---------------------------------------------------------------- 腔室底
    def backdrop(self, surface, rect, t, core, heat):
        """腔室底：竖渐变 + 体积尘雾 + 中心环境光 + 角部遮光板。按 (尺寸, 暖度档) 缓存。"""
        inner = pygame.Rect(rect)
        if inner.w < 8 or inner.h < 8:
            return
        warm = int(round(_clamp01(heat) * 4))       # 0..4 档，避免每帧重烘
        key = (inner.size, tuple(core), warm)
        entry = self._bg.get(key)
        if entry is None or entry[0].get_size() != inner.size:
            entry = self._make_backdrop(inner.size, core, warm / 4.0)
            if len(self._bg) > 10:
                self._bg.clear()
            self._bg[key] = entry
        bg, gas = entry

        surface.blit(bg, inner.topleft)

        # 尘雾缓慢漂移（整层低频平移，几乎不花时间，但画面会「活」）
        if gas is not None:
            ox = int(math.sin(t * 0.09) * 10)
            oy = int(math.cos(t * 0.07) * 6)
            surface.blit(gas, (inner.x + ox, inner.y + oy))

    def _make_backdrop(self, size, core, heat):
        """腔室底图：竖渐变 + 尘雾 + 中心环境光 + 四角遮光板。

        **刻意不画钢构**：这一型反应堆是裸芯，没有外壳 / 承压环 / 桁架 / 导轨。
        上一版那 12 根向心桁架 + 两道刻度环在玩家眼里就是「反应堆外壳」，
        把核心读成靶心靶盘；去掉之后只剩一团等离子悬在腔体里，光束从暗处打进来。
        """
        w, h = size
        surf = pygame.Surface((w, h))
        # ---- 竖向渐变：舱底比舱顶暗（上方有检修灯的感觉）----
        col = pygame.Surface((1, max(2, h)))
        for y in range(max(2, h)):
            f = y / max(1.0, h - 1.0)
            col.set_at((0, y), (int(11 - 4 * f), int(13 - 4 * f), int(21 - 6 * f)))
        surf.blit(pygame.transform.scale(col, (w, h)), (0, 0))

        # ---- 体积尘雾：低分辨率随机光斑 → 放大，天然就是软云 ----
        gw, gh = max(8, w // 8), max(8, h // 8)
        gas = pygame.Surface((gw, gh))
        gas.fill((0, 0, 0))
        rnd = random.Random(4242 + w * 7 + h * 3)
        for i in range(46):
            cx = rnd.uniform(-0.15, 1.15) * gw
            cy = rnd.uniform(-0.15, 1.15) * gh
            rad = int(max(12, rnd.uniform(0.22, 0.62) * gw) // 6 * 6)
            col2 = self._GAS_TINTS[i % len(self._GAS_TINTS)]
            k = rnd.uniform(0.22, 0.60)
            g = self.glow(tuple(int(c * k) for c in col2), rad, 1.6)
            gp = g.copy()
            gas.blit(gp, gp.get_rect(center=(int(cx), int(cy))),
                     special_flags=pygame.BLEND_RGB_ADD)
        gas_big = pygame.transform.smoothscale(gas, (w, h))
        surf.blit(gas_big, (0, 0), special_flags=pygame.BLEND_RGB_ADD)

        # ---- 中心环境光：堆芯把整个腔体染亮一点 ----
        amb = self.glow(core, int(min(w, h) * 1.30), 2.4).copy()
        amb.fill((int(255 * (0.09 + 0.09 * heat)),) * 3, special_flags=pygame.BLEND_RGB_MULT)
        surf.blit(amb, amb.get_rect(center=(w // 2, int(h * 0.5))),
                  special_flags=pygame.BLEND_RGB_ADD)

        # ---- 角部遮光板：四角各一块斜切暗板，把画面「框」住（不构成外壳）----
        ccx, ccy = w * 0.5, h * 0.5
        for sx, sy in ((0, 0), (w, 0), (0, h), (w, h)):
            kx = 1 if sx == 0 else -1
            ky = 1 if sy == 0 else -1
            pts = [(sx, sy), (sx + kx * w * 0.13, sy), (sx, sy + ky * h * 0.20)]
            pygame.draw.polygon(surf, (9, 11, 17), pts)
            pygame.draw.line(surf, (34, 40, 54), pts[1], pts[2], 1)
        return surf, gas_big

    # ---------------------------------------------------------------- 加色层
    @staticmethod
    def new_layer(size):
        s = pygame.Surface(size)
        s.fill((0, 0, 0))
        return s

    @staticmethod
    def _blit_add(target, layer, pos):
        target.blit(layer, pos, special_flags=pygame.BLEND_RGB_ADD)

    def bloom(self, surface, layer, rect, strength=0.5, div=8):
        """加色层泛光：降采样 → 放大（放大即模糊）→ 按强度加色叠回画面。"""
        if strength <= 0.01 or layer is None:
            return
        w, h = rect.size
        q = max(4, div)
        try:
            small = pygame.transform.scale(layer, (max(2, w // q), max(2, h // q)))
            mid = pygame.transform.smoothscale(small, (w, h))     # 一步放大 = 双线性模糊
            k = int(255 * _clamp01(strength))
            if k < 255:
                mid.fill((k, k, k), special_flags=pygame.BLEND_RGB_MULT)
            surface.blit(mid, rect.topleft, special_flags=pygame.BLEND_RGB_ADD)
        except Exception:
            pass
    # ---------------------------------------------------------------- 玻璃
    def _glass_layers(self, w, h):
        """玻璃叠加层（斜向反光 + 暗角 + 扫描线）—— 尺寸不变就烘一次。"""
        key = (w, h)
        hit = self._spr.get(("glass", w, h))
        if hit is not None:
            return hit
        # 斜向反光带（很淡，但一眼就能看出「隔着玻璃」）
        glare = pygame.Surface((w, h), pygame.SRCALPHA)
        band = max(8, int(w * 0.16))
        for i in range(band):
            x = -h + i + int(w * 0.10)
            a = int(15 * math.sin(math.pi * i / band) ** 1.4)
            if a <= 0:
                continue
            pygame.draw.line(glare, (210, 230, 255, a), (x, h), (x + h, 0), 2)
        # 暗角（四边向内逐层加深，把视线压回中央）
        vg = pygame.Surface((w, h), pygame.SRCALPHA)
        steps = 16
        for i in range(steps):
            a = int(50 * (1 - i / steps) ** 2)
            if a <= 0:
                continue
            inset = int(i * min(w, h) * 0.030)
            pygame.draw.rect(vg, (0, 0, 0, a), (inset, inset, w - inset * 2, h - inset * 2),
                             max(2, inset // 3 + 2), border_radius=6)
        # 扫描线：1px 竖条按行填色再横向拉满；alpha 必须极低，
        # 7 就已经在暗部看出明显的横条纹了（暗背景对小 alpha 极其敏感）。
        col = pygame.Surface((1, h), pygame.SRCALPHA)
        for y in range(0, h, 4):
            col.set_at((0, y), (140, 190, 245, 3))
        scan = pygame.transform.scale(col, (w, h))
        # 三张叠加层合成一张：1080p 下每次 blit 都是一百万像素，
        # 分开贴三遍等于白花两遍的时间（内容完全静态，没有分开的必要）
        merged = pygame.Surface((w, h), pygame.SRCALPHA)
        merged.blit(glare, (0, 0))
        merged.blit(vg, (0, 0))
        merged.blit(scan, (0, 0))
        if len(self._spr) > 460:
            self._spr.clear()
        self._spr[key] = merged
        return merged

    def glass(self, surface, rect, t, core):
        """观察窗玻璃：斜向反光 + 暗角 + 细扫描线（叠加层按尺寸缓存）。"""
        w, h = rect.size
        if w < 8 or h < 8:
            return
        layers = self._glass_layers(w, h)
        surface.blit(layers, rect.topleft)

    # ---------------------------------------------------------------- 光束
    def beam_img(self, color, hot, length, width, angle, k):
        """取一张「已缩放 + 已旋转 + 已按强度预乘」的光束图（按桶缓存，逐帧零分配）。"""
        lb = max(8, int(length) // 6 * 6)
        wb = max(4, int(width))
        ab = int(round(angle / 2.0))            # 2° 一档
        kb = max(0, min(8, int(round(k * 8))))
        key = ("bi", tuple(color), tuple(hot), lb, wb, ab, kb)
        hit = self._spr.get(key)
        if hit is not None:
            return hit
        src = self.beam(color, hot)
        img = pygame.transform.smoothscale(src, (lb, wb))
        # rotozoom 才是抗锯齿的；transform.rotate 是最近邻，放大看是棋盘格
        img = pygame.transform.rotozoom(img, angle, 1.0)
        kk = int(255 * kb / 8.0)
        if kk < 255:
            img.fill((kk, kk, kk), special_flags=pygame.BLEND_RGB_MULT)
        if len(self._spr) > 460:
            self._spr.clear()
        self._spr[key] = img
        return img

    # ---------------------------------------------------------------- 主体
    def draw_light(self, surface, rect, t, core, hot, beams,
                   core_r, heat=0.5, bloom_strength=0.55, core_gain=1.0):
        """画光束 + 堆芯到加色层，泛光合成后叠到 surface。

        beams: [(x1, y1, x2, y2, color, intensity, width)] —— 屏幕坐标。
        """
        w, h = rect.size
        if w < 16 or h < 16:
            return
        layer = self.new_layer((w, h))
        ox, oy = rect.x, rect.y
        cx, cy = w * 0.5, h * 0.5
        cr = max(6.0, float(core_r))
        flick = 0.86 + 0.14 * math.sin(t * 3.4)

        # ---------- 光束 ----------
        for bi, (x1, y1, x2, y2, col, inten, bw) in enumerate(beams):
            if inten <= 0.02:
                continue
            dx, dy = x2 - x1, y2 - y1
            full = math.hypot(dx, dy)
            if full < 8.0:
                continue
            ux, uy = dx / full, dy / full
            # 停在球面上（不能从堆芯上穿过去）
            stop = min(full * 0.92, cr * 0.94)
            ex, ey = x2 - ux * stop, y2 - uy * stop
            seg = math.hypot(ex - x1, ey - y1)
            if seg < 6.0:
                continue
            k = _clamp01(inten * flick * (0.90 + 0.10 * math.sin(t * 11.0 + bi * 2.3)))
            draw_beam(layer, self, x1 - ox, y1 - oy, ex - ox, ey - oy,
                      col, hot, bw, k, t=t, seed=bi)

        # ---------- 堆芯 ----------
        pulse = 1.0 + 0.045 * math.sin(t * 3.1) + 0.025 * math.sin(t * 7.7)
        gcx, gcy = cx, cy
        # 环境光：大范围低强度，把腔体染亮
        self.add_glow(layer, core, int(cr * (6.4 + 1.4 * heat) * pulse), (gcx, gcy),
                      0.30 * core_gain, 2.3)
        self.add_glow(layer, core, int(cr * 3.1 * pulse), (gcx, gcy),
                      0.52 * core_gain, 2.0)
        # 日冕射线（缓慢自转）：范围要收在球体附近，再大就会抢主次
        rs = self.rays(core, 18)
        ra = pygame.transform.rotozoom(rs, -t * 6.0, (cr * 3.3) / 112.0)
        ra2 = ra.copy()
        ra2.fill((150, 150, 150), special_flags=pygame.BLEND_RGB_MULT)
        layer.blit(ra2, ra2.get_rect(center=(int(gcx), int(gcy))),
                   special_flags=pygame.BLEND_RGB_ADD)
        # 变形光斑（横向拉伸的镜头光，越过球体两端）
        st = self.flare(hot, int(cr * 2.6), 2.6)
        st2 = st.copy()
        st2.fill((74, 74, 74), special_flags=pygame.BLEND_RGB_MULT)
        layer.blit(st2, st2.get_rect(center=(int(gcx), int(gcy))),
                   special_flags=pygame.BLEND_RGB_ADD)
        # 等离子球
        orb = self.orb(core, hot)
        R = int(max(8, cr * 2))
        o = pygame.transform.smoothscale(orb, (R, R))
        layer.blit(o, o.get_rect(center=(int(gcx), int(gcy))))
        if R >= 40:
            sw = self.swirl(core, 128)
            swr = pygame.transform.rotozoom(sw, t * 13.0, (R * 1.02) / 128.0)
            layer.blit(swr, swr.get_rect(center=(int(gcx), int(gcy))))
            # 亮丝反向慢转：与暗涡旋相对运动，球面才有「等离子在翻滚」的层次
            fil = self.filaments(core, hot, 160)
            fi = pygame.transform.rotozoom(fil, -t * 8.0, (R * 0.98) / 160.0)
            fi = fi.copy()
            fi.fill((132, 132, 132), special_flags=pygame.BLEND_RGB_MULT)
            layer.blit(fi, fi.get_rect(center=(int(gcx), int(gcy))),
                       special_flags=pygame.BLEND_RGB_ADD)
        # 白热内芯（宁可欠一点：过曝会把球烧成一坨白饼，结构全没了）
        self.add_glow(layer, hot, int(cr * 0.95 * pulse), (gcx, gcy),
                      0.26 * core_gain, 1.7)

        self.bloom(surface, layer, rect, bloom_strength)
        self._blit_add(surface, layer, rect.topleft)
