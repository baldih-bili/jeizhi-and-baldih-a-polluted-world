"""程序化生成 **物品 / 机关 / NPC** 贴图（Pillow，像素风）。

与 tools/generate_sprites.py（角色/怪物）互补：
  - 物品：按 items.json 的 id 与 category 生成 32×32 图标；
  - 机关：阀门 / 电路箱 / 密码盘（32×32）；
  - NPC：9 名角色立绘（32×48，站立姿态、按角色身份绘制特征）。
输出：assets/sprites/props/<name>.png
用法：python tools/generate_props.py
"""

import json
import os
from PIL import Image, ImageDraw

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(BASE, "assets", "sprites", "props")
DATA_DIR = os.path.join(BASE, "data")

ITEM = 32
NPC_W, NPC_H = 32, 48

OUTLINE = (12, 14, 18)
SKIN = (226, 182, 146)
SKIN_D = (176, 132, 100)
LEG = (52, 56, 66)


def new(w, h):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    return img, ImageDraw.Draw(img)


def outline(img, color=OUTLINE):
    """给不透明区域加 1px 描边（像素风立体感）。"""
    w, h = img.size
    px = img.load()
    src = img.copy().load()
    for y in range(h):
        for x in range(w):
            if src[x, y][3] > 0:
                continue
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = x + dx, y + dy
                if 0 <= nx < w and 0 <= ny < h and src[nx, ny][3] > 128:
                    px[x, y] = color + (255,)
                    break


def r(d, box, col):
    d.rectangle(box, fill=tuple(col) + (255,))


def save(name, img):
    img.save(os.path.join(OUT_DIR, name + ".png"))


# ---------------------------------------------------------------------- 物品
def item_ammo():
    img, d = new(ITEM, ITEM)
    r(d, (10, 6, 21, 26), (58, 62, 72))
    r(d, (12, 9, 19, 14), (255, 210, 90))
    r(d, (12, 9, 19, 10), (255, 240, 175))
    for i in range(3):
        r(d, (11, 18 + i * 3, 20, 19 + i * 3), (150, 156, 168))
    outline(img)
    return img


def item_radaway():
    img, d = new(ITEM, ITEM)
    r(d, (11, 5, 21, 10), (198, 206, 216))
    r(d, (11, 5, 15, 10), (232, 238, 244))
    r(d, (12, 10, 20, 26), (232, 238, 244))
    r(d, (13, 14, 19, 25), (120, 220, 140))
    r(d, (14, 26, 18, 29), (190, 200, 210))
    r(d, (15, 29, 17, 31), (220, 230, 240))
    outline(img)
    return img


def item_medkit():
    img, d = new(ITEM, ITEM)
    r(d, (6, 11, 26, 26), (238, 240, 244))
    r(d, (6, 22, 26, 26), (206, 210, 216))
    r(d, (13, 8, 19, 12), (198, 202, 210))
    r(d, (14, 14, 18, 24), (230, 90, 90))
    r(d, (10, 17, 22, 21), (230, 90, 90))
    outline(img)
    return img


def item_scrap():
    img, d = new(ITEM, ITEM)
    d.polygon([(4, 21), (10, 9), (21, 6), (28, 15), (22, 26), (9, 26)], fill=(140, 146, 158, 255))
    d.polygon([(9, 20), (13, 12), (20, 11), (25, 17), (20, 22), (12, 22)], fill=(96, 102, 114, 255))
    for (px, py) in ((10, 11), (25, 14), (15, 24)):
        d.ellipse((px - 2, py - 2, px + 2, py + 2), fill=(206, 212, 222, 255))
    outline(img)
    return img


def item_keycard(col):
    img, d = new(ITEM, ITEM)
    r(d, (5, 9, 27, 24), (226, 230, 238))
    r(d, (5, 11, 27, 15), col)
    r(d, (8, 17, 18, 21), (176, 182, 194))
    r(d, (19, 17, 25, 22), (120, 126, 138))
    outline(img)
    return img


def item_log():
    img, d = new(ITEM, ITEM)
    r(d, (6, 8, 26, 25), (44, 48, 58))
    r(d, (9, 11, 23, 21), (96, 220, 200))
    for i in range(3):
        r(d, (10, 13 + i * 3, 21, 14 + i * 3), (18, 30, 34))
    outline(img)
    return img


def item_mod(kind, col):
    img, d = new(ITEM, ITEM)
    if kind == "core":
        d.polygon([(16, 5), (26, 11), (26, 21), (16, 27), (6, 21), (6, 11)], fill=col + (255,))
        d.polygon([(16, 10), (22, 13), (22, 19), (16, 22), (10, 19), (10, 13)],
                  fill=(255, 240, 200, 255))
        d.ellipse((13, 13, 19, 19), fill=col + (255,))
    elif kind == "barrel":
        r(d, (13, 4, 19, 28), (150, 158, 170))
        r(d, (14, 6, 16, 26), (206, 214, 226))
    elif kind == "sight":
        r(d, (7, 11, 25, 21), (44, 48, 58))
        d.ellipse((9, 12, 18, 21), fill=col + (255,))
        d.ellipse((12, 15, 15, 18), fill=(20, 22, 28, 255))
        r(d, (20, 13, 26, 19), (90, 96, 108))
    elif kind == "grip":
        r(d, (12, 8, 20, 24), (190, 160, 120))
        for i in range(4):
            r(d, (12, 11 + i * 3, 20, 12 + i * 3), (140, 114, 84))
    else:
        d.polygon([(16, 4), (27, 16), (16, 28), (5, 16)], fill=col + (255,))
        d.polygon([(16, 10), (22, 16), (16, 22), (10, 16)], fill=(255, 255, 255, 255))
    outline(img)
    return img


def item_generic(col):
    img, d = new(ITEM, ITEM)
    r(d, (8, 8, 24, 24), col)
    r(d, (11, 11, 17, 17), (255, 255, 255))
    outline(img)
    return img


def item_weapon(col):
    img, d = new(ITEM, ITEM)
    r(d, (5, 13, 27, 20), (70, 74, 84))
    r(d, (8, 14, 20, 18), col)
    r(d, (12, 20, 18, 27), (52, 56, 64))
    outline(img)
    return img


# ---------------------------------------------------------------------- 机关
def puzzle_valve():
    img, d = new(ITEM, ITEM)
    r(d, (4, 12, 28, 20), (86, 92, 104))
    r(d, (4, 12, 28, 14), (120, 128, 142))
    d.ellipse((6, 6, 26, 26), fill=(196, 74, 62, 255), outline=(236, 116, 96, 255))
    for i in range(6):
        import math
        a = i * math.pi / 3
        d.line((16, 16, 16 + math.cos(a) * 9, 16 + math.sin(a) * 9), fill=(240, 156, 132, 255), width=2)
    d.ellipse((13, 13, 19, 19), fill=(120, 126, 138, 255))
    outline(img)
    return img


def puzzle_circuit():
    img, d = new(ITEM, ITEM)
    r(d, (5, 5, 27, 27), (46, 50, 60))
    for i in range(4):
        col = (120, 235, 140) if i in (0, 2) else (232, 96, 84)
        r(d, (9, 9 + i * 5, 14, 12 + i * 5), col)
    r(d, (17, 9, 24, 27), (240, 220, 120))
    r(d, (20, 11, 21, 25), (60, 64, 76))
    outline(img)
    return img


def puzzle_keypad():
    img, d = new(ITEM, ITEM)
    r(d, (5, 6, 27, 26), (52, 56, 66))
    r(d, (8, 9, 24, 15), (96, 240, 170))
    for row in range(3):
        for col in range(3):
            r(d, (9 + col * 5, 17 + row * 3, 13 + col * 5, 19 + row * 3), (150, 156, 168))
    outline(img)
    return img


# ---------------------------------------------------------------------- NPC
def npc_base(d, body, body_d, legs=LEG):
    r(d, (11, 34, 15, 46), legs)
    r(d, (17, 34, 21, 46), legs)
    r(d, (9, 18, 23, 36), body)
    r(d, (9, 30, 23, 36), body_d)
    r(d, (11, 8, 21, 19), SKIN)
    r(d, (11, 15, 21, 19), SKIN_D)
    r(d, (10, 6, 22, 11), body_d)


def npc_ella():
    img, d = new(NPC_W, NPC_H)
    npc_base(d, (238, 168, 208), (206, 128, 172))
    r(d, (13, 22, 19, 30), (250, 250, 252))
    r(d, (15, 23, 17, 29), (226, 82, 92))
    r(d, (13, 25, 19, 27), (226, 82, 92))
    r(d, (10, 6, 22, 10), (216, 148, 188))
    outline(img)
    return img


def npc_echo7():
    img, d = new(NPC_W, NPC_H)
    r(d, (11, 34, 15, 44), (60, 90, 120))
    r(d, (17, 34, 21, 44), (60, 90, 120))
    r(d, (9, 18, 23, 35), (96, 150, 200))
    r(d, (11, 22, 21, 28), (150, 220, 255))
    r(d, (11, 8, 21, 18), (150, 220, 255))
    r(d, (13, 11, 19, 15), (20, 30, 40))
    d.ellipse((14, 12, 18, 15), fill=(220, 250, 255, 255))
    d.ellipse((14, 5, 18, 9), fill=(150, 220, 255, 255))
    outline(img)
    return img


def npc_lao_chen():
    img, d = new(NPC_W, NPC_H)
    npc_base(d, (200, 176, 124), (166, 142, 96))
    r(d, (9, 5, 23, 11), (240, 200, 90))
    r(d, (19, 24, 27, 27), (150, 156, 168))
    r(d, (25, 21, 28, 29), (110, 116, 128))
    outline(img)
    return img


def npc_victor():
    img, d = new(NPC_W, NPC_H)
    npc_base(d, (188, 108, 108), (150, 78, 78))
    r(d, (9, 20, 23, 27), (96, 102, 116))
    r(d, (9, 6, 23, 12), (96, 102, 116))
    r(d, (11, 12, 21, 15), (255, 96, 84))
    outline(img)
    return img


def npc_rebecca():
    img, d = new(NPC_W, NPC_H)
    npc_base(d, (140, 216, 168), (104, 178, 132))
    r(d, (13, 22, 19, 31), (232, 240, 226))
    d.polygon([(16, 20), (22, 15), (17, 25)], fill=(110, 200, 120, 255))
    r(d, (10, 5, 22, 10), (86, 66, 52))
    outline(img)
    return img


def npc_ghost():
    img, d = new(NPC_W, NPC_H)
    npc_base(d, (110, 112, 140), (84, 86, 110))
    d.polygon([(8, 20), (16, 4), (24, 20), (20, 20), (16, 12), (12, 20)], fill=(70, 72, 96, 255))
    r(d, (11, 11, 21, 17), (30, 32, 46))
    d.ellipse((13, 13, 14, 14), fill=(200, 220, 255, 255))
    d.ellipse((18, 13, 19, 14), fill=(200, 220, 255, 255))
    outline(img)
    return img


def npc_alexei():
    img, d = new(NPC_W, NPC_H)
    npc_base(d, (222, 152, 96), (188, 118, 68))
    r(d, (9, 4, 23, 10), (240, 220, 130))
    r(d, (12, 21, 20, 24), (150, 156, 168))
    r(d, (14, 26, 18, 30), (240, 240, 240))
    outline(img)
    return img


def npc_xiaoman():
    img, d = new(NPC_W, NPC_H)
    npc_base(d, (236, 208, 160), (204, 176, 128))
    r(d, (18, 24, 26, 34), (250, 250, 252))
    r(d, (19, 25, 25, 33), (150, 156, 168))
    r(d, (10, 6, 22, 11), (96, 74, 56))
    outline(img)
    return img


def npc_bishop():
    img, d = new(NPC_W, NPC_H)
    r(d, (10, 20, 22, 36), (200, 204, 216))
    r(d, (10, 32, 22, 36), (170, 174, 188))
    r(d, (11, 9, 21, 20), (222, 226, 234))
    d.polygon([(9, 20), (16, 3), (23, 20)], fill=(200, 204, 216, 255))
    r(d, (12, 12, 20, 16), (30, 34, 44))
    d.ellipse((13, 13, 14, 14), fill=(170, 230, 255, 255))
    d.ellipse((18, 13, 19, 14), fill=(170, 230, 255, 255))
    outline(img)
    return img


NPC_DRAW = {
    "ella": npc_ella, "echo7": npc_echo7, "lao_chen": npc_lao_chen, "victor": npc_victor,
    "rebecca": npc_rebecca, "ghost": npc_ghost, "alexei": npc_alexei,
    "xiaoman": npc_xiaoman, "bishop": npc_bishop,
}
MOD_KIND = {"mod_core": "core", "mod_barrel": "barrel", "mod_sight": "sight",
            "mod_grip": "grip", "mod_special": "coating"}


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    items = json.load(open(os.path.join(DATA_DIR, "items.json"), encoding="utf-8"))["items"]
    count = 0

    for it in items:
        iid, cat = it["id"], it["category"]
        col = tuple(it.get("color", [200, 200, 200]))
        if iid == "ammo":
            img = item_ammo()
        elif iid == "radaway":
            img = item_radaway()
        elif iid == "medkit":
            img = item_medkit()
        elif iid == "scrap":
            img = item_scrap()
        elif cat == "keycard":
            img = item_keycard(col)
        elif cat == "mod":
            img = item_mod(MOD_KIND.get(iid, "core"), col)
        elif cat == "weapon":
            img = item_weapon(col)
        elif cat in ("story",):
            img = item_log()
        else:
            img = item_generic(col)
        save(iid, img)
        count += 1

    # 类别回退图（未单独配图的物品按 category 取）
    for cat, img in (("consumable", item_generic((120, 220, 140))),
                     ("material", item_scrap()),
                     ("keycard", item_keycard((90, 180, 255))),
                     ("story", item_log()),
                     ("mod", item_mod("core", (255, 160, 60))),
                     ("weapon", item_weapon((140, 200, 255)))):
        save("cat_" + cat, img)
        count += 1

    for name, fn in (("puzzle_valve", puzzle_valve), ("puzzle_circuit", puzzle_circuit),
                     ("puzzle_keypad", puzzle_keypad)):
        save(name, fn())
        count += 1

    npcs = json.load(open(os.path.join(DATA_DIR, "npcs.json"), encoding="utf-8"))["npcs"]
    for n in npcs:
        fn = NPC_DRAW.get(n["id"])
        if fn:
            save("npc_" + n["id"], fn())
            count += 1

    print(f"[Props] 已生成 {count} 张贴图 → {OUT_DIR}")


if __name__ == "__main__":
    main()
