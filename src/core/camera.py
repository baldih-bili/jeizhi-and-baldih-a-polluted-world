"""跟随本地玩家的摄像机（含视口缩放）。

## 两套坐标，先说清楚

- **世界坐标 (World Pos)**：实体在关卡里的真实位置，与窗口无关。敌人、子弹、
  机关、掉落物全部存这一套。
- **屏幕坐标 (Screen Pos)**：`world - (camera - viewport/2)`。所有 `draw()`
  都只认这一套（`draw_world` 里的 `ox / oy` 就是这个偏移量的反数）。

摄像机本身只做三件事：跟人、夹边界、给视口尺寸。

## 视口（缩放）

不再直接往窗口上画世界，而是先画到一张 `viewport = (sw/zoom, sh/zoom)` 的离屏
表面上，再整体放大到窗口。这样：

- 放大 1.6 倍 = 视野只有原来的 62%，压迫感立刻上来；
- 精灵按原尺寸绘制后再整体放大，是**整齐的像素放大**，不会糊；
- 实体绘制代码一行都不用改。

`zoom` 来自设置界面的 `camera_zoom`（data/options.json → player_config.json），
F5 热重载实时生效。

## 边界

默认把摄像机夹在地图里（不露黑边）：靠近地图边缘时人不再居中 —— 这是所有
2D 俯视游戏的通行做法。想要「永远绝对居中」，把 `camera.clamp_to_bounds`
设成 false 即可（代价是地图小于视口时四周会露出背景色）。
"""


class Camera:
    def __init__(self, config, screen_size):
        self.config = config
        self.sw, self.sh = screen_size
        self.x = 0.0
        self.y = 0.0
        self.bounds = None      # (world_w, world_h)，None 表示不限制

        self.zoom = 1.0
        self.vw, self.vh = int(self.sw), int(self.sh)
        self.sx_scale = 1.0     # 视口 → 窗口的放大系数
        self.sy_scale = 1.0
        self.smoothing = self._read_smoothing()
        cam = self._cfg().get("camera") or {}
        self.clamp_to_bounds = bool(cam.get("clamp_to_bounds", True))
        try:
            self.free_ratio = max(1.0, float(cam.get("free_ratio", 3.0)))
        except (TypeError, ValueError):
            self.free_ratio = 3.0
        self.set_zoom(self._read_zoom())

    # ---------------------------------------------------------- 配置
    def _cfg(self):
        return self.config.get("player_config.json") or {}

    def _read_smoothing(self):
        return self._cfg().get("camera", {}).get("follow_smoothing", 0.12)

    def _read_zoom(self):
        pc = self._cfg()
        z = (pc.get("options") or {}).get("camera_zoom")
        if z is None:
            z = (pc.get("camera") or {}).get("zoom", 1.6)
        return z

    def reload_config(self, config):
        self.config = config
        self.smoothing = self._read_smoothing()
        cam = self._cfg().get("camera") or {}
        self.clamp_to_bounds = bool(cam.get("clamp_to_bounds", True))
        try:
            self.free_ratio = max(1.0, float(cam.get("free_ratio", 3.0)))
        except (TypeError, ValueError):
            self.free_ratio = 3.0
        self.set_zoom(self._read_zoom())

    # ---------------------------------------------------------- 缩放 / 视口
    def set_zoom(self, zoom):
        """zoom 越大看得越近。同时重算视口尺寸与放大系数。"""
        try:
            z = float(zoom)
        except (TypeError, ValueError):
            z = 1.0
        self.zoom = max(1.0, min(3.0, z))
        self.vw = max(320, int(round(self.sw / self.zoom)))
        self.vh = max(180, int(round(self.sh / self.zoom)))
        self.sx_scale = self.sw / float(self.vw)
        self.sy_scale = self.sh / float(self.vh)
        self._clamp()

    def view_size(self):
        return self.vw, self.vh

    # ---------------------------------------------------------- 坐标换算
    def offset(self):
        """世界坐标 → 视口坐标要减掉的量（左上角对应的世界坐标）。"""
        return (self.x - self.vw / 2.0, self.y - self.vh / 2.0)

    def world_to_screen(self, wx, wy):
        """世界坐标 → **窗口**像素坐标（HUD 标点、边缘箭头用得到）。"""
        ox, oy = self.offset()
        return ((wx - ox) * self.sx_scale, (wy - oy) * self.sy_scale)

    def screen_to_world(self, sx, sy):
        """窗口像素坐标 → 世界坐标（鼠标瞄准必须走这里）。"""
        ox, oy = self.offset()
        return (ox + sx / self.sx_scale, oy + sy / self.sy_scale)

    # ---------------------------------------------------------- 边界
    def set_bounds(self, world_w, world_h):
        """地图尺寸变化时调用（切区域 / 开新局）。"""
        self.bounds = (float(world_w), float(world_h))
        self._clamp()

    def _limit(self, length, view):
        """越界余量：小地图放宽，大地图维持硬夹。

        起因是一个真实的 bug：1856×640 的「冷却水渠」在视口 800×450 下，
        纵向只留 640-450=190px 的移动余量；玩家在同一张图里能上下走 640px，
        于是**走进走廊深处后摄像机就再也不动了**，看起来像「相机只在特定
        区域生效」。场地越小这个比例越离谱（1088×704 的管道入口只有
        288×254 的可动范围）。

        现在按「地图边长不足 `free_ratio` 倍视口」判小图，越界余量取
        `(ratio*view - length) * 0.55`，上限为半个视口 —— 上限的物理含义
        就是「玩家永远在正中央」，即彻底不夹。超出 `free_ratio` 倍的大图
        仍然硬夹，玩家走完全图也不会看到地图外。
        """
        if not self.clamp_to_bounds:
            return float(view) * 0.5        # 关掉夹取 = 完全居中
        slack = (float(view) * self.free_ratio - float(length)) * 0.55
        return max(0.0, min(float(view) * 0.5, slack))

    def clamp_range(self):
        """返回 ((xmin, xmax), (ymin, ymax))：给日志和测试用。"""
        if not self.bounds:
            return (None, None), (None, None)
        w, h = self.bounds
        ox = self._limit(w, self.vw)
        oy = self._limit(h, self.vh)
        return ((self.vw / 2.0 - ox, w - self.vw / 2.0 + ox),
                (self.vh / 2.0 - oy, h - self.vh / 2.0 + oy))

    def clamp_point(self, x, y):
        """把摄像机中心夹到合法范围（用**视口**尺寸算，不是窗口）。"""
        if not self.bounds:
            return x, y
        w, h = self.bounds
        (lx, hx), (ly, hy) = self.clamp_range()
        x = w / 2.0 if lx > hx else min(max(x, lx), hx)
        y = h / 2.0 if ly > hy else min(max(y, ly), hy)
        return x, y

    def clamped_axes(self, x, y):
        """(x 是否被夹, y 是否被夹)。日志里用来判断「相机卡住」的真凶。"""
        cx, cy = self.clamp_point(x, y)
        return (abs(cx - x) > 0.5, abs(cy - y) > 0.5)

    def _clamp(self):
        self.x, self.y = self.clamp_point(self.x, self.y)

    # ---------------------------------------------------------- 跟随
    def snap(self, x, y):
        self.x, self.y = self.clamp_point(x, y)

    def update(self, tx, ty, dt):
        # 帧率无关的平滑插值
        tx, ty = self.clamp_point(tx, ty)
        f = 1.0 - (1.0 - self.smoothing) ** (dt * 60.0)
        self.x += (tx - self.x) * f
        self.y += (ty - self.y) * f
        self._clamp()
