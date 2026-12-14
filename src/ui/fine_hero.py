# SPDX-License-Identifier: MIT
# 本文件为原创新增代码，许可见 LICENSE.MIT.txt；项目其余部分见 LICENSE / HBM_LICENSE.txt。
"""程序化建模的精细主角 —— RBMK-4 首席工程师「渡鸦」。

纯代码绘制（无任何贴图/外部素材），2x 超采样抗锯齿，分层立体感：
  阴影 → 靴子/腿 → 躯干装甲 → 手臂 → 头部 → 面罩目镜(发光) → 高光 → 轮廓
三视图 front / back / side（side 由 flip 镜像），三动画 idle / walk / hurt。
帧缓存在 _FRAME_CACHE，运行时只 blit，不影响性能。

保留原 Player 的移动/朝向(_view/_flip)/武器挂点(grip)/碰撞(radius)不变，
仅替换身体渲染：Player._body_surface() 优先取本模块。
"""
from __future__ import annotations
import math
import pygame

# 逻辑尺寸（比原 32 略大，更有细节空间）；用 2x 超采样绘制后缩回
LOGICAL_W = 34
LOGICAL_H = 44
# 游戏内渲染放大系数（视觉比碰撞半径略大，让精细细节可辨识）
RENDER_SCALE = 1.35
SS = 3
W, H = LOGICAL_W * SS, LOGICAL_H * SS

_FRAME_CACHE = {}

# 配色（工程师防护服：深蓝灰 + 橙色高亮 + 青色面罩）
C_OUTLINE = (18, 24, 32)
C_SUIT_DARK = (46, 62, 82)
C_SUIT = (74, 96, 122)
C_SUIT_LIGHT = (108, 136, 166)
C_ARMOR = (88, 104, 120)
C_ARMOR_LIGHT = (138, 158, 180)
C_ORANGE = (236, 142, 54)
C_ORANGE_LIGHT = (255, 186, 92)
C_VISOR = (86, 214, 210)
C_VISOR_GLOW = (150, 245, 240)
C_BOOT = (34, 42, 54)
C_SKIN = (196, 158, 130)
C_PACK = (58, 72, 88)


def _p(x, y):
    return (int(x * SS), int(y * SS))


def _rounded(surf, rect, color, radius, width=0):
    r = int(radius * SS)
    rr = (int(rect[0] * SS), int(rect[1] * SS), int(rect[2] * SS), int(rect[3] * SS))
    pygame.draw.rect(surf, color, rr, width * SS if width else 0, border_radius=r)


def _poly(surf, pts, color):
    pygame.draw.polygon(surf, color, [_p(x, y) for x, y in pts])


def _ellipse(surf, rect, color, width=0):
    rr = (int(rect[0] * SS), int(rect[1] * SS), int(rect[2] * SS), int(rect[3] * SS))
    pygame.draw.ellipse(surf, color, rr, width * SS if width else 0)


def _line(surf, pts, color, width=1):
    pygame.draw.lines(surf, color, False, [_p(x, y) for x, y in pts], max(1, int(width * SS)))


def _make_frame(view, anim, frame):
    s = pygame.Surface((W, H), pygame.SRCALPHA)
    cx = LOGICAL_W / 2.0
    t = frame / 4.0 * math.pi * 2.0

    # 动画位移
    if anim == "walk":
        bob = abs(math.sin(t)) * 1.2
        leg_swing = math.sin(t) * 3.0
    elif anim == "hurt":
        bob = -0.8
        leg_swing = 0.0
    else:  # idle 呼吸
        bob = math.sin(t * 0.5) * 0.6
        leg_swing = 0.0
    oy = bob

    side = (view == "side")
    back = (view == "back")

    # ---- 地面阴影 ----
    _ellipse(s, (cx - 11, LOGICAL_H - 4, 22, 4), (0, 0, 0, 90))

    # ---- 腿 / 靴子 ----
    for sgn in (-1, 1):
        lx = cx + sgn * 4.2
        swing = leg_swing * sgn
        # 裤腿（渐变色块）
        _rounded(s, (lx - 3.2 + swing * 0.3, 30 + oy, 6.4, 10), C_SUIT_DARK, 2)
        _rounded(s, (lx - 2.6 + swing * 0.3, 31 + oy, 3.4, 7), C_SUIT, 1.5)
        # 靴子
        _rounded(s, (lx - 3.6 + swing, 38 + oy - abs(bob) * 0.3, 7.2, 5), C_BOOT, 2)
        _rounded(s, (lx - 3.0 + swing, 38.5 + oy, 5.0, 1.6), (72, 84, 100), 0.8)

    # ---- 躯干装甲 ----
    torso_y = 16 + oy
    # 主体（前/后不同）
    _rounded(s, (cx - 9, torso_y, 18, 15), C_SUIT_DARK, 4)
    _rounded(s, (cx - 8, torso_y + 1, 16, 13), C_SUIT, 3.5)
    # 胸甲分块（正面）或 背包（背面）
    if back:
        _rounded(s, (cx - 6.5, torso_y + 2, 13, 10), C_PACK, 3)
        _rounded(s, (cx - 5.5, torso_y + 3, 11, 3), (78, 94, 112), 1.5)
        _rounded(s, (cx - 5.5, torso_y + 7.5, 11, 3), (78, 94, 112), 1.5)
        # 背包扣带
        _line(s, [(cx - 4, torso_y + 2.5), (cx - 4, torso_y + 12)], C_ORANGE, 1)
        _line(s, [(cx + 4, torso_y + 2.5), (cx + 4, torso_y + 12)], C_ORANGE, 1)
    else:
        # 胸甲：梯形立体
        _poly(s, [(cx - 7, torso_y + 2), (cx + 7, torso_y + 2),
                  (cx + 5.5, torso_y + 11), (cx - 5.5, torso_y + 11)], C_ARMOR)
        _poly(s, [(cx - 7, torso_y + 2), (cx, torso_y + 2),
                  (cx, torso_y + 11), (cx - 5.5, torso_y + 11)], C_ARMOR_LIGHT)
        # 中央橙色警示条
        _rounded(s, (cx - 1.3, torso_y + 3, 2.6, 7), C_ORANGE, 1)
        _rounded(s, (cx - 0.8, torso_y + 3.5, 1.0, 5), C_ORANGE_LIGHT, 0.5)
        # 肩部护甲
        for sgn in (-1, 1):
            _ellipse(s, (cx + sgn * 8 - 3.2, torso_y + 0.5, 6.4, 5.5), C_ARMOR_LIGHT)
            _ellipse(s, (cx + sgn * 8 - 2.2, torso_y + 1.2, 3.0, 2.4), C_ARMOR)

    # ---- 手臂 ----
    for sgn in (-1, 1):
        ax = cx + sgn * 9
        _rounded(s, (ax - 2.6, torso_y + 3, 5.2, 9), C_SUIT, 2.5)
        _rounded(s, (ax - 2.0, torso_y + 3.5, 2.2, 6), C_SUIT_LIGHT, 1.2)
        # 手套
        _ellipse(s, (ax - 2.4, torso_y + 10.5, 4.8, 4.2), C_ARMOR)

    # ---- 头部 ----
    head_y = 5 + oy
    if side:
        # 侧面：偏椭圆，面罩朝一侧
        _ellipse(s, (cx - 6.5, head_y, 13, 12), C_SUIT_DARK)
        _ellipse(s, (cx - 5.5, head_y + 1, 11, 10), C_SUIT)
        # 耳机/通讯器
        _rounded(s, (cx - 7, head_y + 3, 2.6, 5), C_ARMOR_LIGHT, 1)
    else:
        # 正面/背面：头盔圆润
        _ellipse(s, (cx - 7.5, head_y, 15, 13), C_SUIT_DARK)
        _ellipse(s, (cx - 6.5, head_y + 1, 13, 11), C_SUIT)

    if not back:
        # 面罩（正面/侧面可见）：深色底 + 青色发光目镜
        if side:
            fx = cx + 1.0
            _ellipse(s, (fx - 4.5, head_y + 3, 8.5, 6.5), (24, 38, 48))
            _ellipse(s, (fx - 3.5, head_y + 3.8, 6.5, 4.6), C_VISOR)
            _ellipse(s, (fx - 2.5, head_y + 4.3, 3.0, 2.2), C_VISOR_GLOW)
        else:
            _ellipse(s, (cx - 5.5, head_y + 3.0, 11, 7.5), (24, 38, 48))
            _ellipse(s, (cx - 4.5, head_y + 3.6, 9, 6.0), C_VISOR)
            _ellipse(s, (cx - 3.8, head_y + 4.0, 4.0, 2.8), C_VISOR_GLOW)
            _ellipse(s, (cx + 0.4, head_y + 4.0, 3.0, 2.0), (110, 230, 225))
            # 面罩高光斜线
            _line(s, [(cx - 3, head_y + 3), (cx - 1, head_y + 6)], (200, 255, 250), 1)
    else:
        # 背面：后脑 + 头盔接缝 + 通讯天线
        _ellipse(s, (cx - 5, head_y + 3, 10, 6), C_SUIT_LIGHT)
        _line(s, [(cx, head_y + 1), (cx, head_y + 11)], C_SUIT_DARK, 1)
        _line(s, [(cx + 4, head_y), (cx + 6, head_y - 3)], C_ARMOR_LIGHT, 1)
        _ellipse(s, (cx + 5.5, head_y - 3.5, 2.0, 2.0), C_ORANGE_LIGHT)

    # ---- 高光/轮廓 ----
    # 头盔顶高光
    _ellipse(s, (cx - 4, head_y + 1.2, 5.5, 2.2), (150, 180, 205))
    # 整体描边（用半透明深色勾边增强立体）
    if not side:
        _ellipse(s, (cx - 7.5, head_y, 15, 13), C_OUTLINE, 1)

    # 受伤：红色闪overlay
    if anim == "hurt":
        flash = pygame.Surface((W, H), pygame.SRCALPHA)
        flash.fill((255, 60, 60, 60))
        s.blit(flash, (0, 0))

    # 缩回逻辑尺寸（抗锯齿）
    return pygame.transform.smoothscale(s, (LOGICAL_W, LOGICAL_H))


def hero_surface(view, anim, frame=0, scale=1.0):
    """取角色帧 Surface。view: front/back/side；anim: idle/walk/hurt；frame: 0..3。"""
    key = (view, anim, frame % 4)
    if key not in _FRAME_CACHE:
        _FRAME_CACHE[key] = _make_frame(view, anim, frame % 4)
    surf = _FRAME_CACHE[key]
    if abs(scale - 1.0) > 1e-3:
        w = max(1, int(LOGICAL_W * scale))
        h = max(1, int(LOGICAL_H * scale))
        return pygame.transform.smoothscale(surf, (w, h))
    return surf


def hero_height():
    return LOGICAL_H


def hero_width():
    return LOGICAL_W
