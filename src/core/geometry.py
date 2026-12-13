"""几何工具：多边形点内判定 / 点到边距离 / 质心 / 包围盒。

辐射区（不规则多边形）与子弹扫掠碰撞共用。
纯函数，无副作用，方便单测。
"""

import math


def point_in_poly(x, y, pts):
    """射线法：点 (x,y) 是否在多边形 pts 内。pts = [(x,y), ...]"""
    n = len(pts)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if (yi > y) != (yj > y):
            x_cross = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def _dist_point_seg(px, py, ax, ay, bx, by):
    dx = bx - ax
    dy = by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    cx = ax + t * dx
    cy = ay + t * dy
    return math.hypot(px - cx, py - cy)


def dist_to_poly_edge(x, y, pts):
    """点到多边形边界的最短距离（不限内外）。"""
    n = len(pts)
    if n == 0:
        return float("inf")
    if n == 1:
        return math.hypot(x - pts[0][0], y - pts[0][1])
    best = float("inf")
    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % n]
        d = _dist_point_seg(x, y, ax, ay, bx, by)
        if d < best:
            best = d
    return best


def poly_centroid(pts):
    """多边形顶点平均（够用于标记/光晕中心）。"""
    n = len(pts)
    if n == 0:
        return 0.0, 0.0
    sx = sum(p[0] for p in pts) / n
    sy = sum(p[1] for p in pts) / n
    return sx, sy


def poly_bbox(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)
