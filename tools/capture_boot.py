"""v7.20 新界面截图：启动自检 / 资源下载 / 跳过确认 / 背包图标 / 一键升级 / 榴弹爆炸。

用法：.venv\\Scripts\\python.exe tools/capture_boot.py
输出：shots/80~85_*.png
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402
from src.core.game_state import GameState  # noqa: E402
from src.core.states import boot as BOOT  # noqa: E402
from src.entities.bullet import Bullet  # noqa: E402
from src.entities.enemy import Enemy  # noqa: E402

SHOTS = os.path.join(ROOT, "shots")
os.makedirs(SHOTS, exist_ok=True)


class FakeUpdater:
    enabled = True
    manifest_url = "http://example/update.json"
    state = "latest"
    info = None
    busy = False

    def check_async(self):
        return True

    def status_text(self):
        return "已是最新"


class FakeAssets:
    enabled = True
    files = [{"name": "ffmpeg.zip", "size": 38723153},
             {"name": "mt_start.mp4", "size": 35731168},
             {"name": "mt_start2.mp4", "size": 41234567},
             {"name": "mt_shutdown.mp4", "size": 18456789}]
    base = "http://example/"
    total = 38723153 + 35731168 + 41234567 + 18456789
    done = int(total * 0.62)
    files_left = 1
    current = "mt_start2.mp4"
    file_index = 2
    file_count = 4
    file_size = 41234567
    bytes_now = int(41234567 * 0.42)
    downloader = "builtin"
    conns = 16
    detail = "下载 mt_start2.mp4"
    error = ""
    skipped = False
    speed = 2.4 * 1048576

    def __init__(self):
        self.state = "download"

    def start(self, verify=True):
        return True

    def skip(self):
        self.skipped = True
        self.state = "idle"

    @property
    def progress(self):
        return self.done / self.total

    @property
    def file_progress(self):
        return self.bytes_now / self.file_size

    def speed_text(self):
        return "2.4 MB/s"

    def size_text(self):
        return f"{self.done / 1048576:.1f}MB / {self.total / 1048576:.1f}MB"

    def file_size_text(self):
        return f"{self.bytes_now / 1048576:.1f}MB / {self.file_size / 1048576:.1f}MB"

    def tick(self, dt=0.0):
        pass


class FakeDownloader:
    """加速下载器：state=download 时界面显示「获取中 N%」，ready 时提示可重启。"""

    def __init__(self, state="download", progress=0.62, ready=False):
        self.state = state
        self.progress = progress
        self._ready = ready

    @property
    def ready(self):          # 真 Downloader 里就是 property，别写成方法
        return self._ready

    def ensure_async(self):
        return True


def save(surf, name):
    path = os.path.join(SHOTS, name)
    pygame.image.save(surf, path)
    print("  ->", os.path.relpath(path, ROOT))


def main():
    g = GameManager()
    g.start_new_game(tutorial=False)
    g.reactor.active = False
    surf = pygame.Surface((g.sw, g.sh))

    # 1) 检查阶段
    g.machine.change(GameState.MENU)
    g.updater = FakeUpdater()
    g.video_assets = FakeAssets()
    g.video_assets.state = "ready"
    g.downloader = FakeDownloader(ready=False)
    g.start_boot()
    st = g.machine.current
    for _ in range(4):
        st.update(1 / 60)
    st.draw(surf)
    save(surf, "80_boot_check.png")

    # 2) 下载阶段
    g.machine.change(GameState.MENU)
    g.video_assets = FakeAssets()
    g.downloader = FakeDownloader(progress=0.62, ready=False)
    g.start_boot()
    st = g.machine.current
    for _ in range(6):
        st.update(1 / 60)
    st.draw(surf)
    save(surf, "81_boot_download.png")

    # 3) 跳过二次确认
    st.confirm_skip = True
    st.draw(surf)
    save(surf, "82_boot_skip_confirm.png")
    st.confirm_skip = False

    # 3b) 加速下载器就绪 → 重启提示
    g.downloader = FakeDownloader(state="ready", progress=1.0, ready=True)
    st._dl_asked = False
    st._maybe_prompt_restart()
    st.draw(surf)
    save(surf, "86_boot_restart_prompt.png")
    st.dl_prompt = False

    # 4) 背包：图标 + 一键使用
    g.machine.change(GameState.PLAYING)
    g.lan.in_game = False
    g.inventory.slots = [None] * g.inventory.capacity
    for iid, n in (("medkit", 3), ("radaway", 2), ("scrap", 47), ("ammo", 60),
                   ("mod_core", 1), ("mod_red_dot", 1), ("keycard_a", 1)):
        g.inventory.add(iid, n)
    g.player.health = g.player.max_health - 90
    inv = g.machine.states[GameState.INVENTORY]
    inv.cursor = 0
    g.machine.change(GameState.INVENTORY)
    # 背包是半透明遮罩叠在世界画面上：先真的画一帧世界，别让上一张确认框透上来
    g.draw()
    surf.blit(g.screen, (0, 0))
    inv.draw(surf)
    save(surf, "83_inventory_icons.png")

    # 5) 数值优化：五项 + 一键升级
    g.inventory.add("scrap", 120)
    pda = g.machine.states[GameState.PDA]
    g.machine.change(GameState.PDA)
    pda.mode = "optimize"
    pda.opt_index = 0
    pda.draw(surf)
    save(surf, "84_pda_upgrade.png")

    # 6) 榴弹爆炸
    g.machine.change(GameState.PLAYING)
    g._load_region("turbine_hall")
    g.enemies.clear()
    ws = next(w for w in g.weapon.weapon_states if w.id == "quake")
    g.weapon.current = g.weapon.weapon_states.index(ws)
    px, py = g.player.x, g.player.y
    data = {"id": "dummy", "name": "靶子", "type": "animal", "color": [190, 60, 60],
            "health": 500.0, "speed": 0.0, "chase_speed": 0.0, "damage": 0,
            "radius": 14, "detect_range": 0, "attack_range": 0,
            "attack_cooldown": 99.0}
    for dx, dy in ((90, 0), (120, 30), (60, -40), (150, -10)):
        e = Enemy(data, px + dx, py + dy, g.assets)
        e.state = "idle"
        g.enemies.append(e)
    b = Bullet()
    b.spawn(px + 20, py, 0.0, 600.0, 52.0, (255, 126, 92), 5, 18, life=2.0,
            explode_radius=120.0, explode_damage=36.0)
    g._explode_at(b, px + 88, py - 4)
    for _ in range(4):
        g.update_world(1 / 60)
    g.draw()
    save(g.screen, "85_quake_blast.png")
    print("done")


if __name__ == "__main__":
    main()
