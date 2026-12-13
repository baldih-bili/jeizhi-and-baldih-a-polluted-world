"""生成三把新武器的 32×32 像素贴图（v7.8）。

为什么不直接改 `generate_sprites.py`：那个脚本用**模块级连续随机数**，
在中间插一段会把它后面所有角色/敌人贴图重排一遍（历史坑）。所以新武器
单独一个脚本，只写 `assets/sprites/weapons/{32,64}/<key>_*.png`。

画法跟现有武器保持一致：枪口朝上、握把在画布中心偏下、黑描边 + 深色金属 +
一条高饱和识别色。fire 两帧只在枪口加一段短闪光，不改枪身。

用法：
    python tools/generate_weapons_extra.py
"""

import json
import os

import pygame

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "sprites", "weapons")
SPRITES_JSON = os.path.join(ROOT, "data", "sprites.json")

# 三把新枪的配色（与 data/weapons.json 的 color 对齐）
PAL = {
    "frost": {
        "edge": (8, 12, 16),
        "body": (74, 96, 112),
        "body2": (52, 68, 82),
        "accent": (126, 220, 255),
        "hot": (232, 252, 255),
        "hi": (132, 156, 172),
        "grip": (58, 48, 40),
    },
    "swarm": {
        "edge": (10, 8, 14),
        "body": (92, 74, 112),
        "body2": (62, 48, 78),
        "accent": (214, 132, 255),
        "hot": (255, 226, 250),
        "hi": (146, 126, 168),
        "grip": (54, 42, 44),
    },
    "verdict": {
        "edge": (12, 10, 8),
        "body": (108, 92, 74),
        "body2": (72, 60, 48),
        "accent": (255, 176, 84),
        "hot": (255, 238, 202),
        "hi": (164, 146, 122),
        "grip": (60, 46, 34),
    },
    "quake": {
        "edge": (14, 8, 8),
        "body": (116, 82, 74),
        "body2": (76, 52, 48),
        "accent": (255, 126, 92),
        "hot": (255, 224, 190),
        "hi": (172, 132, 120),
        "grip": (56, 40, 34),
    },
}


def _rect(s, color, x, y, w, h):
    pygame.draw.rect(s, color, pygame.Rect(x, y, w, h))


def draw_frost(s):
    """低温喷射器：短粗喷口 + 两侧冷却罐 + 前端冷凝环。"""
    p = PAL["frost"]
    e = p["edge"]
    # 握把
    _rect(s, e, 14, 20, 5, 10)
    _rect(s, p["grip"], 15, 21, 3, 9)
    # 枪身
    _rect(s, e, 8, 10, 17, 12)
    _rect(s, p["body2"], 9, 11, 15, 10)
    _rect(s, p["body"], 9, 12, 15, 5)
    # 两侧冷却罐
    _rect(s, e, 5, 13, 4, 10)
    _rect(s, p["body"], 6, 14, 2, 8)
    _rect(s, e, 24, 13, 4, 10)
    _rect(s, p["body"], 25, 14, 2, 8)
    # 喷口
    _rect(s, e, 10, 3, 13, 8)
    _rect(s, p["body"], 11, 4, 11, 6)
    _rect(s, p["accent"], 12, 2, 9, 4)
    _rect(s, p["hot"], 13, 2, 7, 2)
    # 高光与分块
    _rect(s, p["hi"], 11, 4, 11, 1)
    _rect(s, p["hi"], 9, 12, 15, 1)
    _rect(s, p["edge"], 13, 16, 7, 1)
    # 识别色带
    _rect(s, p["accent"], 9, 18, 15, 2)


def draw_swarm(s):
    """蜂群发射器：三联管束，中间主口 + 两侧副口。"""
    p = PAL["swarm"]
    e = p["edge"]
    _rect(s, e, 14, 20, 5, 10)
    _rect(s, p["grip"], 15, 21, 3, 9)
    _rect(s, e, 7, 11, 19, 11)
    _rect(s, p["body2"], 8, 12, 17, 9)
    _rect(s, p["body"], 8, 13, 17, 4)
    # 三联管
    for cx in (11, 16, 21):
        _rect(s, e, cx - 2, 3, 5, 10)
        _rect(s, p["body"], cx - 1, 4, 3, 8)
        _rect(s, p["accent"], cx - 1, 2, 3, 3)
    _rect(s, p["hot"], 15, 2, 3, 1)
    # 高光
    _rect(s, p["hi"], 10, 4, 11, 1)
    _rect(s, p["hi"], 8, 13, 17, 1)
    # 弹链
    for i in range(3):
        _rect(s, p["accent"], 9 + i * 5, 17, 2, 2)


def draw_verdict(s):
    """重型动能炮：超粗单管 + 大型泄气口 + 厚重机匣。"""
    p = PAL["verdict"]
    e = p["edge"]
    _rect(s, e, 13, 21, 6, 9)
    _rect(s, p["grip"], 14, 22, 4, 8)
    _rect(s, e, 6, 12, 21, 10)
    _rect(s, p["body2"], 7, 13, 19, 8)
    _rect(s, p["body"], 7, 14, 19, 4)
    # 炮管
    _rect(s, e, 9, 2, 15, 11)
    _rect(s, p["body"], 10, 3, 13, 9)
    _rect(s, p["body2"], 10, 8, 13, 3)
    _rect(s, p["accent"], 12, 2, 9, 3)
    _rect(s, p["hot"], 13, 2, 7, 2)
    # 泄气口（两侧三道）
    for i in range(3):
        _rect(s, p["body2"], 7, 15 + i * 2, 2, 1)
        _rect(s, p["body2"], 23, 15 + i * 2, 2, 1)
    # 高光与铆钉
    _rect(s, p["hi"], 11, 3, 11, 1)
    _rect(s, p["hi"], 7, 14, 19, 1)
    _rect(s, p["edge"], 11, 19, 2, 1)
    _rect(s, p["edge"], 19, 19, 2, 1)
    # 识别条纹
    _rect(s, p["accent"], 7, 20, 19, 2)


def draw_quake(s):
    """榴弹发射器：粗短炮管 + 喇叭口 + 侧面弹鼓（一眼能和别的枪区分开）。"""
    p = PAL["quake"]
    e = p["edge"]
    # 握把
    _rect(s, e, 13, 20, 6, 10)
    _rect(s, p["grip"], 14, 21, 4, 9)
    # 机匣
    _rect(s, e, 7, 12, 19, 10)
    _rect(s, p["body2"], 8, 13, 17, 8)
    _rect(s, p["body"], 8, 13, 17, 3)
    # 炮管（短粗）
    _rect(s, e, 10, 5, 12, 8)
    _rect(s, p["body"], 11, 6, 10, 6)
    # 喇叭口：上宽下窄的梯形，读作「榴弹发射器」
    s_poly = [(8, 3), (24, 3), (22, 7), (10, 7)]
    pygame.draw.polygon(s, e, s_poly)
    pygame.draw.polygon(s, p["body"], [(9, 4), (23, 4), (21, 6), (11, 6)])
    _rect(s, p["accent"], 9, 3, 14, 2)
    # 侧面弹鼓
    _rect(s, e, 23, 14, 5, 7)
    _rect(s, p["body"], 24, 15, 3, 5)
    # 高光 / 危险条纹
    _rect(s, p["hi"], 11, 6, 10, 1)
    _rect(s, p["hi"], 8, 13, 17, 1)
    _rect(s, p["accent"], 8, 18, 17, 2)
    for i in range(3):
        _rect(s, p["edge"], 9 + i * 6, 18, 2, 2)


DRAW = {"frost": draw_frost, "swarm": draw_swarm, "verdict": draw_verdict,
        "quake": draw_quake}


def add_muzzle_flash(s, pal, frame):
    """fire 帧：枪口一小团亮斑（frame=0 大、frame=1 小）。"""
    if frame == 0:
        pygame.draw.circle(s, pal["hot"], (16, 3), 4)
        pygame.draw.circle(s, pal["accent"], (16, 3), 6, 2)
    else:
        pygame.draw.circle(s, pal["accent"], (16, 4), 3)


def render(key, frame):
    s = pygame.Surface((32, 32), pygame.SRCALPHA)
    DRAW[key](s)
    if frame >= 0:
        add_muzzle_flash(s, PAL[key], frame)
    return s


def main():
    pygame.init()
    with open(SPRITES_JSON, encoding="utf-8") as f:
        cfg = json.load(f)
    weapons = cfg.setdefault("weapons", {})
    made = []
    for key in DRAW:
        for size in (32, 64):
            d = os.path.join(OUT, str(size))
            os.makedirs(d, exist_ok=True)
            frames = {"idle_0": render(key, -1),
                      "fire_0": render(key, 0),
                      "fire_1": render(key, 1)}
            for name, surf in frames.items():
                img = surf
                if size != 32:
                    img = pygame.transform.scale(surf, (size, size))
                path = os.path.join(d, f"{key}_{name}.png")
                pygame.image.save(img, path)
                made.append(os.path.relpath(path, ROOT))
        weapons[key] = {
            "muzzle_len": 15,
            "anims": {"idle": {"frames": 1, "fps": 1},
                      "fire": {"frames": 2, "fps": 14}},
        }
    with open(SPRITES_JSON, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print(f"[武器贴图] 生成 {len(made)} 张，并更新 data/sprites.json")
    for m in made:
        print("  ", m)
    pygame.quit()


if __name__ == "__main__":
    main()
