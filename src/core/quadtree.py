"""四叉树空间分区（M14）。

用于把「子弹 × 敌人」「拾取物 × 玩家」这类邻近查询从 O(n) 降到接近 O(log n)。
实体只需暴露 `.x` / `.y` 属性（点插入）。每帧按世界边界重建一次即可。
"""


class QuadTree:
    MAX_ITEMS = 8

    def __init__(self, x, y, w, h, capacity=None, depth=0, max_depth=6):
        self.x = x
        self.y = y
        self.w = w
        self.h = h
        self.capacity = capacity or self.MAX_ITEMS
        self.depth = depth
        self.max_depth = max_depth
        self.items = []
        self.children = None

    # -------------------------------------------------- 插入
    def insert(self, item):
        if self.children is not None:
            self._insert_into_child(item)
            return
        self.items.append(item)
        if len(self.items) > self.capacity and self.depth < self.max_depth:
            self._subdivide()

    def _subdivide(self):
        hw, hh = self.w / 2, self.h / 2
        d = self.depth + 1
        self.children = [
            QuadTree(self.x, self.y, hw, hh, self.capacity, d, self.max_depth),
            QuadTree(self.x + hw, self.y, hw, hh, self.capacity, d, self.max_depth),
            QuadTree(self.x, self.y + hh, hw, hh, self.capacity, d, self.max_depth),
            QuadTree(self.x + hw, self.y + hh, hw, hh, self.capacity, d, self.max_depth),
        ]
        old, self.items = self.items, []
        for it in old:
            self._insert_into_child(it)

    def _child_index(self, item):
        mid_x = self.x + self.w / 2
        mid_y = self.y + self.h / 2
        right = item.x >= mid_x
        bottom = item.y >= mid_y
        return (1 if right else 0) + (2 if bottom else 0)

    def _insert_into_child(self, item):
        self.children[self._child_index(item)].insert(item)

    # -------------------------------------------------- 查询
    def query_circle(self, cx, cy, r, out=None):
        """返回圆心 (cx,cy)、半径 r 内（按实体中心点判定）的所有实体。"""
        if out is None:
            out = []
        if not self._circle_intersects(cx, cy, r):
            return out
        if self.children is not None:
            for c in self.children:
                c.query_circle(cx, cy, r, out)
            return out
        r2 = r * r
        for it in self.items:
            dx = it.x - cx
            dy = it.y - cy
            if dx * dx + dy * dy <= r2:
                out.append(it)
        return out

    def query_rect(self, rx, ry, rw, rh, out=None):
        if out is None:
            out = []
        if not self._rect_intersects(rx, ry, rw, rh):
            return out
        if self.children is not None:
            for c in self.children:
                c.query_rect(rx, ry, rw, rh, out)
            return out
        for it in self.items:
            if rx <= it.x <= rx + rw and ry <= it.y <= ry + rh:
                out.append(it)
        return out

    # -------------------------------------------------- 几何
    def _circle_intersects(self, cx, cy, r):
        nearest_x = max(self.x, min(cx, self.x + self.w))
        nearest_y = max(self.y, min(cy, self.y + self.h))
        dx = cx - nearest_x
        dy = cy - nearest_y
        return dx * dx + dy * dy <= r * r

    def _rect_intersects(self, rx, ry, rw, rh):
        return not (rx > self.x + self.w or rx + rw < self.x
                    or ry > self.y + self.h or ry + rh < self.y)


def build_quadtree(items, world_w, world_h, capacity=8, max_depth=6):
    """便捷构建：按世界边界生成四叉树并插入实体列表。"""
    qt = QuadTree(0, 0, max(1.0, world_w), max(1.0, world_h),
                  capacity=capacity, max_depth=max_depth)
    for it in items:
        qt.insert(it)
    return qt
