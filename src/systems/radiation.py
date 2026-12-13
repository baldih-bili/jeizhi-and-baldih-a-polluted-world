import math
import random

from src.core.geometry import point_in_poly, dist_to_poly_edge, poly_centroid, poly_bbox

LEVEL_ORDER = ["safe", "low", "medium", "high", "extreme"]


def _effective_radius(src, max_r):
    """源的影响半径：优先用自身 radius，否则用全局 max_radius。"""
    r = src.get("radius", 0)
    if r and r > 0:
        return float(r)
    if max_r and max_r > 0:
        return float(max_r)
    return 800.0


def zone_center(zone):
    """辐射区代表中心（用于 HUD/小地图标记）：多边形的质心或包围盒中心。"""
    polys = zone.get("polys")
    if polys:
        allpts = [p for poly in polys for p in poly]
        c = poly_centroid(allpts)
        return c
    return zone.get("x", 0.0), zone.get("y", 0.0)


class RadiationSystem:
    """动态辐射场系统。

    辐射强度由玩家与各**不规则多边形辐射区**的位置关系决定：
      - 位于多边形内部 → 该区强度（平台）
      - 位于多边形外部 → 按到边界的最短距离做平滑衰减（smoothstep），
        超过 falloff 距离后贡献归零，形成自然缓冲区。
    任何位置都叠加一层微量环境辐射与随机噪声。
    """

    def __init__(self, config):
        self.config = config
        self.level_label = "安全区"
        self.dose = 0.0
        self.current_rate = 0.0
        self.noise = 0.0
        self.reload_config(config)

    def reload_config(self, config):
        self.config = config
        rc = config.get("radiation_config.json")
        self.levels = rc.get("levels", {})
        self.protection = rc.get("protection_factor", 1.0)
        self.proximity_speedup = rc.get("proximity_tick_speedup", 0.55)
        # 辐射区数据：运行时由区域加载注入（tilemap["radiation_zones"]）。
        # 兼容旧字段名 radiation_zones / sources。
        sc = config.get("scene.json")
        self.sources = rc.get("sources") or sc.get("radiation_zones", [])
        self.max_radius = rc.get("falloff", {}).get("max_radius", 0)
        self.curve = rc.get("falloff", {}).get("curve", "smoothstep")
        amb = rc.get("ambient", {})
        self.ambient_enabled = amb.get("enabled", True)
        self.ambient_min = amb.get("min_per_second", 0.1)
        self.ambient_max = amb.get("max_per_second", 2.0)
        # 生成每源的环境辐射随机基线：低频起伏，避免每帧抖动
        self._ambient_phase = random.random() * 100.0
        self._ambient_target = random.uniform(self.ambient_min, self.ambient_max)
        self._cur_ambient = self._ambient_target
        self._ambient_timer = 0.0

        # 辐射动态波动（噪声）配置
        noise = config.get("balance.json").get("radiation_noise", {})
        self.noise_enabled = noise.get("enabled", True)
        self.noise_min = noise.get("min", 0.1)
        self.noise_max = noise.get("max", 4.0)
        self.noise_smoothing = noise.get("smoothing", 0.12)
        self._noise_target = 0.0
        self._noise_timer = 0.0

    # ------------------------------------------------------ 衰减曲线
    def _falloff(self, t):
        """t ∈ [0,1]，0=源中心，1=影响边缘。返回权重 ∈ [0,1]。"""
        t = max(0.0, min(1.0, t))
        if self.curve == "linear":
            return 1.0 - t
        # smoothstep：中心平缓、边缘快速归零，形成自然缓冲区
        return 1.0 - (t * t * (3.0 - 2.0 * t))

    def _source_contribution(self, x, y, src):
        """单个辐射区的贡献。支持不规则多边形（polys）与旧圆形源（x/y/radius）。"""
        polys = src.get("polys")
        if polys:
            strength = src.get("strength", 0.0)
            falloff = float(src.get("falloff", 120.0)) or 1.0
            best = 0.0
            for poly in polys:
                if point_in_poly(x, y, poly):
                    return strength
                d = dist_to_poly_edge(x, y, poly)
                if d < falloff:
                    best = max(best, strength * self._falloff(d / falloff))
            return best
        # 兼容旧圆形源
        d = math.hypot(x - src["x"], y - src["y"])
        r = _effective_radius(src, self.max_radius)
        if d >= r:
            return 0.0
        return src.get("strength", 0.0) * self._falloff(d / r)

    def _nearest_source_dist(self, x, y):
        """到最近辐射区边界的距离（在区内为 0）。用于 HUD 提示。"""
        best = None
        for src in self.sources:
            polys = src.get("polys")
            if polys:
                d = float("inf")
                for poly in polys:
                    if point_in_poly(x, y, poly):
                        d = 0.0
                        break
                    de = dist_to_poly_edge(x, y, poly)
                    if de < d:
                        d = de
            else:
                d = math.hypot(x - src["x"], y - src["y"])
            if best is None or d < best:
                best = d
        return best

    # ------------------------------------------------------ 环境辐射
    def update_ambient(self, dt, in_purifier=False):
        """环境辐射基线：低频随机起伏，形成 0.1~1.5 点/秒 的持续微量增长。"""
        if not self.ambient_enabled or in_purifier:
            self._cur_ambient = 0.0
            return
        self._ambient_timer -= dt
        if self._ambient_timer <= 0:
            self._ambient_target = random.uniform(self.ambient_min, self.ambient_max)
            self._ambient_timer = random.uniform(1.5, 4.0)
        self._cur_ambient = self._ambient_target

    # ------------------------------------------------------ 动态波动（噪声）
    def update_noise(self, dt, active=True):
        """辐射读数随机波动：周期性换目标值并平滑逼近，形成持续'跳动'的读数。"""
        if not self.noise_enabled or not active:
            self.noise = 0.0
            return
        self._noise_timer -= dt
        if self._noise_timer <= 0:
            self._noise_target = random.uniform(self.noise_min, self.noise_max)
            self._noise_timer = random.uniform(0.05, 0.25)
        f = min(1.0, self.noise_smoothing * dt * 60.0)
        self.noise += (self._noise_target - self.noise) * f

    # ------------------------------------------------------ 主查询
    def get_exposure(self, x, y):
        """返回当前辐射暴露信息：
        rate       — 每秒污染值增量（含环境辐射 + 所有源的距离衰减贡献）
        dose       — 等效剂量率（μSv/h 风格，用于 HUD 显示）
        level      — 由 rate 反推的等级，用于颜色/标签
        """
        source_rate = 0.0
        for src in self.sources:
            source_rate += self._source_contribution(x, y, src)

        ambient_rate = self._cur_ambient if self.ambient_enabled else 0.0
        # 动态噪声：无论身处何区域都叠加，让读数持续跳动
        noise = self.noise if self.noise_enabled else 0.0
        rate = (source_rate * self.protection) + ambient_rate + noise

        # 由源强度反推等级（用于标签与颜色），阈值与 levels 的 dose_rate 对应
        dose = source_rate
        if source_rate <= 0.0:
            level = "safe"
        elif source_rate < self.levels.get("medium", {}).get("dose_rate", 15.0):
            level = "low"
        elif source_rate < self.levels.get("high", {}).get("dose_rate", 40.0):
            level = "medium"
        elif source_rate < self.levels.get("extreme", {}).get("dose_rate", 100.0):
            level = "high"
        else:
            level = "extreme"

        lv = self.levels.get(level, {})
        return {
            "rate": rate,
            "source_rate": source_rate,
            "ambient_rate": ambient_rate,
            "noise": noise,
            "dose": dose,
            "display_dose": dose + ambient_rate + noise,
            "level": level,
            "label": lv.get("label", "安全区"),
            "color": lv.get("color", [90, 180, 110]),
            # 供旧接口兼容
            "contamination_per_second": rate,
        }

    def tick_interval(self, x, y):
        """盖格计数器滴答间隔（秒）：随辐射强度**连续**变化，越强越密集。"""
        exposure = self.get_exposure(x, y)
        rate = exposure["rate"]
        ambient = self.ambient_max if self.ambient_max > 0 else 1.0
        if rate <= 0:
            return 0.0
        # 以极高辐射 100/s ≈ 0.07s 为最密，环境辐射≈0.9s 为最疏
        ref_extreme = max(1.0, self.levels.get("extreme", {}).get("dose_rate", 100.0))
        densest = 0.07
        sparsest = self.levels.get("low", {}).get("tick_interval", 0.9)
        t = min(1.0, rate / ref_extreme)
        return sparsest - (sparsest - densest) * t
