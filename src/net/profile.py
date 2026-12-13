"""本地玩家档案：昵称。

存放位置（可写目录下的 data/player_profile.json）：
- 源码运行：`<项目根>/data/player_profile.json`
- 打包运行：`<exe 所在目录>/data/player_profile.json`

不放进 Config 体系，因为它是**玩家自己的档案**、需要随时写回，而 Config 管的是只读游戏数据。
"""

import json
import os
import time

from src.core.paths import writable_dir

FILE_NAME = "player_profile.json"

DEFAULT = {
    "nickname": "",
    "last_room": "",
    "last_host": "",
    "created": 0,
}


def profile_path():
    d = os.path.join(writable_dir(), "data")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, FILE_NAME)


def load():
    """读档案；文件缺失或损坏时返回一份默认值并补写（不让坏档卡住启动）。"""
    path = profile_path()
    data = dict(DEFAULT)
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                data.update({k: raw[k] for k in DEFAULT if k in raw})
        except (OSError, ValueError):
            pass
    if not data.get("created"):
        data["created"] = int(time.time())
    if not os.path.isfile(path):
        save(data)
    return data


def save(data):
    path = profile_path()
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except OSError as e:
        print(f"[Profile] 保存失败: {e}")
        return False


# ---------------------------------------------------------------- 昵称
def sanitize(name, max_len=12):
    """清洗昵称：去掉空白与控制字符、压掉连续空格、按长度截断。"""
    if not name:
        return ""
    cleaned = []
    for ch in str(name):
        if ch in "\r\n\t":
            cleaned.append(" ")
        elif ord(ch) < 32:
            continue
        else:
            cleaned.append(ch)
    text = "".join(cleaned).strip()
    while "  " in text:
        text = text.replace("  ", " ")
    return text[:max_len]


def get_nickname(max_len=12):
    return sanitize(load().get("nickname", ""), max_len)


def has_nickname(max_len=12):
    return bool(get_nickname(max_len))


def set_nickname(name, max_len=12):
    """写入昵称，返回清洗后真正落库的值（可能被截断）。"""
    nick = sanitize(name, max_len)
    data = load()
    data["nickname"] = nick
    save(data)
    return nick


def remember_room(room_name, host=""):
    data = load()
    if room_name:
        data["last_room"] = str(room_name)[:32]
    if host:
        data["last_host"] = str(host)[:32]
    save(data)
