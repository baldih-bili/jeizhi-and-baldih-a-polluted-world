"""程序化生成《RBMK显示屏》2D 像素风贴图（第一优先级方案：Pillow 100% 成功）。

风格：废土 / 核污染 / 冷色调（青绿 #3E6E5A、灰褐 #6E6A5A、锈红 #7C4A2E）。

图块清单（13 种）：
  地板 Ground : floor_concrete 混凝土裂缝 / floor_metal 锈蚀金属板
                floor_sand 辐射沙地 / floor_pipes 管道网
  墙壁 Wall   : wall_concrete 厚重混凝土 / wall_rust 生锈管道墙 / wall_glass 玻璃碎裂(可透光)
  装饰 Decal  : decal_ooze 泄漏绿色废液 / decal_vines 变异藤蔓
  物件 Object : obj_barrel 辐射桶 / obj_terminal 废弃终端
  门   Door   : door_security 安全门 / door_pipe 管道舱门

所有贴图带：明暗噪点(Noise) + 轮廓描边(Outline) + 顶亮底暗的厚度感。

输出：
  assets/tiles/<size>/<key>.png   单张
  assets/tiles/tiles_<size>.png   图集（Sprite Sheet，带透明留白对齐）
  assets/tiles/preview_<size>.png 预览图（放大 + 编号）
  data/tiles.json                 图块清单（供 AssetManager 读取）

用法：
  python tools/generate_tiles.py            # 生成 32 与 64 两套
  python tools/generate_tiles.py --size 32  # 仅 32
"""

import argparse
import json
import os
import random

from PIL import Image, ImageDraw

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_ROOT = os.path.join(BASE, "assets", "tiles")
DATA_DIR = os.path.join(BASE, "data")


def stable_seed(text):
    """跨进程稳定的种子（内置 hash() 受 PYTHONHASHSEED 影响会变，导致每次生成的图不一致）。"""
    import zlib
    return zlib.crc32(str(text).encode("utf-8")) & 0x7FFFFFFF

SIZE = 32  # 全局当前尺寸（由 main 设定）

# ---------------------------------------------------------------- 调色板
# 冷色调废土：青绿 / 灰褐 / 锈红
CONCRETE = (96, 100, 106)
CONCRETE_D = (62, 66, 72)
CONCRETE_L = (128, 134, 142)
METAL = (84, 92, 100)
METAL_D = (52, 58, 66)
METAL_L = (120, 130, 140)
RUST = (124, 74, 46)
RUST_D = (82, 44, 26)
RUST_L = (162, 104, 64)
SAND = (130, 118, 84)
SAND_D = (98, 90, 64)
SAND_G = (104, 118, 78)
GLASS = (104, 156, 168)
GLASS_L = (176, 224, 232)
RAD_GREEN = (96, 214, 120)
OOZE = (74, 176, 96)
OOZE_D = (42, 116, 60)
OOZE_L = (140, 232, 150)
# 核污染水（幽绿发光水体）
WATER = (34, 96, 84)
WATER_D = (18, 58, 54)
WATER_L = (96, 206, 176)
VINE = (78, 128, 72)
VINE_D = (46, 82, 46)
VINE_L = (124, 178, 96)
WARN_Y = (224, 186, 66)
WARN_K = (38, 34, 30)
DOOR = (132, 150, 160)
DOOR_D = (72, 86, 96)
SHADOW = (10, 14, 14)


def clamp(v):
    return max(0, min(255, int(v)))


def shift(c, d):
    return (clamp(c[0] + d), clamp(c[1] + d), clamp(c[2] + d), 255)


def new_tile(bg=(0, 0, 0, 0)):
    return Image.new("RGBA", (SIZE, SIZE), bg)


def noise_fill(img, base, amount, rng, alpha=255):
    """逐像素噪点填充：明暗抖动，形成像素质感。"""
    px = img.load()
    for y in range(SIZE):
        for x in range(SIZE):
            n = rng.randint(-amount, amount)
            px[x, y] = (clamp(base[0] + n), clamp(base[1] + n), clamp(base[2] + n), alpha)


def speckle(img, rng, colors, count, size=1):
    """随机撒点（高光 / 暗斑）。"""
    d = ImageDraw.Draw(img)
    for _ in range(count):
        x = rng.randrange(SIZE)
        y = rng.randrange(SIZE)
        c = rng.choice(colors)
        d.rectangle([x, y, x + size - 1, y + size - 1], fill=c)


def outline(img, color, inset=0, width=1):
    d = ImageDraw.Draw(img)
    d.rectangle([inset, inset, SIZE - 1 - inset, SIZE - 1 - inset], outline=color, width=width)


def bevel(img, light, dark, w=2):
    """顶部/左侧提亮、底部/右侧压暗，制造厚度。"""
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, SIZE - 1, w - 1], fill=light)
    d.rectangle([0, 0, w - 1, SIZE - 1], fill=light)
    d.rectangle([0, SIZE - w, SIZE - 1, SIZE - 1], fill=dark)
    d.rectangle([SIZE - w, 0, SIZE - 1, SIZE - 1], fill=dark)


def random_walk(rng, x, y, steps, seg):
    pts = [(x, y)]
    for _ in range(steps):
        x = max(0, min(SIZE - 1, x + rng.choice([-seg, 0, seg])))
        y = max(0, min(SIZE - 1, y + rng.choice([-seg, 0, seg])))
        pts.append((x, y))
    return pts


# ---------------------------------------------------------------- 地板
def floor_concrete(rng):
    img = new_tile()
    noise_fill(img, CONCRETE, 14, rng)
    d = ImageDraw.Draw(img)
    # 裂缝
    for _ in range(rng.randint(2, 3)):
        x, y = rng.randrange(SIZE), rng.randrange(SIZE)
        pts = random_walk(rng, x, y, rng.randint(4, 7), 4)
        d.line(pts, fill=CONCRETE_D, width=1)
    speckle(img, rng, [shift(CONCRETE, 26), CONCRETE_D], 22)
    # 砖缝：轻微网格，增强"地砖"质感
    d.line([0, SIZE // 2, SIZE, SIZE // 2], fill=shift(CONCRETE, -22), width=1)
    d.line([SIZE // 2, 0, SIZE // 2, SIZE], fill=shift(CONCRETE, -22), width=1)
    outline(img, shift(CONCRETE, -30), width=1)
    return img


def floor_metal(rng):
    img = new_tile()
    noise_fill(img, METAL, 12, rng)
    d = ImageDraw.Draw(img)
    # 面板分割线
    d.line([0, SIZE // 2, SIZE, SIZE // 2], fill=METAL_D, width=1)
    d.line([SIZE // 2, 0, SIZE // 2, SIZE], fill=METAL_D, width=1)
    # 铆钉
    for (rx, ry) in [(4, 4), (SIZE - 5, 4), (4, SIZE - 5), (SIZE - 5, SIZE - 5)]:
        d.ellipse([rx - 1, ry - 1, rx + 1, ry + 1], fill=METAL_L)
        d.point((rx, ry + 1), fill=METAL_D)
    # 锈斑
    for _ in range(rng.randint(6, 10)):
        x, y = rng.randrange(SIZE), rng.randrange(SIZE)
        d.rectangle([x, y, x + rng.randint(0, 1), y + rng.randint(0, 1)], fill=RUST_D)
    speckle(img, rng, [METAL_L, METAL_D], 16)
    outline(img, METAL_D, width=1)
    return img


def floor_sand(rng):
    img = new_tile()
    noise_fill(img, SAND, 16, rng)
    speckle(img, rng, [SAND_D, SAND_G, shift(SAND, 22)], 46)
    d = ImageDraw.Draw(img)
    # 辐射绿点（稀疏）
    for _ in range(rng.randint(3, 6)):
        x, y = rng.randrange(SIZE), rng.randrange(SIZE)
        d.point((x, y), fill=OOZE)
    outline(img, SAND_D, width=1)
    return img


def floor_pipes(rng):
    img = new_tile()
    noise_fill(img, METAL_D, 10, rng)
    d = ImageDraw.Draw(img)
    # 三根横向管道
    for i, y in enumerate((7, 16, 25)):
        body = RUST if i % 2 == 0 else METAL
        d.rectangle([0, y - 2, SIZE - 1, y + 2], fill=body)
        d.line([0, y - 2, SIZE - 1, y - 2], fill=shift(body, 34))  # 顶高光
        d.line([0, y + 2, SIZE - 1, y + 2], fill=shift(body, -34))  # 底阴影
    speckle(img, rng, [METAL_L, RUST_D, METAL_D], 14)
    outline(img, (24, 28, 32), width=1)
    return img


def water_contaminated(rng):
    """核污染水：幽绿半透明水体 + 波纹 + 气泡 + 放射性微光。"""
    img = new_tile((WATER[0], WATER[1], WATER[2], 236))
    d = ImageDraw.Draw(img)
    # 深浅斑驳（水体浑浊感）
    for _ in range(rng.randint(10, 16)):
        x, y = rng.randrange(SIZE), rng.randrange(SIZE)
        r = rng.randint(2, 5)
        c = WATER_D if rng.random() < 0.5 else WATER_L
        d.ellipse([x - r, y - r, x + r, y + r], fill=(c[0], c[1], c[2], 70))
    # 波纹（横向起伏亮线）
    for k in range(3):
        y0 = 6 + k * 9 + rng.randint(-1, 1)
        pts = [(x, y0 + int(2 * (1 if (x // 3 + k) % 2 == 0 else -1))) for x in range(0, SIZE, 2)]
        d.line(pts, fill=(*WATER_L, 150), width=1)
    # 气泡
    for _ in range(rng.randint(3, 6)):
        x, y = rng.randrange(3, SIZE - 4), rng.randrange(3, SIZE - 4)
        r = rng.randint(1, 2)
        d.ellipse([x - r, y - r, x + r, y + r], outline=(*WATER_L, 190))
    # 放射性微光点
    for _ in range(rng.randint(2, 4)):
        x, y = rng.randrange(SIZE), rng.randrange(SIZE)
        d.point((x, y), fill=(*RAD_GREEN, 220))
    # 液面边缘压暗
    outline(img, WATER_D, width=1)
    return img


# ---------------------------------------------------------------- 墙壁
def wall_concrete(rng):
    img = new_tile()
    noise_fill(img, CONCRETE_L, 12, rng)
    d = ImageDraw.Draw(img)
    # 砖块接缝
    for y in (0, SIZE // 2):
        d.line([0, y, SIZE - 1, y], fill=CONCRETE_D, width=1)
    off = 0 if rng.random() < 0.5 else SIZE // 2
    d.line([off, 0, off, SIZE // 2], fill=CONCRETE_D, width=1)
    d.line([(off + SIZE // 2) % SIZE, SIZE // 2, (off + SIZE // 2) % SIZE, SIZE - 1],
           fill=CONCRETE_D, width=1)
    speckle(img, rng, [CONCRETE_D, shift(CONCRETE_L, 24)], 30)
    bevel(img, shift(CONCRETE_L, 26), CONCRETE_D, w=2)
    outline(img, (48, 52, 58), width=1)
    return img


def wall_rust(rng):
    img = new_tile()
    noise_fill(img, RUST_D, 14, rng)
    d = ImageDraw.Draw(img)
    # 中央竖向输管
    d.rectangle([SIZE // 2 - 7, 0, SIZE // 2 + 7, SIZE - 1], fill=RUST)
    d.line([SIZE // 2 - 7, 0, SIZE // 2 - 7, SIZE - 1], fill=RUST_L)
    d.line([SIZE // 2 + 7, 0, SIZE // 2 + 7, SIZE - 1], fill=shift(RUST, -40))
    # 管箍
    for y in (6, SIZE - 8):
        d.rectangle([SIZE // 2 - 9, y, SIZE // 2 + 9, y + 2], fill=METAL_D)
    speckle(img, rng, [RUST_L, RUST_D, METAL_D], 30)
    bevel(img, RUST_L, RUST_D, w=2)
    outline(img, (52, 30, 20), width=1)
    return img


def wall_glass(rng):
    img = new_tile((0, 35, 42, 150))  # 半透明底（可透光）
    d = ImageDraw.Draw(img)
    # 玻璃本体（半透明青）
    d.rectangle([2, 2, SIZE - 3, SIZE - 3], fill=(GLASS[0], GLASS[1], GLASS[2], 150))
    # 内部微亮
    d.rectangle([4, 4, SIZE - 5, SIZE // 2], fill=(GLASS_L[0], GLASS_L[1], GLASS_L[2], 60))
    # 裂纹
    cx, cy = SIZE // 2, SIZE // 2
    for _ in range(rng.randint(4, 6)):
        pts = random_walk(rng, cx, cy, rng.randint(3, 6), 4)
        d.line(pts, fill=(220, 240, 245, 210), width=1)
    d.point((cx, cy), fill=(255, 255, 255, 240))
    # 金属框
    d.rectangle([0, 0, SIZE - 1, SIZE - 1], outline=METAL, width=2)
    outline(img, METAL_D, width=1)
    return img


# ---------------------------------------------------------------- 装饰（Decals，透明叠加层）
def decal_ooze(rng):
    img = new_tile()
    d = ImageDraw.Draw(img)
    cx = SIZE // 2 + rng.randint(-3, 3)
    cy = SIZE // 2 + rng.randint(-3, 3)
    # 不规则液池（较小，读作"水洼"而非整格）
    for r in range(9, 2, -1):
        rx = rng.randint(r - 1, r + 1)
        ry = rng.randint(r - 1, r + 1)
        col = OOZE_D if r > 5 else OOZE
        d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=(col[0], col[1], col[2], 240))
    d.ellipse([cx - 4, cy - 3, cx + 2, cy + 1], fill=(OOZE_L[0], OOZE_L[1], OOZE_L[2], 225))
    # 气泡
    for _ in range(rng.randint(1, 3)):
        x, y = cx + rng.randint(-6, 6), cy + rng.randint(-6, 6)
        d.ellipse([x - 1, y - 1, x + 1, y + 1], fill=(OOZE_L[0], OOZE_L[1], OOZE_L[2], 210))
    return img


def decal_vines(rng):
    img = new_tile()
    d = ImageDraw.Draw(img)
    for _ in range(rng.randint(2, 3)):
        x, y = rng.randrange(SIZE), rng.randrange(SIZE)
        pts = random_walk(rng, x, y, rng.randint(6, 9), 2)
        d.line(pts, fill=(VINE_D[0], VINE_D[1], VINE_D[2], 235), width=2)
        d.line(pts, fill=(VINE[0], VINE[1], VINE[2], 220), width=1)
        # 叶簇：沿藤蔓点缀成片叶子
        for (px, py) in pts:
            for _ in range(rng.randint(1, 2)):
                lx = max(0, min(SIZE - 2, px + rng.choice([-2, -1, 1, 2])))
                ly = max(0, min(SIZE - 2, py + rng.choice([-2, -1, 1, 2])))
                d.rectangle([lx, ly, lx + 1, ly + 1],
                            fill=(VINE_L[0], VINE_L[1], VINE_L[2], 235))
    return img


def decal_crack(rng):
    """地板裂缝：深色龟裂纹 + 少量亮边。"""
    img = new_tile()
    d = ImageDraw.Draw(img)
    for _ in range(rng.randint(2, 4)):
        x, y = rng.randrange(SIZE), rng.randrange(SIZE)
        pts = random_walk(rng, x, y, rng.randint(5, 9), 3)
        d.line(pts, fill=(24, 26, 30, 220), width=1)
        # 亮边（裂缝一侧受光）
        d.line([(p[0] + 1, p[1] + 1) for p in pts], fill=(150, 152, 156, 90), width=1)
    return img


def decal_blood(rng):
    """血迹：暗红溅射 + 拖痕。"""
    img = new_tile()
    d = ImageDraw.Draw(img)
    BLOOD = (112, 26, 30)
    BLOOD_D = (70, 14, 18)
    cx, cy = SIZE // 2 + rng.randint(-4, 4), SIZE // 2 + rng.randint(-4, 4)
    for r in range(8, 1, -1):
        rx = rng.randint(r - 1, r + 1)
        ry = rng.randint(r - 1, r + 1)
        col = BLOOD_D if r > 4 else BLOOD
        d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=(col[0], col[1], col[2], 225))
    # 拖痕
    for _ in range(rng.randint(2, 3)):
        sx, sy = cx, cy
        pts = random_walk(rng, sx, sy, rng.randint(3, 5), 3)
        d.line(pts, fill=(BLOOD_D[0], BLOOD_D[1], BLOOD_D[2], 190), width=1)
    # 溅点
    for _ in range(rng.randint(4, 8)):
        x, y = rng.randrange(SIZE), rng.randrange(SIZE)
        d.point((x, y), fill=(BLOOD[0], BLOOD[1], BLOOD[2], 200))
    return img


def decal_rust(rng):
    """锈迹：橙褐锈斑 + 起皮颗粒。"""
    img = new_tile()
    d = ImageDraw.Draw(img)
    for _ in range(rng.randint(3, 5)):
        cx, cy = rng.randrange(SIZE), rng.randrange(SIZE)
        r = rng.randint(3, 7)
        for k in range(r, 0, -2):
            c = RUST_D if k > r // 2 else RUST
            d.ellipse([cx - k, cy - k, cx + k, cy + k], fill=(c[0], c[1], c[2], 170))
    for _ in range(rng.randint(10, 18)):
        x, y = rng.randrange(SIZE), rng.randrange(SIZE)
        d.point((x, y), fill=(RUST_L[0], RUST_L[1], RUST_L[2], 150))
    return img


def decal_paper(rng):
    """碎纸片：浅色纸屑 + 印刷线。"""
    img = new_tile()
    d = ImageDraw.Draw(img)
    PAPER = (188, 182, 164)
    PAPER_D = (140, 134, 118)
    for _ in range(rng.randint(2, 4)):
        x = rng.randint(2, SIZE - 8)
        y = rng.randint(2, SIZE - 8)
        w, h = rng.randint(4, 8), rng.randint(3, 6)
        tilt = rng.randint(-1, 1)
        d.polygon([(x, y), (x + w, y + tilt), (x + w + tilt, y + h),
                   (x + tilt, y + h)], fill=(*PAPER, 235))
        # 印刷线
        for k in range(1, h - 1):
            d.line([x + 1, y + k, x + w - 1, y + k + tilt], fill=(*PAPER_D, 200))
    return img


# ---------------------------------------------------------------- 墙壁（变体）
def wall_graffiti(rng):
    """涂鸦墙：混凝土 + 褪色喷漆字迹。"""
    img = wall_concrete(rng)
    d = ImageDraw.Draw(img)
    tags = [(214, 92, 62), (86, 178, 210), (226, 196, 84)]
    col = rng.choice(tags)
    # 喷漆涂鸦：几条折线 + 圆点
    for _ in range(rng.randint(2, 3)):
        pts = random_walk(rng, rng.randrange(4, SIZE - 4), rng.randrange(6, SIZE - 6),
                          rng.randint(4, 6), 4)
        d.line(pts, fill=(*col, 150), width=2)
    d.ellipse([rng.randint(3, 20), rng.randint(3, 20),
               rng.randint(3, 20) + 5, rng.randint(3, 20) + 5], fill=(*col, 120))
    speckle(img, rng, [(*col, 110)], 8)
    outline(img, (48, 52, 58), width=1)
    return img


# ---------------------------------------------------------------- 物件（Objects）
def obj_barrel(rng):
    img = new_tile()
    d = ImageDraw.Draw(img)
    # 落地阴影
    d.ellipse([7, SIZE - 8, SIZE - 6, SIZE - 2], fill=(SHADOW[0], SHADOW[1], SHADOW[2], 120))
    # 桶身
    x0, x1 = 8, SIZE - 8
    d.rectangle([x0, 5, x1, SIZE - 6], fill=RUST_D)
    d.rectangle([x0, 5, x1, SIZE - 6], outline=RUST, width=1)
    # 顶盖
    d.ellipse([x0, 3, x1, 11], fill=shift(RUST, 24))
    d.ellipse([x0, 3, x1, 11], outline=RUST_D)
    # 危险条纹（黄黑斜纹）
    for i in range(x0, x1, 4):
        d.polygon([(i, 15), (i + 2, 15), (i + 2, 23), (i, 23)], fill=WARN_Y)
        d.polygon([(i + 2, 15), (i + 4, 15), (i + 4, 23), (i + 2, 23)], fill=WARN_K)
    d.rectangle([x0, 15, x1, 23], outline=WARN_K, width=1)
    # 辐射标记
    cx, cy = SIZE // 2, 27
    d.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill=RAD_GREEN)
    d.ellipse([cx - 1, cy - 1, cx + 1, cy + 1], fill=WARN_K)
    speckle(img, rng, [(0, 0, 0, 60), RUST_L], 10)
    return img


def obj_terminal(rng):
    img = new_tile()
    d = ImageDraw.Draw(img)
    d.ellipse([6, SIZE - 8, SIZE - 5, SIZE - 2], fill=(SHADOW[0], SHADOW[1], SHADOW[2], 110))
    # 机身
    d.rectangle([5, 5, SIZE - 6, SIZE - 6], fill=METAL_D)
    d.rectangle([5, 5, SIZE - 6, SIZE - 6], outline=METAL, width=1)
    # 屏幕（暗绿色残光）
    d.rectangle([8, 8, SIZE - 9, 19], fill=(18, 40, 30))
    d.rectangle([8, 8, SIZE - 9, 19], outline=(60, 120, 90), width=1)
    for _ in range(rng.randint(2, 4)):
        yy = rng.randint(10, 17)
        d.line([9, yy, SIZE - 10, yy], fill=(70, 170, 110, 200))
    # 按键
    for i in range(4):
        bx = 9 + i * 5
        d.rectangle([bx, 23, bx + 3, 26], fill=(rng.choice([RUST, METAL_L, WARN_Y])))
    speckle(img, rng, [(0, 0, 0, 70), METAL_L], 8)
    return img


def obj_vent(rng):
    """通风管：格栅 + 铆钉边框。"""
    img = new_tile()
    d = ImageDraw.Draw(img)
    d.ellipse([6, SIZE - 8, SIZE - 5, SIZE - 2], fill=(SHADOW[0], SHADOW[1], SHADOW[2], 110))
    d.rectangle([4, 4, SIZE - 5, SIZE - 5], fill=METAL_D)
    d.rectangle([4, 4, SIZE - 5, SIZE - 5], outline=METAL, width=1)
    # 斜格栅
    for i in range(-SIZE, SIZE, 5):
        d.line([i, 5, i + SIZE, SIZE - 6], fill=(30, 34, 40), width=2)
    d.rectangle([4, 4, SIZE - 5, SIZE - 5], outline=METAL_L, width=1)
    for (rx, ry) in [(6, 6), (SIZE - 7, 6), (6, SIZE - 7), (SIZE - 7, SIZE - 7)]:
        d.point((rx, ry), fill=METAL_L)
    speckle(img, rng, [(0, 0, 0, 70), RUST_D], 8)
    return img


def obj_lamp(rng):
    """应急灯：金属灯罩 + 暖色灯面（发光/闪烁由引擎叠加）。"""
    img = new_tile()
    d = ImageDraw.Draw(img)
    d.ellipse([7, SIZE - 8, SIZE - 6, SIZE - 2], fill=(SHADOW[0], SHADOW[1], SHADOW[2], 110))
    # 墙面支架
    d.rectangle([14, 2, 18, 9], fill=METAL_D)
    d.point((15, 4), fill=METAL_L); d.point((17, 6), fill=METAL_L)
    # 梯形灯罩
    d.polygon([(8, 9), (24, 9), (21, 21), (11, 21)], fill=METAL)
    d.polygon([(8, 9), (24, 9), (23, 12), (9, 12)], fill=METAL_L)
    d.polygon([(10, 13), (22, 13), (20, 20), (12, 20)], fill=(126, 66, 40))
    # 灯面（暖光）
    d.rectangle([12, 15, 20, 20], fill=(232, 138, 62))
    d.rectangle([13, 16, 19, 19], fill=(255, 206, 124))
    # 警示贴
    d.point((9, 10), fill=WARN_Y); d.point((22, 10), fill=WARN_Y)
    speckle(img, rng, [(0, 0, 0, 70), METAL_L], 6)
    return img


# ---------------------------------------------------------------- 门
def door_security(rng):
    img = new_tile()
    noise_fill(img, DOOR, 8, rng)
    d = ImageDraw.Draw(img)
    # 中缝
    d.line([SIZE // 2 - 1, 2, SIZE // 2 - 1, SIZE - 3], fill=DOOR_D, width=2)
    # 警示斜条（上下缘）
    for i in range(0, SIZE, 6):
        d.polygon([(i, 2), (i + 3, 2), (i + 3, 6), (i, 6)], fill=WARN_Y)
        d.polygon([(i, SIZE - 7), (i + 3, SIZE - 7), (i + 3, SIZE - 3), (i, SIZE - 3)], fill=WARN_Y)
    # 键盘
    d.rectangle([SIZE // 2 + 3, SIZE // 2 - 4, SIZE - 6, SIZE // 2 + 5], fill=METAL_D)
    for r in range(2):
        for c in range(2):
            d.rectangle([SIZE // 2 + 5 + c * 6, SIZE // 2 - 2 + r * 4,
                         SIZE // 2 + 8 + c * 6, SIZE // 2 + 1 + r * 4], fill=RAD_GREEN)
    speckle(img, rng, [DOOR_D, shift(DOOR, 26)], 20)
    bevel(img, shift(DOOR, 26), DOOR_D, w=2)
    outline(img, (48, 58, 64), width=1)
    return img


def door_pipe(rng):
    img = new_tile()
    noise_fill(img, METAL_D, 12, rng)
    d = ImageDraw.Draw(img)
    cx, cy = SIZE // 2, SIZE // 2
    r = SIZE // 2 - 3
    # 舱门圆盘
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=RUST_D)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=RUST, width=2)
    d.ellipse([cx - r + 3, cy - r + 3, cx + r - 3, cy + r - 3], outline=shift(RUST, -30))
    # 螺栓
    import math
    for k in range(6):
        a = k * math.tau / 6
        bx = int(cx + math.cos(a) * (r - 1))
        by = int(cy + math.sin(a) * (r - 1))
        d.ellipse([bx - 1, by - 1, bx + 1, by + 1], fill=METAL_L)
    # 十字转轮
    d.line([cx - 6, cy, cx + 6, cy], fill=METAL_L, width=2)
    d.line([cx, cy - 6, cx, cy + 6], fill=METAL_L, width=2)
    d.ellipse([cx - 2, cy - 2, cx + 2, cy + 2], fill=METAL)
    speckle(img, rng, [RUST_L, METAL_D], 18)
    return img


# ---------------------------------------------------------------- 图块清单
# (key, 中文名, 图层, 生成函数, 额外元数据)
# extra 可含 emissive：{color, mode(pulse|flicker), pulse_hz, alpha} → 引擎叠加发光/闪烁
TILES = [
    # --- 地板 Ground ---
    ("floor_concrete", "混凝土裂缝", "ground", floor_concrete, None),
    ("floor_metal", "锈蚀金属板", "ground", floor_metal, None),
    ("floor_sand", "辐射沙地", "ground", floor_sand, None),
    ("floor_pipes", "管道网", "ground", floor_pipes, None),
    # --- 墙壁 Wall ---
    ("wall_concrete", "厚重混凝土", "wall", wall_concrete, None),
    ("wall_rust", "生锈管道墙", "wall", wall_rust, None),
    ("wall_glass", "玻璃碎裂", "wall", wall_glass, None),
    # --- 装饰 Decal ---
    ("decal_ooze", "泄漏废液池", "decal", decal_ooze, None),
    ("decal_vines", "变异藤蔓", "decal", decal_vines, None),
    # --- 物件 Object ---
    ("obj_barrel", "辐射桶(发绿光)", "object", obj_barrel,
     {"emissive": {"color": [96, 214, 120], "mode": "pulse", "pulse_hz": 0.9, "alpha": 88}}),
    ("obj_terminal", "破损终端(闪烁屏)", "object", obj_terminal,
     {"emissive": {"color": [90, 220, 140], "mode": "flicker", "pulse_hz": 5.5, "alpha": 96}}),
    # --- 门 Door ---
    ("door_security", "安全门", "door", door_security, None),
    ("door_pipe", "管道舱门", "door", door_pipe, None),
    # --- 地板装饰 Decal（新增）---
    ("decal_crack", "地板裂缝", "decal", decal_crack, None),
    ("decal_blood", "血迹", "decal", decal_blood, None),
    ("decal_rust", "锈迹", "decal", decal_rust, None),
    ("decal_paper", "碎纸片", "decal", decal_paper, None),
    # --- 物件 Object（新增）---
    ("obj_vent", "通风管", "object", obj_vent, None),
    ("obj_lamp", "应急灯", "object", obj_lamp,
     {"emissive": {"color": [240, 120, 60], "mode": "flicker", "pulse_hz": 7.0, "alpha": 78}}),
    # --- 墙壁变体 Wall（新增）---
    ("wall_graffiti", "涂鸦墙", "wall", wall_graffiti, None),
    # --- 地形 Ground（新增：核污染水，必须追加到末尾以保持既有图块 id 稳定）---
    ("water_contaminated", "核污染水(发光)", "ground", water_contaminated,
     {"emissive": {"color": [70, 190, 150], "mode": "pulse", "pulse_hz": 0.7, "alpha": 74}}),
]


def generate(size):
    global SIZE
    SIZE = size
    out_dir = os.path.join(OUT_ROOT, str(size))
    os.makedirs(out_dir, exist_ok=True)
    surfaces = {}
    for i, (key, name, layer, fn, _extra) in enumerate(TILES):
        rng = random.Random(stable_seed(key))
        img = fn(rng)
        img.save(os.path.join(out_dir, f"{key}.png"))
        surfaces[key] = img
    # 图集（4 列）
    cols = 4
    rows = (len(TILES) + cols - 1) // cols
    sheet = Image.new("RGBA", (cols * size, rows * size), (0, 0, 0, 0))
    for i, (key, *_rest) in enumerate(TILES):
        cx, cy = (i % cols) * size, (i // cols) * size
        sheet.paste(surfaces[key], (cx, cy))
    sheet.save(os.path.join(OUT_ROOT, f"tiles_{size}.png"))
    # 预览（放大 4x）
    scale = 4
    prev = Image.new("RGBA", (cols * size * scale, rows * size * scale), (24, 28, 34, 255))
    for i, (key, name, layer, _fn, _extra) in enumerate(TILES):
        cx, cy = (i % cols) * size * scale, (i // cols) * size * scale
        big = surfaces[key].resize((size * scale, size * scale), Image.NEAREST)
        prev.alpha_composite(big, (cx, cy))
    prev.save(os.path.join(OUT_ROOT, f"preview_{size}.png"))
    print(f"[Tiles] {size}x{size} 已生成 {len(TILES)} 张 → {out_dir}")
    print(f"[Tiles] 图集: tiles_{size}.png  预览: preview_{size}.png")
    return surfaces


def write_manifest(sizes):
    tiles = []
    for i, entry in enumerate(TILES):
        key, name, layer, _fn = entry[0], entry[1], entry[2], entry[3]
        extra = entry[4] if len(entry) > 4 else None
        d = {
            "id": i + 1,
            "key": key,
            "name": name,
            "layer": layer,
            "solid": layer == "wall",
            "file": f"{key}.png",
        }
        if extra:
            d.update(extra)
        tiles.append(d)
    manifest = {
        "_comment": "贴图清单（由 tools/generate_tiles.py 生成）。id 供 Tilemap 数据引用；layer 对应分层渲染；emissive 供引擎叠加发光/闪烁。",
        "tile_size": sizes,
        "layers": ["ground", "decal", "object"],
        "tiles": tiles,
    }
    path = os.path.join(DATA_DIR, "tiles.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print(f"[Tiles] 清单已写入: {path}（{len(tiles)} 项）")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size", type=int, default=0, help="只生成指定尺寸(32/64)；缺省生成 32 与 64")
    args = ap.parse_args()
    sizes = [args.size] if args.size else [32, 64]
    for s in sizes:
        generate(s)
    write_manifest(sizes)


if __name__ == "__main__":
    main()
