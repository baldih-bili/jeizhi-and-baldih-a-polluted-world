"""道具 / 机关 / NPC 贴图加载与缓存（assets/sprites/props/*.png）。

贴图由 tools/generate_props.py 程序化生成；缺失时回退 None，调用方自行退回色块绘制。
"""

import os

import pygame

from src.core.paths import assets_dir

_DIR = os.path.join(assets_dir(), "sprites", "props")
_cache = {}


def get(name):
    """按名字取贴图（带缓存）。不存在的返回 None。"""
    if not name:
        return None
    if name in _cache:
        return _cache[name]
    surf = None
    path = os.path.join(_DIR, name + ".png")
    if os.path.exists(path):
        try:
            surf = pygame.image.load(path).convert_alpha()
        except pygame.error:
            surf = None
    _cache[name] = surf
    return surf


def scaled(name, size):
    """取贴图并缩放到指定尺寸（整数最近邻，保持像素锐利）。带缓存。"""
    key = f"{name}@{size[0]}x{size[1]}"
    if key in _cache:
        return _cache[key]
    base = get(name)
    surf = None
    if base is not None:
        surf = pygame.transform.scale(base, size)
    _cache[key] = surf
    return surf


def item_sprite(item_id, category="material"):
    """物品贴图：优先专用图，其次按类别回退图。"""
    return get(item_id) or get("cat_" + (category or "material"))


def npc_sprite(npc_id):
    return get("npc_" + npc_id)


def puzzle_sprite(ptype):
    return get("puzzle_" + (ptype or "valve"))
