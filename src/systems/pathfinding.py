"""A* 网格寻路。

在 Tilemap 的碰撞层上搜索路径。若当前区域无 Tilemap（早期测试场景），
则退化为"直线趋向"，保证敌人始终有可用的移动决策。
"""

import heapq


def _heuristic(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


NEIGHBORS = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]


def astar(collision, cols, rows, start, goal, max_nodes=2000):
    """在碰撞网格上求最短路径。

    collision: 二维布尔/整数网格，真值表示不可通行。
    start/goal: (col, row)。返回 [(col,row), ...] 路径（含 goal），失败返回 None。
    """
    if start == goal:
        return [goal]
    if not (0 <= goal[0] < cols and 0 <= goal[1] < rows):
        return None
    if collision[goal[1]][goal[0]]:
        return None

    open_heap = [(0, start)]
    came = {}
    cost = {start: 0}
    visited = 0
    while open_heap:
        _, cur = heapq.heappop(open_heap)
        if cur == goal:
            path = [cur]
            while cur in came:
                cur = came[cur]
                path.append(cur)
            path.reverse()
            return path
        visited += 1
        if visited > max_nodes:
            break
        for dx, dy in NEIGHBORS:
            nx, ny = cur[0] + dx, cur[1] + dy
            if not (0 <= nx < cols and 0 <= ny < rows):
                continue
            if collision[ny][nx]:
                continue
            step = 1.4142 if dx and dy else 1.0
            new_cost = cost[cur] + step
            nxt = (nx, ny)
            if nxt not in cost or new_cost < cost[nxt]:
                cost[nxt] = new_cost
                came[nxt] = cur
                heapq.heappush(open_heap, (new_cost + _heuristic(nxt, goal), nxt))
    return None
