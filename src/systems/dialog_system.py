"""对话系统（M11）：NPC 对话树遍历、选项、flag 记录。"""


class DialogSystem:
    def __init__(self, config):
        self.config = config
        self.load(config)
        self.flags = set()
        self.current_npc = None
        self.node_id = None
        # 剧情 flag 回调（由 GameManager 注入，用于推进任务）
        self.on_flag = None
        # 物品授予回调（由 GameManager 注入，用于交付钥匙卡/道具）
        self.on_item = None

    def load(self, config):
        data = config.get("npcs.json")
        self.npcs = {n["id"]: n for n in data.get("npcs", [])}
        self.dialogs = data.get("dialogs", {})

    def reload_config(self, config):
        self.load(config)

    # ------------------------------------------------------ 对话流程
    def start(self, npc_id):
        if npc_id not in self.dialogs:
            return None
        self.current_npc = npc_id
        self.node_id = "start"
        return self.current_node()

    def current_node(self):
        if not self.current_npc or not self.node_id:
            return None
        tree = self.dialogs.get(self.current_npc, {})
        return tree.get(self.node_id)

    def choose(self, index):
        """选择选项。返回 (是否结束, 下一个节点 或 None)。"""
        node = self.current_node()
        if not node:
            return True, None
        options = node.get("options", [])
        if index < 0 or index >= len(options):
            return False, node
        opt = options[index]
        if opt.get("flag"):
            self.flags.add(opt["flag"])
            if self.on_flag:
                self.on_flag(opt["flag"])
        # 授予物品（支持单个 item 或 items 列表）
        granted = opt.get("items") or ([opt["item"]] if opt.get("item") else [])
        for it in granted:
            if self.on_item:
                self.on_item(it)
        nxt = opt.get("next")
        if not nxt:
            return True, None
        self.node_id = nxt
        new_node = self.current_node()
        if not new_node or not new_node.get("options"):
            # 结束节点
            self._last_text = new_node.get("text", "") if new_node else ""
            return True, new_node
        return False, new_node

    def end(self):
        self.current_npc = None
        self.node_id = None

    def has_flag(self, flag):
        return flag in self.flags
