"""枪械手感：参数解析 + 屏幕震动。

数值全部来自 `data/gunfeel.json`，三层覆盖：`defaults` ← `kinds[kind]` ← 武器的 `feel` 段。
这里只做「读配置 + 算抖动」，不碰渲染，方便单测。
"""

import copy
import math


def _strip(d):
    """递归剔除 `_comment` 这类说明键，只留纯参数。"""
    if not isinstance(d, dict):
        return d
    return {k: _strip(v) for k, v in d.items() if not k.startswith("_")}


def _merge(base, over):
    """深合并：字典递归，其余直接覆盖；`_comment` 一律跳过。"""
    if not isinstance(over, dict):
        return base
    for k, v in over.items():
        if k.startswith("_"):
            continue
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = copy.deepcopy(v)
    return base


class GunFeel:
    def __init__(self, config):
        self.defaults = {}
        self.kinds = {}
        self.limits = {}
        self.reload_config(config)

    def reload_config(self, config):
        d = config.get("gunfeel.json") or {}
        self.defaults = copy.deepcopy(d.get("defaults", {}))
        self.kinds = d.get("kinds", {})
        self.limits = d.get("limits", {})

    # ---------------------------------------------------------- 查询
    def for_weapon(self, weapon):
        """合成某把武器的手感参数（返回新字典，可安全修改）。"""
        out = copy.deepcopy(self.defaults)
        kind = getattr(weapon, "kind", "") or ""
        _merge(out, self.kinds.get(kind, {}))
        _merge(out, getattr(weapon, "feel", None) or {})
        # 注释键不往上传，避免被当成参数字段
        return _strip(out)

    def limit(self, name, value, fallback=0.0):
        cap = self.limits.get(name)
        if cap is None:
            return float(value)
        return min(float(value), float(cap)) if cap else float(value)


class Shaker:
    """屏幕震动。

    规则：**不叠加**，只保留更强的一次（连射时不会越震越狠），
    幅度受 `limits.max_shake_amp` 硬夹，衰减用 1.6 次幂让尾巴收得干脆。
    """

    def __init__(self, feel):
        self.feel = feel
        self.amp = 0.0
        self.dur = 0.0
        self.left = 0.0
        self.freq = 46.0
        self.t = 0.0
        self.max_amp = float(feel.limits.get("max_shake_amp", 4.0))

    def kick(self, amp, duration, freq=46.0):
        amp = min(float(amp), self.max_amp)
        if amp <= 0.0:
            return
        # 取较强的一次；同样强时只刷新时长，避免高频连射把尾巴拖长
        if amp >= self.amp - 1e-6:
            self.amp = amp
            self.dur = max(1e-4, float(duration))
            self.left = self.dur
            self.freq = float(freq)
            self.t = 0.0

    def update(self, dt):
        if self.left > 0.0:
            self.left = max(0.0, self.left - dt)
        if self.left <= 0.0:
            self.amp = 0.0

    def offset(self, dt=0.0):
        """返回本帧的 (dx, dy) 像素偏移。"""
        if self.left <= 0.0 or self.amp <= 0.0:
            return 0.0, 0.0
        self.t += dt
        k = (self.left / self.dur) ** 1.6          # 1 → 0 的衰减
        a = self.amp * k
        w = self.freq * math.tau
        # 两个不同频率的正弦叠加，避免看起来像整体平移
        dx = math.sin(self.t * w) * a
        dy = math.cos(self.t * w * 1.37) * a * 0.72
        return dx, dy
