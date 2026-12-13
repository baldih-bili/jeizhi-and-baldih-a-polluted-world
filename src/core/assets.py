"""资源管理器（AssetManager）：统一加载并缓存贴图，供分层 Tilemap 渲染使用。

- 读取 data/tiles.json 清单（id → key → 图层）与 data/sprites.json（角色动画）。
- 从 assets/tiles/<size>/ 加载图块 PNG；从 assets/sprites/<size>/ 加载角色帧。
- 找不到文件时回退为纯色方块 / None（实体自行回退色块绘制），保证永不崩溃。
- 支持 tile_size 切换（32 / 64），游戏内可热切换。
- 角色旋转结果按 (key, anim, idx, 角度档, 缩放) 缓存，避免每帧重复旋转。
"""

import json
import math
import os

import pygame

from src.core.paths import assets_dir, data_dir

BASE = assets_dir()
TILES_DIR = os.path.join(BASE, "tiles")
SPRITES_DIR = os.path.join(BASE, "sprites")
WEAPONS_DIR = os.path.join(SPRITES_DIR, "weapons")
DATA_DIR = data_dir()

# 回退色（万一贴图缺失）
FALLBACK = (90, 100, 110)
_ROT_CACHE_MAX = 3000


class AssetManager:
    def __init__(self, config):
        self.config = config
        self.manifest = {}
        self.by_id = {}       # id -> tile 定义
        self.by_key = {}      # key -> tile 定义
        self.size = 32
        self.surfaces = {}    # key -> Surface（图块）
        # ---- 角色贴图 ----
        self.sprites = {}     # key -> {"rotate": bool, "anims": {anim: (fps, [Surface])}}
        self.weapons = {}     # key -> {"muzzle_len": float, "anims": {anim: (fps, [Surface])}}
        # 素材以「朝上(北)」绘制。经像素实证，把朝上素材旋到屏幕角 θ 的公式为
        # rotate(surf, -(θ + base_angle_deg))，base_angle_deg 必须为 +90（旧值 -90 会导致整体反向 180°）。
        self.base_angle_deg = 90
        self._sprite_cache = {}
        self.load_manifest()
        self.load_tiles(self.size)

    # -------------------------------------------------- 清单
    def load_manifest(self):
        path = os.path.join(DATA_DIR, "tiles.json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                self.manifest = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError) as e:
            print(f"[Assets] 无法读取 tiles.json: {e}")
            self.manifest = {"tiles": []}
        self.by_id = {}
        self.by_key = {}
        for t in self.manifest.get("tiles", []):
            self.by_id[t["id"]] = t
            self.by_key[t["key"]] = t

    # -------------------------------------------------- 贴图加载
    def load_tiles(self, size):
        self.size = size
        self.surfaces = {}
        folder = os.path.join(TILES_DIR, str(size))
        for key, t in self.by_key.items():
            path = os.path.join(folder, t["file"])
            surf = None
            if os.path.exists(path):
                try:
                    surf = pygame.image.load(path).convert_alpha()
                except pygame.error as e:
                    print(f"[Assets] 加载失败 {path}: {e}")
            if surf is None:
                surf = pygame.Surface((size, size), pygame.SRCALPHA)
                surf.fill((*FALLBACK, 255))
            self.surfaces[key] = surf
        self.load_sprites(size)
        print(f"[Assets] 已加载 {len(self.surfaces)} 张图块 + {len(self.sprites)} 组角色贴图 (size={size})")

    # -------------------------------------------------- 角色/武器贴图加载
    @staticmethod
    def _load_frames(key, entry, folders):
        """按清单加载 <key>_<anim>_<i>.png，返回 {anim: (fps, [Surface])}。"""
        anims = {}
        for anim, a in entry.get("anims", {}).items():
            frames = []
            for i in range(a.get("frames", 0)):
                surf = None
                for folder in folders:
                    p = os.path.join(folder, f"{key}_{anim}_{i}.png")
                    if os.path.exists(p):
                        try:
                            surf = pygame.image.load(p).convert_alpha()
                        except pygame.error:
                            surf = None
                        break
                if surf is not None:
                    frames.append(surf)
            if frames:
                anims[anim] = (a.get("fps", 8), frames)
        return anims

    def load_sprites(self, size):
        self.sprites = {}
        self._sprite_cache = {}
        cfg_path = os.path.join(DATA_DIR, "sprites.json")
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError) as e:
            print(f"[Assets] 无法读取 sprites.json: {e}")
            return
        self.base_angle_deg = cfg.get("base_angle_deg", 90)
        # 优先使用请求尺寸，缺失则回退 32
        folders = [os.path.join(SPRITES_DIR, str(size))]
        if size != 32:
            folders.append(os.path.join(SPRITES_DIR, "32"))
        for key, entry in cfg.get("sprites", {}).items():
            anims = self._load_frames(key, entry, folders)
            if anims:
                self.sprites[key] = {"rotate": entry.get("rotate", True), "anims": anims}
        self.load_weapons(cfg, size)

    def load_weapons(self, cfg, size):
        """加载独立武器精灵（朝上绘制，握把位于画布中心）。"""
        self.weapons = {}
        folders = [os.path.join(WEAPONS_DIR, str(size))]
        if size != 32:
            folders.append(os.path.join(WEAPONS_DIR, "32"))
        for key, entry in cfg.get("weapons", {}).items():
            anims = self._load_frames(key, entry, folders)
            if anims:
                self.weapons[key] = {"muzzle_len": float(entry.get("muzzle_len", 14)),
                                     "anims": anims}

    def reload_config(self, config):
        self.config = config
        self.load_manifest()
        self.load_tiles(self.size)

    # -------------------------------------------------- 查询（图块）
    def tile(self, key):
        return self.surfaces.get(key)

    def tile_by_id(self, tile_id):
        """按图块 id 取 Surface；0 或未知返回 None。"""
        if not tile_id:
            return None
        t = self.by_id.get(tile_id)
        if not t:
            return None
        return self.surfaces.get(t["key"])

    def key_by_id(self, tile_id):
        t = self.by_id.get(tile_id)
        return t["key"] if t else None

    def is_solid_tile(self, tile_id):
        t = self.by_id.get(tile_id)
        return bool(t and t.get("solid"))

    def layer_of(self, tile_id):
        t = self.by_id.get(tile_id)
        return t.get("layer") if t else None

    # -------------------------------------------------- 查询（发光/闪烁）
    def emissive_of(self, tile_id):
        """返回该图块的 emissive 配置（含 color / mode / pulse_hz / alpha），无则 None。"""
        t = self.by_id.get(tile_id)
        return t.get("emissive") if t else None

    def emissive_surface(self, tile_id):
        """缓存一张该图块的自发光径向光晕（按模板色）。"""
        e = self.emissive_of(tile_id)
        if not e:
            return None
        ck = ("glow", tile_id)
        surf = self._sprite_cache.get(ck)
        if surf is None:
            color = tuple(e.get("color", [200, 200, 200]))
            r = self.size
            surf = pygame.Surface((r * 2, r * 2), pygame.SRCALPHA)
            for i in range(16, 0, -1):
                rad = int(r * i / 16)
                a = int(120 * ((1.0 - i / 16) ** 1.6))
                if rad > 0 and a > 0:
                    pygame.draw.circle(surf, (*color, a), (r, r), rad)
            self._cache_put(ck, surf)
        return surf

    # -------------------------------------------------- 查询（角色）
    def has_sprite(self, key):
        return key in self.sprites

    def sprite_rotate(self, key):
        s = self.sprites.get(key)
        return s.get("rotate", True) if s else True

    def _anim_of(self, key, anim):
        s = self.sprites.get(key)
        if not s:
            return None
        a = s["anims"].get(anim)
        if a:
            return a
        # 回退：任意一个可用动画（优先 idle）
        a = s["anims"].get("idle") or next(iter(s["anims"].values()), None)
        return a

    def sprite_fps(self, key, anim, default=8):
        a = self._anim_of(key, anim)
        return a[0] if a else default

    def sprite_count(self, key, anim):
        a = self._anim_of(key, anim)
        return len(a[1]) if a else 0

    def sprite_flipped(self, key, anim, idx, scale=1.0):
        """水平翻转帧（主角侧视图朝左时使用）。"""
        base = self.sprite_raw(key, anim, idx, scale)
        if base is None:
            return None
        fi = idx % max(1, self.sprite_count(key, anim))
        ck = ("flip", key, anim, fi, round(scale, 2))
        out = self._sprite_cache.get(ck)
        if out is None:
            out = pygame.transform.flip(base, True, False)
            self._cache_put(ck, out)
        return out

    # -------------------------------------------------- 查询（武器）
    def has_weapon(self, key):
        return key in self.weapons

    def weapon_anim_of(self, key, anim):
        w = self.weapons.get(key)
        if not w:
            return None
        a = w["anims"].get(anim)
        if a:
            return a
        return w["anims"].get("idle") or next(iter(w["anims"].values()), None)

    def weapon_count(self, key, anim):
        a = self.weapon_anim_of(key, anim)
        return len(a[1]) if a else 0

    def weapon_fps(self, key, anim, default=10):
        a = self.weapon_anim_of(key, anim)
        return a[0] if a else default

    def weapon_muzzle_len(self, key):
        """枪口到握把的距离（素材基准像素）。"""
        w = self.weapons.get(key)
        return w["muzzle_len"] if w else 0.0

    def weapon_frame(self, key, anim, idx, angle_deg, scale=1.0):
        """取武器帧并旋转到屏幕角 angle_deg（度）。

        素材朝上绘制，正确公式为 rotate(surf, -(angle_deg + 90))；旋转后画布中心 = 握把。
        """
        a = self.weapon_anim_of(key, anim)
        if not a:
            return None
        frames = a[1]
        fi = idx % len(frames)
        sc = round(scale, 2)
        step = 2 if sc <= 1.5 else 5
        bucket = int(round(angle_deg / step)) * step
        ck = ("wrot", key, anim, fi, bucket, sc)
        out = self._sprite_cache.get(ck)
        if out is None:
            src = frames[fi]
            if sc != 1.0:
                ck2 = ("wraw", key, anim, fi, sc)
                src = self._sprite_cache.get(ck2)
                if src is None:
                    w = max(1, int(round(frames[fi].get_width() * sc)))
                    h = max(1, int(round(frames[fi].get_height() * sc)))
                    src = pygame.transform.scale(frames[fi], (w, h))
                    self._cache_put(ck2, src)
            out = pygame.transform.rotate(src, -(bucket + 90))
            self._cache_put(ck, out)
        return out

    def sprite_raw(self, key, anim, idx, scale=1.0):
        """按帧序号取原始（未旋转）帧，可指定缩放。"""
        a = self._anim_of(key, anim)
        if not a:
            return None
        frames = a[1]
        surf = frames[idx % len(frames)]
        sc = round(scale, 2)
        if sc == 1.0:
            return surf
        ck = ("raw", key, anim, idx % len(frames), sc)
        out = self._sprite_cache.get(ck)
        if out is None:
            w = max(1, int(round(surf.get_width() * sc)))
            h = max(1, int(round(surf.get_height() * sc)))
            out = pygame.transform.scale(surf, (w, h))
            self._cache_put(ck, out)
        return out

    def _cache_put(self, key, surf):
        if len(self._sprite_cache) > _ROT_CACHE_MAX:
            self._sprite_cache.clear()
        self._sprite_cache[key] = surf

    @staticmethod
    def _tinted(surf, tint):
        """受击闪白等：叠加方式加色（透明像素 alpha 不变，不会显形）。"""
        if not tint or surf is None:
            return surf
        out = surf.copy()
        out.fill(tint, special_flags=pygame.BLEND_RGBA_ADD)
        return out

    def sprite_raw_tint(self, key, anim, idx, scale=1.0, tint=None):
        """原始帧 + 可选染色（用于受击闪白）。"""
        if not tint:
            return self.sprite_raw(key, anim, idx, scale=scale)
        base = self.sprite_raw(key, anim, idx, scale=scale)
        if base is None:
            return None
        fi = idx % max(1, self.sprite_count(key, anim))
        sc = round(scale, 2)
        ck = ("rawt", key, anim, fi, sc, tint)
        out = self._sprite_cache.get(ck)
        if out is None:
            out = self._tinted(base, tint)
            self._cache_put(ck, out)
        return out

    def sprite_rotated(self, key, anim, idx, angle_rad, scale=1.0, tint=None):
        """按朝向旋转后的帧。角度按 5° 量化以复用缓存。"""
        a = self._anim_of(key, anim)
        if not a:
            return None
        frames = a[1]
        fi = idx % len(frames)
        sc = round(scale, 2)
        # 角度量化档位随缩放自适应：小图 5°，大图更粗，避免缓存显存膨胀
        step = 5 if sc <= 1.5 else (15 if sc <= 3.0 else 20)
        bucket = int(round(math.degrees(angle_rad) / step)) * step
        ck = ("rot", key, anim, fi, bucket, sc, tint)
        out = self._sprite_cache.get(ck)
        if out is None:
            base = self.sprite_raw_tint(key, anim, fi, sc, tint)
            if base is None:
                return None
            out = pygame.transform.rotate(base, -bucket - self.base_angle_deg)
            self._cache_put(ck, out)
        return out

