import json
import os

from src.core.paths import data_dir, writable_dir

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = data_dir()
# 用户改过的配置写这里：exe 打包后 data/ 在临时解包目录，写进去会在退出时丢掉
USER_DATA_DIR = os.path.join(writable_dir(), "data")


class Config:
    """数据驱动配置加载器：所有游戏数值从 data/*.json 读取，不硬编码。"""

    def __init__(self):
        self._data = {}

    def get(self, name):
        return self._data.get(name, {})

    def _user_path(self, name):
        return os.path.join(USER_DATA_DIR, name)

    def load(self, name):
        # 玩家改过的副本优先（打包后 data/ 是只读的临时目录）
        user = self._user_path(name)
        path = user if os.path.exists(user) else os.path.join(DATA_DIR, name)
        try:
            with open(path, "r", encoding="utf-8") as f:
                self._data[name] = json.load(f)
        except FileNotFoundError:
            print(f"[Config] 未找到配置文件: {name}")
            self._data[name] = {}
        except json.JSONDecodeError as e:
            print(f"[Config] JSON 解析失败 {name}: {e}")
            self._data[name] = {}
        return self._data[name]

    def load_all(self):
        for name in (
            "settings.json",
            "keys.json",
            "options.json",
            "player_config.json",
            "radiation_config.json",
            "radiation_zones.json",
            "water.json",
            "effects.json",
            "gunfeel.json",
            "audio.json",
            "contamination_config.json",
            "scene.json",
            "weapons.json",
            "balance.json",
            "enemies.json",
            "items.json",
            "puzzles.json",
            "mods.json",
            "upgrade.json",
            "shop.json",
            "quests.json",
            "bosses.json",
            "npcs.json",
            "endings.json",
            "reactor.json",
            "meltdown_cinematic.json",
            "intro_cinematic.json",
            "critical_cinematic.json",
            "shutdown_cinematic.json",
            "tutorial.json",
            "player_tips.json",
            "net.json",
            "update.json",
            "video.json",
        ):
            self.load(name)

    def reload(self):
        """F5 热重载全部配置。"""
        self.load_all()

    def save(self, name):
        """把内存中的某份配置写回用户数据目录（用于设置界面持久化）。"""
        try:
            os.makedirs(USER_DATA_DIR, exist_ok=True)
        except OSError:
            pass
        path = self._user_path(name)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._data.get(name, {}), f, ensure_ascii=False, indent=2)
            return True
        except OSError as e:
            print(f"[Config] 保存失败 {name}: {e}")
            return False
