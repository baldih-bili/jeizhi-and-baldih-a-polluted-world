"""程序化像素风角色贴图生成器（Pillow）。

主角：雷恩·维恩（Rayne Vane）—— 工程师，防护服 + 防辐射面罩，顶视角（朝上=北）。
怪物：变异犬 / 辐射鼠 / 变异藤蔓 / 孢子囊 / 变异体（人形）/ 巨变异体 / 孢子母体。

约定：
  - 所有帧以 **朝上（北）** 绘制，运行时由 pygame.transform.rotate 按朝向旋转。
  - 输出 32×32 与 64×64（64 = 32 的 2× 最近邻放大，像素锐利）。
  - 帧文件命名：assets/sprites/<size>/<key>_<anim>_<i>.png
  - 同时输出清单 data/sprites.json（动画名 / 帧数 / fps / 是否旋转）。
  - 每张图带**轮廓描边**与**明暗噪点**，增强像素质感。

用法：python tools/generate_sprites.py
"""

import json
import math
import os
import random
from collections import OrderedDict

from PIL import Image, ImageDraw

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(BASE, "assets", "sprites")
DATA_DIR = os.path.join(BASE, "data")


def stable_seed(text):
    """跨进程稳定的种子（内置 hash() 受 PYTHONHASHSEED 影响会变，导致每次生成的图不一致）。"""
    import zlib
    return zlib.crc32(str(text).encode("utf-8")) & 0x7FFFFFFF

SRC = 32            # 原生分辨率
SIZES = [32, 64]

# ------------------------------------------------------------------ 调色板
HAZMAT = (96, 116, 138)      # 防护服 冷灰蓝
HAZMAT_D = (58, 74, 92)
HAZMAT_L = (150, 172, 190)
VISOR = (22, 28, 36)         # 防辐射面罩
VISOR_G = (120, 226, 240)    # 面罩反光
WARN = (236, 192, 72)        # 黄色警示条
STRAP = (74, 62, 48)
GLOVE = (48, 54, 62)
GUN = (62, 66, 74)
GUN_L = (168, 176, 188)
GUN_D = (30, 34, 40)
CELL = (126, 232, 255)       # 能量核心 / 瞄具镜片（青）
CELL_D = (46, 104, 128)
BOOT = (54, 62, 72)
FLASH = (255, 236, 150)

# 真人肤色/头发/护目镜（主角是「真人」，不是机器人：必须能看见脸与头发）
SKIN = (226, 178, 138)       # 皮肤
SKIN_D = (176, 126, 94)      # 皮肤暗部 / 耳朵 / 鼻影
HAIR = (58, 47, 42)          # 深棕发
HAIR_HI = (90, 74, 64)       # 发顶高光
HAIR_GREY = (152, 150, 148)  # 灰白发梢（老兵感）
GOG_STRAP = (46, 44, 48)     # 护目镜带
GOG_RIM = (126, 134, 146)    # 镜框
GOG_LENS = (120, 224, 240)   # 镜片反光
MOUTH = (150, 96, 78)

ROT = (124, 142, 96)         # 溃烂皮肤
ROT_D = (78, 92, 62)
ROT_L = (150, 168, 118)
BLOOD = (150, 44, 50)
BONE = (206, 202, 180)
METAL = (108, 112, 118)
METAL_D = (66, 70, 76)
METAL_L = (152, 158, 166)

FUR = (118, 94, 66)          # 变异犬
FUR_D = (74, 58, 40)
FUR_L = (156, 128, 92)
RAT = (124, 124, 132)
RAT_D = (84, 84, 92)
RAT_PINK = (196, 148, 152)
FANG = (238, 238, 226)

EYE_RED = (255, 76, 62)
EYE_GREEN = (144, 255, 112)
OOZE_P = (168, 78, 196)      # 紫色毒液
OOZE_G = (128, 220, 96)

VINE = (86, 142, 74)
VINE_D = (50, 92, 46)
VINE_L = (156, 206, 116)
THORN = (206, 196, 150)
SPORE = (132, 174, 96)
SPORE_D = (86, 122, 62)
SPORE_L = (176, 214, 132)

OUTLINE = (12, 14, 18)

# ------------------------------------------------------------------ 基元
def new():
    return Image.new("RGBA", (SRC, SRC), (0, 0, 0, 0))


def add_outline(img, color=OUTLINE):
    """给所有不透明像素加 1px 轮廓（4 邻域）。"""
    px = img.load()
    w, h = img.size
    marks = []
    for y in range(h):
        for x in range(w):
            if px[x, y][3] == 0:
                continue
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < w and 0 <= ny < h and px[nx, ny][3] == 0:
                    marks.append((nx, ny))
    for (x, y) in marks:
        px[x, y] = (*color, 255)


def add_noise(img, rng, amount=13):
    """明暗噪点：轻微扰动不透明像素的亮度。"""
    px = img.load()
    w, h = img.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            d = rng.randint(-amount, amount)
            px[x, y] = (max(0, min(255, r + d)),
                        max(0, min(255, g + d)),
                        max(0, min(255, b + d)), a)


def shade(img, top_light=True):
    """顶亮底暗的厚度感：整体按 y 做微弱明暗。"""
    px = img.load()
    w, h = img.size
    for y in range(h):
        k = (y / h) * 0.22
        f = 1.0 + (0.10 - k) if top_light else 1.0
        if abs(f - 1.0) < 1e-3:
            continue
        for x in range(w):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            px[x, y] = (int(min(255, r * f)), int(min(255, g * f)),
                        int(min(255, b * f)), a)


def finish(img, rng, noise=13, outline=True):
    shade(img)
    add_noise(img, rng, noise)
    if outline:
        add_outline(img)
    return img


def R(d, box, c):
    d.rectangle([int(box[0]), int(box[1]), int(box[2]), int(box[3])], fill=c)


def E(d, box, c):
    d.ellipse([int(box[0]), int(box[1]), int(box[2]), int(box[3])], fill=c)


def P(d, x, y, c):
    d.point((int(x), int(y)), fill=c)


# ------------------------------------------------------------------ 主角
def tint_hurt(img, rng, amount=0.42):
    """受伤帧：向红色偏移 + 少量飞溅点。"""
    px = img.load()
    for y in range(SRC):
        for x in range(SRC):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            k = 1.0 - amount
            px[x, y] = (min(255, int(r + (235 - r) * amount)),
                        int(g * k), int(b * k), a)
    d = ImageDraw.Draw(img)
    for _ in range(rng.randint(3, 6)):
        sx, sy = rng.randrange(SRC), rng.randrange(SRC)
        d.point((sx, sy), fill=BLOOD)
    return img


def player_frame(rng, leg=0, shoot=False, breathe=0, hurt=False):
    """雷恩·维恩：顶视角工程师，防护服 + 防辐射护目镜 + 工程师背包。朝上（北）绘制。"""
    img = new()
    d = ImageDraw.Draw(img)
    b = breathe
    # 脚步（走路时左右交替前后）
    off = [(0, 0), (1, -1), (2, 0), (0, 0), (-1, 1), (-2, 0)][leg % 6]
    R(d, (12 + off[0], 24 + b, 14 + off[0], 28 + b), HAZMAT_D)
    R(d, (18 + off[1], 24 + b, 20 + off[1], 28 + b), HAZMAT_D)
    # 工程师背包（带侧挂工具包）
    R(d, (12, 21 + b, 20, 26 + b), HAZMAT_D)
    R(d, (11, 22 + b, 12, 25 + b), STRAP)
    R(d, (20, 22 + b, 21, 25 + b), STRAP)
    R(d, (13, 22 + b, 15, 24 + b), METAL_D)
    # 躯干（肩宽）
    R(d, (10, 14 + b, 22, 25 + b), HAZMAT)
    R(d, (9, 13 + b, 23, 16 + b), HAZMAT_L)
    # 警示条
    R(d, (10, 19 + b, 22, 20 + b), WARN)
    # 斜挎带
    d.line([(12, 16 + b), (20, 21 + b)], fill=STRAP)
    # 双臂前伸
    R(d, (8, 9 + b, 11, 17 + b), HAZMAT)
    R(d, (21, 9 + b, 24, 17 + b), HAZMAT)
    R(d, (8, 7 + b, 12, 10 + b), GLOVE)
    R(d, (20, 7 + b, 24, 10 + b), GLOVE)
    # 武器（长枪管朝上，先画，枪身被头盔遮住、枪管外露）
    R(d, (14, 1, 18, 13), GUN)
    R(d, (14, 1, 15, 13), GUN_L)
    R(d, (13, 9, 19, 11), GUN_L)
    R(d, (15, 0, 17, 2), METAL_D)
    if shoot:
        R(d, (13, 0, 19, 3), FLASH)
        P(d, 12, 1, FLASH); P(d, 20, 1, FLASH)
    # 真人头部（失控安保也是人）
    human_head_front(d, 5, b)
    return finish(img, rng, 11) if not hurt else tint_hurt(finish(img, rng, 11), rng)


def sprite_security(rng):
    """失控安保（Boss「rogue_security」使用）：旧版带枪的正面 hazmat 造型（朝上绘制，运行时旋转）。"""
    return OrderedDict([
        ("idle", [player_frame(rng, breathe=0),
                  player_frame(rng, breathe=1),
                  player_frame(rng, breathe=0),
                  player_frame(rng, breathe=-1)]),
        ("walk", [player_frame(rng, leg=i) for i in range(6)]),
        ("shoot", [player_frame(rng, leg=0, shoot=True),
                   player_frame(rng, leg=2, shoot=True),
                   player_frame(rng, leg=4, shoot=True),
                   player_frame(rng, leg=2, shoot=True)]),
        ("hurt", [player_frame(rng, leg=0, hurt=True),
                  player_frame(rng, leg=3, hurt=True)]),
    ])


# ------------------------------------------------------------------ 变异犬
def dog_frame(rng, leg=0, attack=False):
    img = new()
    d = ImageDraw.Draw(img)
    # 四肢
    for i, (lx, ly) in enumerate([(9, 20), (21, 20), (10, 26), (20, 26)]):
        k = 1 if (i % 2 == leg % 2) else -1
        R(d, (lx, ly - k, lx + 3, ly + 4 - k), FUR_D)
    # 躯干（细长）
    E(d, (10, 8, 22, 28), FUR)
    R(d, (11, 12, 21, 24), FUR)
    # 背脊鬃毛
    R(d, (15, 8, 17, 26), FUR_L)
    # 尾巴
    R(d, (15, 26, 17, 31), FUR_D)
    # 头
    E(d, (10, 3, 22, 14), FUR)
    # 耳朵
    d.polygon([(10, 5), (8, 0), (14, 4)], fill=FUR_D)
    d.polygon([(22, 5), (24, 0), (18, 4)], fill=FUR_D)
    # 吻部（朝上）
    E(d, (13, 1, 19, 7), FUR_L)
    # 发光眼（绿光）
    P(d, 13, 6, EYE_GREEN); P(d, 14, 6, EYE_GREEN)
    P(d, 18, 6, EYE_GREEN); P(d, 19, 6, EYE_GREEN)
    # 獠牙
    if attack:
        R(d, (14, 1, 15, 3), FANG); R(d, (17, 1, 18, 3), FANG)
        P(d, 13, 2, FANG); P(d, 19, 2, FANG)
    else:
        P(d, 15, 2, FANG); P(d, 17, 2, FANG)
    # 溃烂斑
    P(d, 12, 18, BLOOD); P(d, 19, 22, BLOOD); P(d, 13, 24, ROT_D)
    return finish(img, rng, 14)


def sprite_dog(rng):
    return OrderedDict([
        ("idle", [dog_frame(rng, leg=0), dog_frame(rng, leg=1)]),
        ("walk", [dog_frame(rng, leg=i) for i in range(4)]),
        ("attack", [dog_frame(rng, leg=0, attack=True),
                    dog_frame(rng, leg=2, attack=True)]),
    ])


# ------------------------------------------------------------------ 辐射鼠
def rat_frame(rng, leg=0, attack=False):
    img = new()
    d = ImageDraw.Draw(img)
    for i, (lx, ly) in enumerate([(10, 20), (20, 20), (11, 26), (19, 26)]):
        k = 1 if (i % 2 == leg % 2) else -1
        R(d, (lx, ly - k, lx + 2, ly + 3 - k), RAT_D)
    # 身体
    E(d, (11, 10, 21, 28), RAT)
    R(d, (12, 14, 20, 25), RAT)
    # 长尾
    d.line([(16, 26), (19, 30), (24, 31)], fill=RAT_PINK)
    # 头
    E(d, (11, 5, 21, 16), RAT)
    # 大耳朵
    E(d, (7, 3, 14, 11), RAT_PINK)
    E(d, (18, 3, 25, 11), RAT_PINK)
    # 吻部
    E(d, (14, 2, 18, 8), RAT)
    # 发光绿眼
    P(d, 13, 8, EYE_GREEN); P(d, 14, 7, EYE_GREEN)
    P(d, 18, 8, EYE_GREEN); P(d, 19, 7, EYE_GREEN)
    # 门牙
    if attack:
        R(d, (14, 1, 15, 3), FANG); R(d, (17, 1, 18, 3), FANG)
    else:
        P(d, 15, 2, FANG); P(d, 17, 2, FANG)
    # 溃烂
    P(d, 13, 20, ROT_D); P(d, 18, 17, BLOOD)
    return finish(img, rng, 14)


def sprite_rat(rng):
    return OrderedDict([
        ("idle", [rat_frame(rng, leg=0), rat_frame(rng, leg=1)]),
        ("walk", [rat_frame(rng, leg=i) for i in range(4)]),
        ("attack", [rat_frame(rng, leg=0, attack=True),
                    rat_frame(rng, leg=2, attack=True)]),
    ])


# ------------------------------------------------------------------ 变异藤蔓（静态）
def vine_frame(rng, sway=0, drift=0):
    """变异藤蔓：缠绕藤条 + 尖刺 + 紫绿色毒液泡 + 飘动孢子。"""
    img = new()
    d = ImageDraw.Draw(img)
    cx = 16 + sway
    # 主藤
    d.line([(cx, 30), (cx - 3, 22), (cx + 2, 15), (cx - 1, 8)], fill=VINE_D, width=3)
    d.line([(cx, 30), (cx - 3, 22), (cx + 2, 15), (cx - 1, 8)], fill=VINE, width=2)
    # 分叉藤
    d.line([(cx, 24), (cx + 7, 20), (cx + 9, 13)], fill=VINE_D, width=3)
    d.line([(cx, 24), (cx + 7, 20), (cx + 9, 13)], fill=VINE, width=2)
    d.line([(cx - 1, 18), (cx - 8, 15), (cx - 10, 9)], fill=VINE_D, width=3)
    d.line([(cx - 1, 18), (cx - 8, 15), (cx - 10, 9)], fill=VINE, width=2)
    # 叶片
    for (lx, ly) in [(cx - 6, 20), (cx + 6, 17), (cx - 8, 11), (cx + 9, 9), (cx, 12)]:
        E(d, (lx - 3, ly - 2, lx + 3, ly + 2), VINE_L)
    # 尖刺
    for (sx, sy) in [(cx + 4, 24), (cx - 4, 14), (cx + 7, 22)]:
        P(d, sx, sy - 1, THORN); P(d, sx, sy, THORN)
    # 紫绿色毒液泡（附着在藤上）
    for (bx, by) in [(cx - 3, 26), (cx + 6, 21), (cx - 7, 13)]:
        E(d, (bx - 2, by - 2, bx + 1, by + 1), OOZE_P)
        P(d, bx - 1, by - 1, OOZE_G)
    # 飘动孢子（随帧漂移，形成飘动动画）
    for k in range(5):
        a = k * 1.26 + drift * 0.55
        rr = 7 + ((drift + k * 2) % 7) * 1.5
        sx = int(16 + math.cos(a) * rr)
        sy = int(16 + math.sin(a) * rr)
        P(d, sx, sy, OOZE_G if k % 2 else OOZE_P)
    return finish(img, rng, 12)


def sprite_vine(rng):
    return OrderedDict([
        ("idle", [vine_frame(rng, 0, i) for i in range(6)]),
        ("attack", [vine_frame(rng, 2, i) for i in (0, 2, 4)]),
    ])


# ------------------------------------------------------------------ 孢子囊（静态）
def spore_frame(rng, open_amt=0, drift=0):
    """孢子囊：绿色囊体 + 紫绿色毒液 + 顶部张口 + 飘动孢子。"""
    img = new()
    d = ImageDraw.Draw(img)
    # 底座
    E(d, (8, 22, 24, 31), SPORE_D)
    # 主囊
    E(d, (7, 6, 25, 26), SPORE)
    E(d, (10, 9, 22, 22), SPORE_L)
    # 顶部裂口（喷孢子时张开）
    if open_amt:
        E(d, (12, 5 - open_amt, 20, 12), OOZE_P)
        R(d, (14, 2 - open_amt, 18, 6), OOZE_G)
    else:
        E(d, (13, 6, 19, 11), SPORE_D)
    # 紫绿色毒液滴
    P(d, 11, 24, OOZE_P); P(d, 12, 26, OOZE_G)
    P(d, 20, 25, OOZE_P); P(d, 19, 27, OOZE_G)
    # 纹路
    for x in (11, 16, 21):
        P(d, x, 14, SPORE_D); P(d, x, 18, SPORE_D)
    # 飘动孢子
    for k in range(6):
        a = k * 1.05 + drift * 0.6
        rr = 9 + ((drift * 2 + k * 3) % 8) * 1.6
        sx = int(16 + math.cos(a) * rr)
        sy = int(16 + math.sin(a) * rr)
        P(d, sx, sy, OOZE_G if k % 2 else OOZE_P)
    return finish(img, rng, 13)


def sprite_spore(rng):
    return OrderedDict([
        ("idle", [spore_frame(rng, 0, i) for i in range(6)]),
        ("attack", [spore_frame(rng, 3, i) for i in (0, 2, 4)]),
    ])


# ------------------------------------------------------------------ 变异体（人形）
def ghoul_frame(rng, leg=0, attack=False, big=False):
    """变异工程师（人形）：溃烂皮肤 + 手持工具 + 机械义肢（右臂）。"""
    img = new()
    d = ImageDraw.Draw(img)
    s = 1 if not big else 1
    off = [(0, 0), (1, -1), (0, 0), (-1, 1)][leg % 4]
    # 双腿（一条溃烂、一条外骨骼支架）
    R(d, (11 + off[0], 22, 14 + off[0], 30), ROT_D)
    R(d, (18 + off[1], 22, 21 + off[1], 30), METAL_D)
    P(d, 19, 26, METAL_L)
    # 躯干（溃烂）
    R(d, (10, 12, 22, 24), ROT)
    R(d, (10, 12, 22, 14), ROT_L)
    # 破布
    R(d, (10, 20, 22, 23), STRAP)
    # 左臂：溃烂肉体
    R(d, (7, 8, 11, 17), ROT)
    R(d, (7, 6, 12, 9), ROT_D)
    P(d, 8, 12, BLOOD); P(d, 10, 15, BONE)
    # 右臂：机械义肢（金属关节 + 液压杆 + 警示灯）
    R(d, (20, 8, 25, 17), METAL_D)
    R(d, (20, 8, 22, 17), METAL)
    R(d, (20, 12, 25, 13), METAL_L)
    R(d, (20, 6, 25, 9), METAL)
    R(d, (20, 6, 25, 7), METAL_L)
    P(d, 23, 10, WARN); P(d, 24, 15, METAL_L)
    # 手持工具（扳手/管道，朝上）
    R(d, (14, 2, 18, 11), METAL)
    R(d, (13, 2, 19, 4), METAL_D)
    if attack:
        R(d, (13, 0, 19, 5), METAL)
        P(d, 15, 0, BONE); P(d, 17, 0, BONE)
    # 头（溃烂）
    E(d, (11, 6, 21, 17), ROT)
    E(d, (12, 7, 20, 15), ROT_L)
    # 发光眼
    P(d, 13, 10, EYE_RED); P(d, 14, 10, EYE_RED)
    P(d, 18, 10, EYE_RED); P(d, 19, 10, EYE_RED)
    # 伤口 + 头部机械植入
    P(d, 12, 16, BLOOD); P(d, 19, 19, BLOOD); P(d, 15, 21, BLOOD)
    P(d, 11, 24, ROT_D); P(d, 21, 14, BONE)
    R(d, (16, 5, 20, 7), METAL_D); P(d, 19, 6, METAL_L)
    return finish(img, rng, 14)


def sprite_ghoul(rng):
    return OrderedDict([
        ("idle", [ghoul_frame(rng, leg=0), ghoul_frame(rng, leg=0)]),
        ("walk", [ghoul_frame(rng, leg=i) for i in range(4)]),
        ("attack", [ghoul_frame(rng, leg=0, attack=True),
                    ghoul_frame(rng, leg=2, attack=True)]),
    ])


def sprite_behemoth(rng):
    """巨变异体：体型更大、更臃肿，占满格子。"""
    def frame(leg=0, attack=False):
        img = new()
        d = ImageDraw.Draw(img)
        off = [(0, 0), (1, -1), (0, 0), (-1, 1)][leg % 4]
        R(d, (8 + off[0], 22, 14 + off[0], 31), ROT_D)
        R(d, (18 + off[1], 22, 24 + off[1], 31), ROT_D)
        E(d, (6, 8, 26, 27), ROT)               # 巨大躯干
        R(d, (8, 10, 24, 22), ROT)
        R(d, (8, 10, 24, 13), ROT_L)
        R(d, (5, 6, 11, 18), ROT)               # 粗臂
        R(d, (21, 6, 27, 18), ROT)
        R(d, (5, 4, 12, 8), ROT_D)
        R(d, (20, 4, 27, 8), ROT_D)
        E(d, (9, 3, 23, 15), ROT)               # 头
        E(d, (11, 5, 21, 13), ROT_L)
        P(d, 12, 8, EYE_RED); P(d, 13, 7, EYE_RED)
        P(d, 19, 8, EYE_RED); P(d, 20, 7, EYE_RED)
        R(d, (13, 11, 19, 13), BONE)            # 獠牙
        if attack:
            R(d, (12, 0, 20, 5), METAL)
            P(d, 11, 2, BONE); P(d, 21, 2, BONE)
        P(d, 9, 18, BONE); P(d, 23, 20, BLOOD); P(d, 15, 24, BLOOD)
        return finish(img, rng, 15)
    return OrderedDict([
        ("idle", [frame(0), frame(0)]),
        ("walk", [frame(i) for i in range(4)]),
        ("attack", [frame(0, True), frame(2, True)]),
    ])


def sprite_mother(rng):
    """孢子母体：巨型植物囊，多个子囊与毒液。"""
    def frame(open_amt=0, sway=0):
        img = new()
        d = ImageDraw.Draw(img)
        E(d, (4, 6, 28, 29), SPORE_D)
        E(d, (6, 8, 26, 27), SPORE)
        E(d, (9, 11, 23, 24), SPORE_L)
        # 子囊
        for (bx, by) in [(6, 22), (24, 20), (8, 10), (23, 11)]:
            E(d, (bx - 3, by - 3, bx + 3, by + 3), VINE_D)
            E(d, (bx - 2, by - 2, bx + 2, by + 2), SPORE_L)
        # 顶部张口
        if open_amt:
            E(d, (10, 3 - open_amt, 22, 12), OOZE_P)
            R(d, (12, 1 - open_amt, 20, 6), OOZE_P)
        else:
            E(d, (12, 7, 20, 13), SPORE_D)
        # 触须藤
        d.line([(4, 28 + sway), (1, 31)], fill=VINE, width=2)
        d.line([(28, 28 - sway), (31, 31)], fill=VINE, width=2)
        # 毒液
        P(d, 8, 26, OOZE_P); P(d, 24, 28, OOZE_P); P(d, 16, 30, OOZE_P)
        return finish(img, rng, 14)
    return OrderedDict([
        ("idle", [frame(0, 0), frame(0, 1)]),
        ("attack", [frame(3), frame(5)]),
    ])


# ================================================================== 主角身体（三视图，无武器）
# 关键设计：身体贴图【不含武器】，只按瞄准方向切换 front / back / side 视图（side 再左右翻转），
# 武器由独立的贴图绕手部（握把）旋转。这样才不是「炮台」，枪口方向也才准。
_WALK = [(1, -1), (0, 0), (-1, 1), (0, 0)]   # 4 帧走路相位：左/右腿前后交错
_WALK_BOB = [1, -1, 1, -1]                   # 腿分开时身子下沉、并拢时抬起（脚不动、身起伏）


def _hero_legs_front(d, leg):
    l0, l1 = _WALK[leg % 4] if leg is not None else (0, 0)
    # 双腿（正面/背面：前后 = 上下错开）
    R(d, (11, 21 + l0, 15, 28 + l0), HAZMAT_D)
    R(d, (17, 21 + l1, 21, 28 + l1), HAZMAT_D)
    R(d, (11, 26 + l0, 15, 29 + l0), BOOT)
    R(d, (17, 26 + l1, 21, 29 + l1), BOOT)


def human_head_front(d, dy=0, b=0):
    """真人头部（正面）：头发 → 脸 → 耳朵 → 防辐射护目镜（戴在眼睛上）→ 刘海 → 嘴。

    dy 为整体纵向偏移（主角 dy=0，头部靠上；安保 Boss 身形更低用 dy=5）。
    关键：护目镜是**戴在眼睛上的一副眼镜**，不是把整张脸罩住的面罩——否则会像机器人。
    """
    y = lambda v: v + dy + b
    E(d, (10, y(2), 22, y(15)), HAIR)              # 头发轮廓（比脸略大）
    E(d, (11, y(5), 21, y(16)), SKIN)              # 脸
    R(d, (9, y(9), 11, y(13)), SKIN_D)             # 左耳
    R(d, (21, y(9), 23, y(13)), SKIN_D)            # 右耳
    R(d, (13, y(12), 19, y(13)), SKIN_D)           # 颧影
    # 护目镜：横带 + 双镜片（较小、戴在眼睛上，露出额头与脸颊）
    R(d, (9, y(9), 23, y(10)), GOG_STRAP)
    E(d, (11, y(8), 16, y(12)), GOG_RIM)
    E(d, (12, y(9), 15, y(11)), GOG_LENS)
    E(d, (16, y(8), 21, y(12)), GOG_RIM)
    E(d, (17, y(9), 20, y(11)), GOG_LENS)
    P(d, 13, y(9), (235, 253, 255))                # 镜片高光
    P(d, 18, y(9), (235, 253, 255))
    # 刘海 + 两侧鬓角
    R(d, (11, y(3), 21, y(5)), HAIR)
    P(d, 11, y(6), HAIR); P(d, 20, y(6), HAIR)
    P(d, 12, y(7), HAIR_HI); P(d, 19, y(7), HAIR_HI)
    P(d, 11, y(8), HAIR); P(d, 20, y(8), HAIR)
    R(d, (15, y(14), 17, y(15)), MOUTH)            # 嘴


def hero_front(rng, leg=None, breathe=0):
    """正面（瞄准朝向镜头/南）：真人脸 + 防辐射护目镜、防护服、胸前警示条、双手在腹前。"""
    img = new()
    d = ImageDraw.Draw(img)
    b = breathe
    E(d, (9, 25, 23, 30), (0, 0, 0, 80))          # 地面阴影
    _hero_legs_front(d, leg)
    # 躯干（防护服）
    R(d, (10, 12 + b, 22, 24 + b), HAZMAT)
    R(d, (10, 12 + b, 22, 15 + b), HAZMAT_L)
    R(d, (10, 19 + b, 22, 20 + b), WARN)          # 警示条
    R(d, (15, 13 + b, 17, 24 + b), HAZMAT_D)      # 前襟拉链
    R(d, (11, 11 + b, 21, 13 + b), HAZMAT_D)      # 立领
    # 背包肩带
    R(d, (12, 14 + b, 13, 21 + b), STRAP)
    R(d, (19, 14 + b, 20, 21 + b), STRAP)
    # 双臂 + 双手（腹前持枪位）
    R(d, (7, 13 + b, 10, 21 + b), HAZMAT)
    R(d, (22, 13 + b, 25, 21 + b), HAZMAT)
    R(d, (7, 20 + b, 10, 23 + b), GLOVE)
    R(d, (22, 20 + b, 25, 23 + b), GLOVE)
    R(d, (12, 20 + b, 16, 23 + b), GLOVE)
    R(d, (16, 20 + b, 20, 23 + b), GLOVE)
    # 脖子 + 真人头
    R(d, (14, 12 + b, 18, 15 + b), SKIN_D)
    human_head_front(d, 0, b)
    return finish(img, rng, 10)


def hero_back(rng, leg=None, breathe=0):
    """背面（瞄准朝上/北）：后脑（头发 + 绕过的护目镜带）、工程背包（双气罐）。"""
    img = new()
    d = ImageDraw.Draw(img)
    b = breathe
    E(d, (9, 25, 23, 30), (0, 0, 0, 80))
    _hero_legs_front(d, leg)
    # 躯干
    R(d, (10, 12 + b, 22, 24 + b), HAZMAT)
    R(d, (10, 12 + b, 22, 15 + b), HAZMAT_L)
    R(d, (11, 11 + b, 21, 13 + b), HAZMAT_D)      # 后领
    # 工程背包（醒目）
    R(d, (11, 13 + b, 21, 24 + b), HAZMAT_D)
    R(d, (12, 14 + b, 20, 23 + b), (70, 88, 108))
    R(d, (12, 15 + b, 14, 22 + b), METAL)          # 气罐
    R(d, (18, 15 + b, 20, 22 + b), METAL)
    R(d, (12, 14 + b, 14, 15 + b), METAL_L)
    R(d, (18, 14 + b, 20, 15 + b), METAL_L)
    R(d, (15, 16 + b, 17, 21 + b), STRAP)
    # 肩带
    R(d, (9, 12 + b, 11, 21 + b), STRAP)
    R(d, (21, 12 + b, 23, 21 + b), STRAP)
    # 双臂
    R(d, (7, 13 + b, 10, 21 + b), HAZMAT)
    R(d, (22, 13 + b, 25, 21 + b), HAZMAT)
    R(d, (7, 20 + b, 10, 23 + b), GLOVE)
    R(d, (22, 20 + b, 25, 23 + b), GLOVE)
    # 脖子
    R(d, (14, 12 + b, 18, 15 + b), SKIN_D)
    # 后脑：整头头发 + 耳朵 + 绕到后面的护目镜带
    R(d, (9, 9 + b, 11, 13 + b), SKIN_D)
    R(d, (21, 9 + b, 23, 13 + b), SKIN_D)
    E(d, (10, 3 + b, 22, 16 + b), HAIR)
    E(d, (11, 5 + b, 21, 14 + b), HAIR_HI)
    R(d, (11, 11 + b, 21, 14 + b), HAIR)           # 后脑发脚
    R(d, (9, 9 + b, 23, 10 + b), GOG_STRAP)        # 护目镜带
    P(d, 13, 7 + b, HAIR_GREY); P(d, 18, 12 + b, HAIR_GREY)
    return finish(img, rng, 10)


def hero_side(rng, leg=None, breathe=0):
    """侧面（瞄准朝右/东，朝左时整体水平翻转）：侧脸（鼻子/下巴）、护目镜镜片朝右、背包在身后。"""
    img = new()
    d = ImageDraw.Draw(img)
    b = breathe
    E(d, (10, 25, 22, 30), (0, 0, 0, 80))
    f, k = _WALK[leg % 4] if leg is not None else (0, 0)
    # 双腿（侧面：前后 = 左右摆动）
    R(d, (12 + k, 21, 16 + k, 28), HAZMAT_D)
    R(d, (15 + f, 21, 19 + f, 28), HAZMAT_D)
    R(d, (12 + k, 26, 16 + k, 29), BOOT)
    R(d, (15 + f, 26, 19 + f, 29), BOOT)
    # 躯干（侧面较窄）
    R(d, (12, 12 + b, 20, 24 + b), HAZMAT)
    R(d, (12, 12 + b, 20, 15 + b), HAZMAT_L)
    R(d, (17, 13 + b, 19, 24 + b), HAZMAT_D)       # 前襟
    # 背包（身后 = 左）
    R(d, (9, 13 + b, 13, 23 + b), HAZMAT_D)
    R(d, (9, 14 + b, 11, 22 + b), METAL)
    R(d, (10, 13 + b, 13, 14 + b), METAL_L)
    # 肩带
    R(d, (14, 12 + b, 15, 21 + b), STRAP)
    # 前臂（伸向右侧持枪） + 后臂
    R(d, (18, 13 + b, 24, 17 + b), HAZMAT)
    R(d, (22, 13 + b, 25, 17 + b), GLOVE)
    R(d, (13, 16 + b, 17, 20 + b), HAZMAT)
    # 脖子
    R(d, (14, 12 + b, 19, 15 + b), SKIN_D)
    # 侧脸：头发 → 脸 → 鼻子/下巴
    E(d, (10, 3 + b, 21, 16 + b), HAIR)
    E(d, (12, 6 + b, 21, 16 + b), SKIN)
    R(d, (11, 4 + b, 21, 7 + b), HAIR)             # 发顶
    R(d, (11, 12 + b, 14, 15 + b), HAIR)           # 后脑发脚
    P(d, 21, 11 + b, SKIN_D)                       # 鼻尖
    R(d, (18, 14 + b, 21, 15 + b), SKIN_D)         # 下巴影
    R(d, (12, 10 + b, 14, 13 + b), SKIN_D)         # 耳
    # 护目镜（侧面：横带 + 一片镜片，朝右）
    R(d, (10, 9 + b, 21, 10 + b), GOG_STRAP)
    E(d, (13, 8 + b, 20, 13 + b), GOG_RIM)
    E(d, (14, 9 + b, 19, 12 + b), GOG_LENS)
    P(d, 16, 10 + b, (235, 253, 255))
    return finish(img, rng, 10)


def sprite_hero(rng):
    """雷恩·维恩的身体：front/back/side 三视图 × idle(2)/walk(6)/hurt(2)。不含武器。"""
    out = OrderedDict()
    for view, fn in (("front", hero_front), ("back", hero_back), ("side", hero_side)):
        out[f"{view}_idle"] = [fn(rng, leg=None, breathe=0), fn(rng, leg=None, breathe=1)]
        out[f"{view}_walk"] = [fn(rng, leg=i, breathe=_WALK_BOB[i]) for i in range(4)]
        out[f"{view}_hurt"] = [tint_hurt(fn(rng, leg=None), rng),
                               tint_hurt(fn(rng, leg=2), rng)]
    return out


# ================================================================== 武器（朝上绘制，握把在画布中心）
# 约定：32×32 画布，握把（手部锚点）位于正中心 (16,16)，枪管朝上（北）。
# 渲染时整张图绕中心旋转到瞄准方向，因此「枪口世界坐标 = 握把 + 枪管长度 × 瞄准方向」。
# muzzle_len 为枪口到握把的距离（像素，32 基准），写入 data/sprites.json 供引擎读取。


def weapon_pistol(rng, fire=False):
    """萤火 · 激光手枪：粗枪管 + 青色能量核心（深色枪身，与防护服高对比）。"""
    img = new()
    d = ImageDraw.Draw(img)
    R(d, (13, 13, 19, 24), GUN_D)          # 握把
    R(d, (14, 14, 18, 23), GUN)
    R(d, (14, 14, 18, 15), GUN_L)
    R(d, (12, 8, 20, 14), GUN_D)           # 机匣
    R(d, (12, 8, 20, 13), GUN)
    R(d, (12, 8, 20, 9), GUN_L)
    R(d, (13, 10, 19, 13), CELL)           # 能量核心
    R(d, (14, 11, 18, 12), (222, 252, 255))
    R(d, (13, 2, 19, 9), GUN_D)            # 粗枪管
    R(d, (14, 2, 18, 9), GUN)
    R(d, (13, 2, 19, 3), GUN_L)
    R(d, (12, 5, 14, 7), GUN_L)            # 准星
    R(d, (18, 5, 20, 7), GUN_L)
    if fire:
        E(d, (10, 0, 22, 7), FLASH)
        R(d, (12, 1, 20, 5), (255, 252, 226))
    return finish(img, rng, 9)


def weapon_rifle(rng, fire=False):
    """风暴 · 脉冲步枪：长粗枪管 + 制退器 + 瞄具 + 弹匣 + 枪托。"""
    img = new()
    d = ImageDraw.Draw(img)
    R(d, (14, 23, 18, 31), GUN_D)          # 枪托（身后）
    R(d, (15, 23, 17, 30), GUN)
    R(d, (13, 14, 19, 24), GUN_D)          # 握把
    R(d, (14, 15, 18, 23), GUN)
    R(d, (18, 20, 22, 28), GUN_D)          # 弹匣
    R(d, (19, 21, 21, 27), WARN)
    R(d, (12, 9, 20, 16), GUN_D)           # 机匣
    R(d, (12, 9, 20, 15), GUN)
    R(d, (12, 9, 20, 10), GUN_L)
    R(d, (13, 13, 19, 14), WARN)           # 警示条
    R(d, (14, 4, 18, 9), GUN_D)            # 瞄具
    R(d, (15, 5, 17, 8), CELL)
    R(d, (13, 1, 19, 10), GUN_D)           # 长粗枪管
    R(d, (14, 1, 18, 10), GUN)
    R(d, (13, 1, 19, 2), GUN_L)
    R(d, (11, 1, 21, 4), GUN_D)            # 枪口制退器
    R(d, (12, 1, 20, 3), GUN_L)
    if fire:
        E(d, (9, 0, 23, 8), FLASH)
        R(d, (12, 1, 20, 6), (255, 252, 226))
    return finish(img, rng, 9)


def weapon_mg(rng, fire=False):
    """火神 · 2180 重机枪：粗散热罩枪管 + 侧挂弹箱与弹链 + 提把。

    比步枪更「宽、重、方」，在 32px 里靠一圈散热环和左侧弹箱拉开辨识度。
    """
    img = new()
    d = ImageDraw.Draw(img)
    R(d, (14, 24, 20, 31), GUN_D)          # 枪托
    R(d, (15, 25, 19, 30), GUN)
    R(d, (13, 14, 19, 24), GUN_D)          # 握把
    R(d, (14, 15, 18, 23), GUN)
    # 侧挂弹箱 + 弹链（重机枪的招牌）
    R(d, (3, 9, 11, 20), GUN_D)
    R(d, (4, 10, 10, 19), METAL_D)
    R(d, (4, 10, 10, 11), METAL)
    R(d, (5, 13, 9, 16), WARN)
    for yy in (11, 14, 17):
        R(d, (10, yy, 12, yy + 1), WARN)
    # 机匣
    R(d, (11, 8, 21, 15), GUN_D)
    R(d, (12, 9, 20, 14), GUN)
    R(d, (12, 9, 20, 10), GUN_L)
    R(d, (13, 12, 19, 13), WARN)
    # 散热罩 + 三道环
    R(d, (12, 2, 20, 9), GUN_D)
    R(d, (13, 2, 19, 8), GUN)
    for yy in (3, 5, 7):
        R(d, (12, yy, 20, yy), GUN_L)
    R(d, (14, 4, 18, 6), GUN_D)            # 散热槽
    # 枪口
    R(d, (11, 0, 21, 3), GUN_D)
    R(d, (12, 0, 20, 2), METAL_L)
    # 提把
    R(d, (20, 6, 23, 9), GUN_D)
    R(d, (21, 7, 22, 8), GUN_L)
    if fire:
        E(d, (7, 0, 25, 9), FLASH)
        R(d, (11, 0, 21, 6), (255, 252, 226))
    return finish(img, rng, 9)


def weapon_shotgun(rng, fire=False):
    """破碎者 · 等离子霰弹：双管并列 + 泵动护木，轮廓比步枪明显更「粗短」。

    辨识点：枪管宽度几乎是步枪的两倍，中间一道分隔壁，下方是带防滑纹的护木。
    """
    img = new()
    d = ImageDraw.Draw(img)
    R(d, (14, 25, 18, 31), STRAP)          # 木质枪托
    R(d, (15, 25, 17, 30), (94, 78, 58))
    R(d, (13, 16, 19, 25), GUN_D)          # 握把
    R(d, (14, 17, 18, 24), GUN)
    # 双管（宽枪管是霰弹枪的招牌）
    R(d, (10, 2, 22, 13), GUN_D)
    R(d, (11, 3, 21, 12), GUN)
    R(d, (11, 3, 21, 4), GUN_L)
    R(d, (15, 3, 16, 12), GUN_D)           # 两管之间的分隔
    R(d, (9, 1, 23, 3), GUN_D)             # 枪口
    R(d, (10, 1, 22, 2), METAL_L)
    # 泵动护木 + 防滑纹
    R(d, (9, 13, 23, 18), GUN_D)
    R(d, (10, 14, 22, 17), (78, 70, 60))
    for yy in (14, 16):
        R(d, (11, yy, 21, yy), GUN_D)
    R(d, (10, 12, 22, 13), WARN)           # 警示条
    # 机匣
    R(d, (12, 18, 20, 23), GUN_D)
    R(d, (13, 19, 19, 22), GUN)
    R(d, (13, 19, 19, 20), GUN_L)
    if fire:
        E(d, (6, 0, 26, 8), FLASH)
        R(d, (10, 1, 22, 6), (255, 252, 226))
    return finish(img, rng, 9)


def weapon_railgun(rng, fire=False):
    """磁轨 · 2180 轨道炮：两根平行导轨夹一条青色能量通道，中段外露线圈。

    导轨要「细而长」（射程 2400 的视觉暗示），机匣与电池后端则要「方而重」。
    """
    img = new()
    d = ImageDraw.Draw(img)
    R(d, (13, 24, 19, 31), GUN_D)          # 后部配重
    R(d, (14, 25, 18, 30), GUN)
    R(d, (13, 15, 19, 25), GUN_D)          # 握把
    R(d, (14, 16, 18, 24), GUN)
    # 两根导轨
    R(d, (9, 0, 12, 19), GUN_D)
    R(d, (10, 1, 11, 18), METAL_L)
    R(d, (20, 0, 23, 19), GUN_D)
    R(d, (21, 1, 22, 18), METAL_L)
    # 能量通道 + 三道线圈
    R(d, (12, 1, 20, 19), CELL_D)
    R(d, (14, 2, 18, 18), CELL)
    R(d, (15, 2, 17, 18), (222, 252, 255))
    for yy in (4, 9, 14):
        R(d, (11, yy, 21, yy + 1), GUN_L)
    # 机匣 / 电池
    R(d, (10, 17, 22, 24), GUN_D)
    R(d, (11, 18, 21, 23), GUN)
    R(d, (11, 18, 21, 19), GUN_L)
    R(d, (19, 20, 23, 24), CELL_D)
    R(d, (20, 21, 22, 23), CELL)
    if fire:
        E(d, (6, 0, 26, 10), (196, 244, 255))
        R(d, (12, 0, 20, 6), (255, 255, 255))
    return finish(img, rng, 9)


def weapon_arc(rng, fire=False):
    """电弧 · 特斯拉枪：枪口一圈线圈 + 两根放电叉，枪身方、短、带绝缘环。"""
    img = new()
    d = ImageDraw.Draw(img)
    R(d, (14, 24, 18, 31), GUN_D)          # 枪托
    R(d, (15, 25, 17, 30), GUN)
    R(d, (13, 15, 19, 24), GUN_D)          # 握把
    R(d, (14, 16, 18, 23), GUN)
    # 方机身 + 绝缘环
    R(d, (11, 10, 21, 19), GUN_D)
    R(d, (12, 11, 20, 18), GUN)
    R(d, (12, 11, 20, 12), GUN_L)
    for yy in (13, 16):
        R(d, (11, yy, 21, yy + 1), (128, 108, 176))
    R(d, (14, 14, 18, 15), CELL)
    # 线圈：三道横向环
    for yy in (4, 7, 10):
        R(d, (9, yy, 23, yy + 2), METAL_D)
        R(d, (10, yy, 22, yy + 1), METAL)
        R(d, (13, yy, 19, yy + 1), CELL)
    # 两根放电叉
    R(d, (8, 1, 10, 8), METAL_L)
    R(d, (22, 1, 24, 8), METAL_L)
    R(d, (9, 0, 10, 3), CELL)
    R(d, (22, 0, 23, 3), CELL)
    # 枪口发射球
    R(d, (14, 0, 18, 3), CELL_D)
    R(d, (15, 0, 17, 2), (236, 224, 255))
    if fire:
        E(d, (7, 0, 25, 10), (206, 180, 255))
        R(d, (9, 0, 23, 6), (244, 238, 255))
    return finish(img, rng, 9)


WEAPONS = OrderedDict([
    ("firefly", {"fn": weapon_pistol, "muzzle_len": 14, "fps": {"idle": 1, "fire": 14}}),
    ("storm",   {"fn": weapon_rifle,  "muzzle_len": 15, "fps": {"idle": 1, "fire": 14}}),
    ("vulcan",  {"fn": weapon_mg,     "muzzle_len": 16, "fps": {"idle": 1, "fire": 18}}),
    ("breaker", {"fn": weapon_shotgun, "muzzle_len": 15, "fps": {"idle": 1, "fire": 12}}),
    ("railgun", {"fn": weapon_railgun, "muzzle_len": 22, "fps": {"idle": 1, "fire": 10}}),
    ("arc",     {"fn": weapon_arc,     "muzzle_len": 17, "fps": {"idle": 1, "fire": 14}}),
])


# ------------------------------------------------------------------ 主流程
BUILDERS = OrderedDict([
    ("hero", sprite_hero),
    ("security", sprite_security),
    ("mutant_dog", sprite_dog),
    ("mutant_rat", sprite_rat),
    ("vine", sprite_vine),
    ("spore", sprite_spore),
    ("ghoul", sprite_ghoul),
    ("behemoth", sprite_behemoth),
    ("mother", sprite_mother),
])

# 动画播放帧率与是否随朝向旋转
META = {
    "hero":       {"fps": {}, "rotate": False},   # 三视图手动切换，不整体旋转
    "security":   {"fps": {"idle": 4, "walk": 11, "shoot": 16, "hurt": 7}, "rotate": True},
    "mutant_dog": {"fps": {"idle": 3, "walk": 12, "attack": 14}, "rotate": True},
    "mutant_rat": {"fps": {"idle": 3, "walk": 13, "attack": 14}, "rotate": True},
    "vine":       {"fps": {"idle": 5, "attack": 9}, "rotate": False},
    "spore":      {"fps": {"idle": 5, "attack": 8}, "rotate": False},
    "ghoul":      {"fps": {"idle": 3, "walk": 10, "attack": 12}, "rotate": True},
    "behemoth":   {"fps": {"idle": 3, "walk": 9, "attack": 11}, "rotate": True},
    "mother":     {"fps": {"idle": 2, "attack": 6}, "rotate": False},
}


def _hero_fps_map():
    """hero 的动画名是 <view>_<anim> 组合，帧率按后缀取。"""
    base = {"idle": 4, "walk": 11, "hurt": 7}
    return {f"{v}_{a}": f for v in ("front", "back", "side") for a, f in base.items()}


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    # base_angle_deg：素材以「朝上(北)」绘制，引擎旋转公式为 rotate(surf, -θ - base_angle_deg)。
    # 经像素实证，正确值为 +90（旧值 -90 会让所有旋转贴图整体反 180°）。
    manifest = {"size": SRC, "sizes": SIZES, "base_angle_deg": 90,
                "sprites": {}, "weapons": {}}
    for key, builder in BUILDERS.items():
        rng = random.Random(stable_seed(key))
        anims = builder(rng)
        meta = META.get(key, {})
        fps_map = _hero_fps_map() if key == "hero" else meta.get("fps", {})
        entry = {"anims": {}, "rotate": meta.get("rotate", True)}
        for size in SIZES:
            folder = os.path.join(OUT_DIR, str(size))
            os.makedirs(folder, exist_ok=True)
            for anim, frames in anims.items():
                for i, img in enumerate(frames):
                    out = img if size == SRC else img.resize((size, size), Image.NEAREST)
                    out.save(os.path.join(folder, f"{key}_{anim}_{i}.png"))
        for anim, frames in anims.items():
            entry["anims"][anim] = {
                "frames": len(frames),
                "fps": fps_map.get(anim, 8),
            }
        manifest["sprites"][key] = entry
        total = sum(len(f) for f in anims.values())
        print(f"  {key:12s} 动画 {len(anims)} 段 共 {total} 帧")

    # ---- 武器贴图（独立目录 assets/sprites/weapons/<size>/）----
    for key, spec in WEAPONS.items():
        rng = random.Random(stable_seed("wpn_" + key))
        fn = spec["fn"]
        anims = OrderedDict([
            ("idle", [fn(rng, fire=False)]),
            ("fire", [fn(rng, fire=True), fn(rng, fire=False)]),
        ])
        entry = {"muzzle_len": spec["muzzle_len"], "anims": {}}
        for size in SIZES:
            folder = os.path.join(OUT_DIR, "weapons", str(size))
            os.makedirs(folder, exist_ok=True)
            for anim, frames in anims.items():
                for i, img in enumerate(frames):
                    out = img if size == SRC else img.resize((size, size), Image.NEAREST)
                    out.save(os.path.join(folder, f"{key}_{anim}_{i}.png"))
        for anim, frames in anims.items():
            entry["anims"][anim] = {
                "frames": len(frames),
                "fps": spec.get("fps", {}).get(anim, 8),
            }
        manifest["weapons"][key] = entry
        print(f"  [武器] {key:10s} 枪口距握把 {spec['muzzle_len']}px  {list(anims.keys())}")

    # 预览图（每个角色一行，4× 放大）
    rows = []
    for key, builder in BUILDERS.items():
        rng = random.Random(stable_seed(key))
        anims = builder(rng)
        cells = []
        for anim, frames in anims.items():
            cells.extend(frames)
        rows.append((key, cells))
    maxc = max(len(c) for _, c in rows)
    CW = SRC + 4
    sheet = Image.new("RGBA", (maxc * CW, len(rows) * CW), (18, 20, 24, 255))
    for r, (key, cells) in enumerate(rows):
        for c, img in enumerate(cells):
            sheet.paste(img, (c * CW + 2, r * CW + 2), img)
    sheet = sheet.resize((sheet.width * 4, sheet.height * 4), Image.NEAREST)
    sheet.save(os.path.join(OUT_DIR, "preview_sprites.png"))

    with open(os.path.join(DATA_DIR, "sprites.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print(f"[OK] 角色贴图已生成 → {OUT_DIR}")
    print(f"[OK] 清单 → {os.path.join(DATA_DIR, 'sprites.json')}")
    print(f"[OK] 预览 → {os.path.join(OUT_DIR, 'preview_sprites.png')}")


if __name__ == "__main__":
    main()
