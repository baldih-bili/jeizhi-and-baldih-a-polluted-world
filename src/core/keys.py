"""按键绑定：从 data/keys.json 读取动作→按键名映射，提供事件匹配。

所有按键（含菜单导航、快捷存读档）都配置化，代码不硬编码具体键值。
"""

import pygame


def _code(name):
    """按键名 → pygame 键值常量；未知名称返回 None。"""
    try:
        return pygame.key.key_code(str(name))
    except (ValueError, AttributeError):
        return None


class Keymap:
    def __init__(self, config):
        self.config = config
        self.reload_config(config)

    def reload_config(self, config):
        self.config = config
        cfg = config.get("keys.json") or {}
        self.actions = {}
        for action, names in (cfg.get("actions", {}) or {}).items():
            codes = set()
            for n in names:
                c = _code(n)
                if c is not None:
                    codes.add(c)
            self.actions[action] = codes

    # -------------------------------------------------- 查询
    def codes(self, action):
        return self.actions.get(action, set())

    def match(self, event, action):
        """事件是否命中该动作（仅键盘按下事件）。"""
        if event.type != pygame.KEYDOWN:
            return False
        return event.key in self.actions.get(action, ())

    def any_match(self, event, *actions):
        return any(self.match(event, a) for a in actions)

    def key_label(self, action):
        """用于 UI 显示的主键名（大写）。"""
        for a, codes in self.actions.items():
            if a == action:
                for c in sorted(codes):
                    n = pygame.key.name(c)
                    return n.upper() if len(n) == 1 else n.upper()
        return ""
