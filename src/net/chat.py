"""局域网聊天记录（第六阶段）。

只做三件事，别的都不管：
1. **清洗**：去掉换行/控制字符，按字数截断，空消息丢弃；
2. **保存**：定长环形历史（`history` 条），超出的丢最旧的；
3. **给 UI 算透明度**：超过 `hold` 秒后按 `fade` 秒淡出，聊天框打开时一律不淡出。

时间轴用**游戏时间**（`g.time`）而不是墙钟：世界停着的时候（还在房间/加载页）
聊天记录不该继续变老。
"""

import time


class ChatLog:
    def __init__(self, config):
        c = ((config.get("net.json") or {}).get("chat") or {})
        self.max_chars = int(c.get("max_chars", 60))
        self.history = int(c.get("history", 40))
        self.hold = float(c.get("hold", 16.0))
        self.fade = float(c.get("fade", 3.5))
        self.max_lines = int(c.get("max_lines", 9))
        self.messages = []          # [{name, color, text, t}]

    # ---------------------------------------------------------- 清洗 / 入账
    def clean(self, text):
        """单行化 + 截断。控制字符全部剔掉，避免有人往 UI 里塞换行做假消息。"""
        raw = str(text or "")
        kept = "".join(ch for ch in raw if ch.isprintable())
        return kept.strip()[: self.max_chars]

    def add(self, name, color, text, t=None):
        msg = self.clean(text)
        if not msg:
            return None
        item = {"name": (str(name)[:12] or "玩家"),
                "color": tuple(color) if color else (200, 210, 220),
                "text": msg,
                "t": time.monotonic() if t is None else float(t)}
        self.messages.append(item)
        if len(self.messages) > self.history:
            del self.messages[: len(self.messages) - self.history]
        return item

    def clear(self):
        self.messages.clear()

    # ---------------------------------------------------------- 给 UI
    def alpha_of(self, item, now, hold_all=False):
        if hold_all:
            return 255
        age = float(now) - item["t"]
        if age <= self.hold:
            return 255
        k = 1.0 - (age - self.hold) / max(0.001, self.fade)
        return 0 if k <= 0.0 else int(255 * min(1.0, k))

    def visible(self, now, hold_all=False):
        """[(item, alpha)]，按时间从旧到新。"""
        out = []
        for m in self.messages:
            a = self.alpha_of(m, now, hold_all)
            if a > 0:
                out.append((m, a))
        return out
