"""角色动画播放器：按实体状态切换动画、按时间取帧、按朝向旋转取图。

实体拿到 None（贴图缺失）时应回退到原有的色块绘制，保证永不崩。
"""

import math


class SpriteAnimator:
    """一个角色的动画状态机（轻量、每实体一个实例）。"""

    def __init__(self, assets, key, default_anim="idle"):
        self.assets = assets
        self.key = key
        self.anim = default_anim
        self.t = 0.0
        self.idx = 0
        self._missing = not (assets and assets.has_sprite(key))

    # -------------------------------------------------- 状态
    def set_key(self, key):
        if key != self.key:
            self.key = key
            self.t = 0.0
            self._missing = not (self.assets and self.assets.has_sprite(key))

    def play(self, anim):
        if anim != self.anim:
            self.anim = anim
            self.t = 0.0

    def update(self, dt):
        self.t += dt
        if self._missing:
            return
        fps = self.assets.sprite_fps(self.key, self.anim)
        n = self.assets.sprite_count(self.key, self.anim)
        if n > 0:
            self.idx = int(self.t * max(1.0, fps)) % n

    # -------------------------------------------------- 取图
    def surface(self, angle_rad=None, scale=1.0, tint=None):
        """返回当前帧 Surface；贴图缺失返回 None。

        angle_rad 为 None 或该角色不旋转时，返回未旋转帧。
        """
        if self._missing or self.assets is None:
            return None
        rotate = self.assets.sprite_rotate(self.key)
        if angle_rad is not None and rotate:
            return self.assets.sprite_rotated(self.key, self.anim, self.idx, angle_rad,
                                              scale=scale, tint=tint)
        return self.assets.sprite_raw_tint(self.key, self.anim, self.idx, scale=scale, tint=tint)
