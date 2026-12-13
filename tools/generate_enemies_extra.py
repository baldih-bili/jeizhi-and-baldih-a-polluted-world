"""生成新增特殊怪物的 32×32 像素贴图（v7.19）。

为什么不直接改 `generate_sprites.py`：那个脚本一次性重排**所有**角色贴图，
在中间插一段新角色会让它后面每一张图的随机噪点顺序整体改变（历史坑：
`generate_audio.py` 的模块级连续 RNG 也踩过同样的坑）。所以新怪物单独一个脚本，
只写 `assets/sprites/{32,64}/<key>_<anim>_<i>.png`，并把 sprites 段回写到
`data/sprites.json`，其它角色一像素都不动。

画法沿用 `generate_sprites.py` 的基元与调色风格（黑描边 + 顶亮底暗 + 明暗噪点），
直接 import 它的 `new/finish/R/E/P`，观感与现有变异体一致。

约定：所有帧朝上（北）绘制，运行时按朝向旋转；静态哨塔 `rotate=False`。

用法：
    python tools/generate_enemies_extra.py
"""

import json
import os
import random
import sys
from collections import OrderedDict

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import generate_sprites as G          # noqa: E402  复用基元 / 描边 / 噪点

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "sprites")
SPRITES_JSON = os.path.join(ROOT, "data", "sprites.json")
SIZES = (32, 64)
SRC = 32

new, finish, R, E, P = G.new, G.finish, G.R, G.E, G.P
OUTLINE = G.OUTLINE
METAL_D, METAL_L = G.METAL_D, G.METAL_L

# ------------------------------------------------------------------ 调色板
# 锈蚀猎犬：锈红毛皮 + 裸露金属肋骨 + 冷青眼
HOUND = (156, 92, 54)
HOUND_D = (104, 56, 32)
HOUND_L = (204, 138, 92)
HOUND_EYE = (128, 244, 255)

# 淤渣巨兽：褐绿淤渣 + 琥珀脓包 + 锈铁管
BEHEM = (92, 100, 60)
BEHEM_D = (56, 62, 36)
BEHEM_L = (146, 158, 96)
BEHEM_AMBER = (255, 196, 84)
BEHEM_OOZE = (150, 176, 92)

# 熔渣哨塔：暗铁 + 熔渣橙 + 警示黄
SENTRY = (118, 112, 102)
SENTRY_D = (66, 62, 56)
SENTRY_L = (170, 164, 150)
MOLTEN = (255, 214, 110)
MOLTEN_D = (255, 118, 40)
WARN = G.WARN

# 电弧幽体：暗紫罩袍 + 电弧青白
WRAITH = (76, 66, 108)
WRAITH_D = (44, 38, 68)
WRAITH_L = (128, 114, 166)
ARC = (150, 236, 255)
ARC_HOT = (228, 250, 255)


# ------------------------------------------------------------------ 锈蚀猎犬
def hound_frame(rng, leg=0, attack=False):
    """四足猎犬：锈毛 + 外露金属肋骨 + 金属尾鞭。"""
    img = new()
    d = G.ImageDraw.Draw(img)
    # 四条腿（对角步态）
    for i, (lx, ly) in enumerate([(9, 19), (21, 19), (10, 25), (20, 25)]):
        k = 1 if (i % 2 == leg % 2) else -1
        R(d, (lx, ly - k, lx + 3, ly + 5 - k), HOUND_D)
        R(d, (lx, ly + 3 - k, lx + 3, ly + 5 - k), METAL_D)   # 金属脚爪
    # 躯干
    E(d, (10, 8, 22, 28), HOUND)
    R(d, (11, 12, 21, 25), HOUND)
    R(d, (15, 8, 17, 26), HOUND_L)                            # 背脊高光
    # 外露肋骨（三根，横跨躯干）
    for i, yy in enumerate((13, 16, 19)):
        R(d, (11, yy, 21, yy + 1), METAL_D)
        P(d, 11, yy, METAL_L)
        P(d, 21, yy, METAL_L)
    # 金属尾鞭
    d.line([(16, 27), (20, 30), (24, 31)], fill=METAL_D, width=2)
    P(d, 24, 31, METAL_L)
    # 头
    E(d, (10, 3, 22, 14), HOUND)
    E(d, (11, 4, 21, 13), HOUND_L)
    d.polygon([(11, 5), (8, 1), (15, 4)], fill=HOUND_D)       # 左耳
    d.polygon([(21, 5), (24, 1), (17, 4)], fill=HOUND_D)      # 右耳
    # 吻部护板（金属窄条，不能盖住整张脸，否则读成「头盔」）
    E(d, (13, 2, 19, 7), HOUND_D)
    R(d, (14, 1, 18, 3), METAL_D)
    P(d, 15, 1, METAL_L); P(d, 17, 1, METAL_L)
    # 冷青眼（2×2，32px 下也认得出）
    R(d, (12, 6, 14, 8), HOUND_EYE)
    R(d, (18, 6, 20, 8), HOUND_EYE)
    P(d, 13, 7, (255, 255, 255)); P(d, 19, 7, (255, 255, 255))
    # 獠牙 / 攻击张口
    if attack:
        R(d, (13, 1, 15, 4), G.FANG); R(d, (17, 1, 19, 4), G.FANG)
        P(d, 12, 2, G.FANG); P(d, 20, 2, G.FANG)
    else:
        P(d, 15, 2, G.FANG); P(d, 17, 2, G.FANG)
    # 锈斑
    P(d, 12, 18, HOUND_D); P(d, 19, 22, HOUND_D); P(d, 13, 24, G.BLOOD)
    return finish(img, rng, 13)


def sprite_hound(rng):
    return OrderedDict([
        ("idle", [hound_frame(rng, leg=0), hound_frame(rng, leg=1)]),
        ("walk", [hound_frame(rng, leg=i) for i in range(4)]),
        ("attack", [hound_frame(rng, leg=0, attack=True),
                    hound_frame(rng, leg=2, attack=True)]),
    ])


# ------------------------------------------------------------------ 淤渣巨兽
def behemoth_frame(rng, leg=0, attack=False):
    """人形巨兽：臃肿躯干 + 腹内淤渣囊 + 双巨臂，体型占满格子。"""
    img = new()
    d = G.ImageDraw.Draw(img)
    k = 1 if leg % 2 == 0 else -1
    # 短粗双腿
    R(d, (10, 22 + k, 14, 31 + k), BEHEM_D)
    R(d, (18, 22 - k, 22, 31 - k), BEHEM_D)
    R(d, (10, 29 + k, 14, 31 + k), METAL_D)
    R(d, (18, 29 - k, 22, 31 - k), METAL_D)
    # 臃肿躯干
    E(d, (8, 7, 24, 25), BEHEM)
    R(d, (9, 10, 23, 23), BEHEM)
    R(d, (11, 8, 21, 10), BEHEM_L)                            # 肩部高光
    # 腹内淤渣囊（半透明脓包）
    E(d, (12, 14, 20, 23), BEHEM_D)
    E(d, (13, 15, 19, 22), BEHEM_OOZE)
    P(d, 15, 17, BEHEM_AMBER); P(d, 18, 20, BEHEM_AMBER)
    # 双巨臂（攻击时抬高）
    ay = 0 if attack else 3
    R(d, (4, 8 + ay, 9, 21), BEHEM_D)
    R(d, (5, 9 + ay, 8, 20), BEHEM)
    R(d, (4, 10 + ay, 4, 19), BEHEM_L)                         # 外侧亮边
    R(d, (9, 8 + ay, 9, 21), G.OUTLINE)                        # 与躯干分隔
    E(d, (3, 4 + ay, 10, 11 + ay), BEHEM)                      # 左拳
    R(d, (23, 8 + ay, 28, 21), BEHEM_D)
    R(d, (24, 9 + ay, 27, 20), BEHEM)
    R(d, (27, 10 + ay, 27, 19), BEHEM_L)
    R(d, (22, 8 + ay, 22, 21), G.OUTLINE)
    E(d, (22, 4 + ay, 29, 11 + ay), BEHEM)                     # 右拳
    # 拳上锈铁护具
    R(d, (4, 5 + ay, 9, 6 + ay), METAL_D)
    R(d, (23, 5 + ay, 28, 6 + ay), METAL_D)
    # 肩背锈铁管
    R(d, (9, 6, 12, 9), METAL_D)
    R(d, (20, 6, 23, 9), METAL_D)
    P(d, 10, 7, METAL_L); P(d, 22, 7, METAL_L)
    # 陷在肩膀里的小头
    E(d, (12, 2, 20, 11), BEHEM)
    E(d, (13, 3, 19, 10), BEHEM_L)
    P(d, 14, 6, BEHEM_AMBER); P(d, 15, 6, BEHEM_AMBER)
    P(d, 17, 6, BEHEM_AMBER); P(d, 18, 6, BEHEM_AMBER)
    # 淤渣滴落（攻击时更多）
    drips = [(10, 25), (21, 24), (7, 20), (26, 19)] if attack else [(10, 25), (21, 24)]
    for (dx, dy) in drips:
        P(d, dx, dy, BEHEM_OOZE)
    P(d, 14, 12, G.BLOOD)
    return finish(img, rng, 13)


def sprite_behemoth_extra(rng):
    return OrderedDict([
        ("idle", [behemoth_frame(rng, leg=0), behemoth_frame(rng, leg=1)]),
        ("walk", [behemoth_frame(rng, leg=i) for i in range(4)]),
        ("attack", [behemoth_frame(rng, leg=0, attack=True),
                    behemoth_frame(rng, leg=1, attack=True)]),
    ])


# ------------------------------------------------------------------ 熔渣哨塔
def sentry_frame(rng, open_amt=0):
    """固定炮塔：三脚支架 + 熔渣喷口，静止不动（rotate=False）。"""
    img = new()
    d = G.ImageDraw.Draw(img)
    # 三脚支架
    for (bx, by) in ((7, 31), (16, 31), (25, 31)):
        d.line([(16, 20), (bx, by)], fill=SENTRY_D, width=3)
        d.line([(16, 20), (bx, by)], fill=SENTRY, width=2)
        R(d, (bx - 2, by - 1, bx + 2, by), METAL_L)            # 脚垫
    # 冷却散热片（左右各三片）
    for i in range(3):
        yy = 9 + i * 4
        R(d, (4, yy, 9, yy + 3), SENTRY_D)
        R(d, (23, yy, 28, yy + 3), SENTRY_D)
        R(d, (4, yy, 9, yy + 1), SENTRY_L)
        R(d, (23, yy, 28, yy + 1), SENTRY_L)
    # 主体转鼓
    E(d, (10, 8, 22, 22), SENTRY)
    R(d, (11, 10, 21, 20), SENTRY)
    R(d, (11, 12, 21, 13), SENTRY_D)                           # 分带
    R(d, (11, 17, 21, 18), SENTRY_D)
    E(d, (12, 11, 20, 19), SENTRY_L)
    # 警示条纹
    R(d, (11, 21, 21, 23), WARN)
    for x in range(12, 21, 4):
        R(d, (x, 21, x + 1, 23), G.OUTLINE)
    # 熔渣喷口
    E(d, (11, 2, 21, 12), SENTRY_D)
    if open_amt <= 0:
        E(d, (13, 4, 19, 10), MOLTEN_D)
        E(d, (14, 5, 18, 9), MOLTEN)
        P(d, 16, 6, ARC_HOT)
    else:
        E(d, (12, 1, 20, 11), MOLTEN_D)
        E(d, (13, 2, 19, 10), MOLTEN)
        E(d, (14, 3, 18, 9), ARC_HOT)
        # 喷出的熔渣（朝上）
        for (fx, fy) in ((14, 0), (16, 0), (18, 1), (15, 1)):
            P(d, fx, fy, MOLTEN)
    # 侧面警示灯
    P(d, 8, 14, MOLTEN); P(d, 24, 14, MOLTEN)
    # 锈斑
    P(d, 12, 16, SENTRY_D); P(d, 19, 15, SENTRY_D); P(d, 16, 20, G.BLOOD)
    return finish(img, rng, 12)


def sprite_sentry(rng):
    return OrderedDict([
        ("idle", [sentry_frame(rng, 0), sentry_frame(rng, 0)]),
        ("attack", [sentry_frame(rng, 1), sentry_frame(rng, 0)]),
    ])


# ------------------------------------------------------------------ 电弧幽体
def wraith_frame(rng, drift=0, attack=False):
    """飘浮幽体：破罩袍 + 兜帽 + 电弧，脚下是雾尾而非腿（旋转跟随朝向）。"""
    img = new()
    d = G.ImageDraw.Draw(img)
    cx = 16 + drift
    # 雾尾（下摆撕裂）
    for i, (x0, y0, x1, y1) in enumerate([
            (9, 24, 7, 31), (12, 25, 11, 31), (16, 25, 16, 31),
            (20, 25, 21, 31), (23, 24, 25, 30)]):
        d.line([(x0 + drift, y0), (x1 + drift, y1)], fill=WRAITH_D, width=2)
    # 罩袍主体（上窄下宽）
    d.polygon([(cx - 5, 8), (cx + 5, 8), (cx + 9, 26), (cx - 9, 26)], fill=WRAITH)
    d.polygon([(cx - 3, 10), (cx + 3, 10), (cx + 6, 24), (cx - 6, 24)], fill=WRAITH_L)
    # 兜帽
    d.polygon([(cx - 5, 9), (cx, 2), (cx + 5, 9)], fill=WRAITH_D)
    E(d, (cx - 4, 4, cx + 4, 12), WRAITH)
    E(d, (cx - 3, 6, cx + 3, 11), (26, 22, 40))                # 帽内阴影
    # 青白双眼
    P(d, cx - 2, 8, ARC_HOT); P(d, cx - 1, 8, ARC_HOT)
    P(d, cx + 1, 8, ARC_HOT); P(d, cx + 2, 8, ARC_HOT)
    # 胸口能量核
    E(d, (cx - 2, 15, cx + 2, 19), ARC)
    P(d, cx, 17, ARC_HOT)
    # 袖口 + 爪
    R(d, (cx - 9, 13, cx - 6, 20), WRAITH)
    R(d, (cx + 6, 13, cx + 9, 20), WRAITH)
    if attack:
        d.line([(cx - 8, 13), (cx - 11, 9)], fill=ARC, width=1)
        d.line([(cx + 8, 13), (cx + 11, 9)], fill=ARC, width=1)
        P(d, cx - 11, 8, ARC_HOT); P(d, cx + 11, 8, ARC_HOT)
    # 电弧（左右各一道锯齿）
    for s in (-1, 1):
        pts = [(cx + s * 6, 11), (cx + s * 9, 14), (cx + s * 7, 17), (cx + s * 10, 20)]
        for i in range(len(pts) - 1):
            d.line([pts[i], pts[i + 1]], fill=ARC, width=1)
    P(d, cx - 10, 21, ARC); P(d, cx + 10, 21, ARC)
    if attack:
        P(d, cx + 7, 24, ARC_HOT)
    return finish(img, rng, 11)


def sprite_wraith(rng):
    return OrderedDict([
        ("idle", [wraith_frame(rng, 0), wraith_frame(rng, 1)]),
        ("walk", [wraith_frame(rng, d) for d in (0, 1, 2, 1)]),
        ("attack", [wraith_frame(rng, 0, True), wraith_frame(rng, 1, True)]),
    ])


# ------------------------------------------------------------------ 注册表
SPRITES = OrderedDict([
    ("rust_hound",      (sprite_hound,           {"idle": (3, 2), "walk": (12, 4), "attack": (14, 2)}, True)),
    ("sludge_behemoth", (sprite_behemoth_extra,  {"idle": (3, 2), "walk": (8, 4),  "attack": (11, 2)}, True)),
    ("slag_sentry",     (sprite_sentry,          {"idle": (4, 2), "attack": (9, 2)},                  False)),
    ("arc_wraith",      (sprite_wraith,          {"idle": (5, 2), "walk": (11, 4), "attack": (13, 2)}, True)),
])


def main():
    with open(SPRITES_JSON, encoding="utf-8") as f:
        cfg = json.load(f)
    sprites = cfg.setdefault("sprites", {})
    made = []
    for key, (builder, anim_fps, rotate) in SPRITES.items():
        rng = random.Random(G.stable_seed("extra_" + key))
        anims = builder(rng)
        for size in SIZES:
            folder = os.path.join(OUT, str(size))
            os.makedirs(folder, exist_ok=True)
            for anim, frames in anims.items():
                for i, img in enumerate(frames):
                    out = img if size == SRC else img.resize((size, size), Image.NEAREST)
                    path = os.path.join(folder, f"{key}_{anim}_{i}.png")
                    out.save(path)
                    made.append(os.path.relpath(path, ROOT))
        entry = {"rotate": rotate, "anims": {}}
        for anim, frames in anims.items():
            fps, count = anim_fps.get(anim, (8, len(frames)))
            entry["anims"][anim] = {"frames": len(frames), "fps": fps}
            if len(frames) != count:
                print(f"  [警告] {key}.{anim} 帧数 {len(frames)} 与清单 {count} 不一致")
        sprites[key] = entry
        total = sum(len(f) for f in anims.values())
        print(f"  {key:16s} 动画 {len(anims)} 段 共 {total} 帧  rotate={rotate}")
    with open(SPRITES_JSON, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(f"[特殊怪物贴图] 生成 {len(made)} 张，并更新 data/sprites.json")
    # 预览图（4× 放大，每种怪物一段动画一行）
    pad = 4
    rows = []
    for key, (builder, _a, _r) in SPRITES.items():
        rng = random.Random(G.stable_seed("extra_" + key))
        cells = []
        for frames in builder(rng).values():
            cells.extend(frames)
        rows.append((key, cells))
    maxc = max(len(c) for _, c in rows)
    sheet = Image.new("RGBA", (maxc * (SRC + pad), len(rows) * (SRC + pad)), (18, 20, 24, 255))
    for r, (_key, cells) in enumerate(rows):
        for c, img in enumerate(cells):
            sheet.paste(img, (c * (SRC + pad) + 2, r * (SRC + pad) + 2), img)
    sheet = sheet.resize((sheet.width * 4, sheet.height * 4), Image.NEAREST)
    preview = os.path.join(OUT, "preview_special_enemies.png")
    sheet.save(preview)
    print("[特殊怪物贴图] 预览 →", os.path.relpath(preview, ROOT))


if __name__ == "__main__":
    main()
