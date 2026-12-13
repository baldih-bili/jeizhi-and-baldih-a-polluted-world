"""商店系统（M10）：用配置化货币购买改装件 / 消耗品。

库存与价格来自 data/shop.json；购买时扣除货币并写入背包。
"""


class ShopSystem:
    def __init__(self, config):
        self.config = config
        self.load(config)

    def load(self, config):
        data = config.get("shop.json") or {}
        self.currency = data.get("currency", "scrap")
        self.currency_name = data.get("currency_name", "废料")
        self.goods = []
        for i, g in enumerate(data.get("goods", [])):
            self.goods.append({
                "index": i,
                "item": g["item"],
                "price": g.get("price", 1),
                "stock": g.get("stock", 1),
                "sold": 0,
            })

    def reload_config(self, config):
        self.load(config)

    def refresh_stock(self):
        for g in self.goods:
            g["sold"] = 0

    def available(self):
        """还有库存的商品。"""
        return [g for g in self.goods if g["sold"] < g["stock"]]

    def remaining(self, good):
        return max(0, good["stock"] - good["sold"])

    def can_afford(self, game, good):
        return game.inventory.count(self.currency) >= good["price"]

    def buy(self, game, good):
        """购买：返回 (成功, 消息)。"""
        if self.remaining(good) <= 0:
            return False, "该商品已售罄"
        if not self.can_afford(game, good):
            return False, f"{self.currency_name}不足（需 {good['price']}）"
        game.inventory.remove(self.currency, good["price"])
        game.inventory.add(good["item"], 1)
        good["sold"] += 1
        name = game.inventory.item_defs.get(good["item"])
        name = name.name if name else good["item"]
        return True, f"已购买 {name}（-{good['price']} {self.currency_name}）"
