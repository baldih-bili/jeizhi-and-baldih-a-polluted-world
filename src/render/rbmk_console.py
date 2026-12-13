"""RBMK 控制台渲染：HBM NTM 真实 GUI 贴图 + 实时堆芯模拟（LGPL-3.0）。

来源：HBM's Nuclear Tech Mod (HbmMods/Hbm-s-Nuclear-Tech-GIT)
  - 贴图 gui_rbmk_console.png：assets/hbm/textures/gui/reactors/
  - 布局 GUIRBMKConsole.java / TileEntityRBMKConsole.java（15x15, ColumnType.offset）
  - 物理见 src/game/rbmk_core.py（移植 HBM 中子/热工方程）

用正确的通道图标（贴图 y=172 行按 ColumnType.offset 切），显示 RBMKCore 实时状态。
许可见 assets/hbm_rbmk/LICENSE.HBM.txt。
"""
from __future__ import annotations
import os
import pygame

_ASSET_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), "assets", "hbm_rbmk")

_TEX = None
_ICON_CACHE = {}


def _load_texture():
    global _TEX
    if _TEX is None:
        try:
            from src.render.png_read import load_png
        except ImportError:
            from render.png_read import load_png
        _TEX = load_png(os.path.join(_ASSET_DIR, "gui_rbmk_console.png"))
    return _TEX


def _scaled(img, sc):
    return pygame.transform.scale(img, (img.get_width() * sc, img.get_height() * sc)) if sc != 1 else img


def _icon(offset, scale):
    key = (offset, scale)
    if key not in _ICON_CACHE:
        tex = _load_texture()
        _ICON_CACHE[key] = _scaled(tex.subsurface(pygame.Rect(offset, 172, 10, 10)).copy(), scale)
    return _ICON_CACHE[key]


class RBMKConsole:
    """HBM 真实贴图的 15x15 RBMK 控制台 + 实时堆芯。"""

    def __init__(self, scale=2):
        self.scale = scale
        self.tex = _load_texture()

    def size(self):
        return 244 * self.scale, 172 * self.scale

    def draw(self, surface, x, y, core=None, az5_open=False):
        """绘制控制台；core=RBMKCore 实时堆芯。返回 AZ-5 按钮 Rect。"""
        sc = self.scale
        tex = self.tex
        surface.blit(_scaled(tex.subsurface(pygame.Rect(0, 0, 244, 172)), sc), (x, y))
        if core is not None:
            self._draw_grid(surface, x, y, core)
        az = pygame.Rect(x + 30 * sc, y + 138 * sc, 28 * sc, 28 * sc)
        if not az5_open:
            surface.blit(_scaled(tex.subsurface(pygame.Rect(228, 172, 28, 28)), sc), az)
        else:
            surface.blit(_scaled(tex.subsurface(pygame.Rect(232, 232, 18, 18)), sc),
                         (az.x + 5 * sc, az.y + 5 * sc))
        return az

    def _draw_grid(self, surface, x, y, core):
        """按实时堆芯状态画通道图（HBM 正确 offset）。"""
        try:
            from src.game.rbmk_core import TYPE_OFFSET, CONTROL, CONTROL_AUTO, MELT_HULL
        except ImportError:
            from game.rbmk_core import TYPE_OFFSET, CONTROL, CONTROL_AUTO, MELT_HULL
        sc = self.scale
        bX, bY, size = 86, 11, 10
        for i in range(core.GRID):
            for j in range(core.GRID):
                col = core.grid[i][j]
                if col is None:
                    continue
                off = TYPE_OFFSET.get(col.ctype, 0)
                ic = _icon(off, sc)
                px = x + (bX + size * i) * sc
                py = y + (bY + size * j) * sc
                surface.blit(ic, (px, py))

                # 控制棒抽出度（HBM y=202 颜色条）：level=1全抽出时显示满条
                if col.ctype in (CONTROL, CONTROL_AUTO) and col.level > 0.01:
                    h = max(1, int(col.level * 10))
                    surface.blit(_scaled(self.tex.subsurface(pygame.Rect(0, 202, 10, h)), sc),
                                 (px, py + (10 - h) * sc))

                # 燃料芯温热条（HBM y=192-h 红条）
                if col.rod is not None:
                    heat = col.rod.core_heat
                    h = max(0, min(10, int((heat - 20) / (MELT_HULL - 20) * 10)))
                    if h > 0:
                        surface.blit(_scaled(self.tex.subsurface(pygame.Rect(10, 192 - h, 2, h)), sc),
                                     (px + 3 * sc, py + (10 - h) * sc))


def draw_rbmk_console(surface, x, y, core, scale=2, az5_open=False):
    return RBMKConsole(scale).draw(surface, x, y, core=core, az5_open=az5_open)
