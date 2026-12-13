import pygame

from src.ui.fonts import get_font


class DebugPanel:
    """F3 调试面板：实时数值 + 当前手感参数（方便对照 player_config.json 调参）。"""

    def __init__(self, config):
        self.config = config
        self.enabled = False
        self.font = get_font(14)

    def toggle(self):
        self.enabled = not self.enabled

    def draw(self, surface, game):
        if not self.enabled:
            return
        p = game.player
        pc = self.config.get("player_config.json")
        rc = self.config.get("radiation_config.json")
        lines = [
            f"FPS: {game.fps:5.1f}    运行时间: {game.time:6.1f}s",
            f"位置: ({p.x:6.1f}, {p.y:6.1f})",
            f"辐射: {game.radiation.level_label}   剂量: {game.radiation.dose:.1f} μSv/h",
            f"辐射率: +{getattr(game.radiation, 'current_rate', 0.0):.2f} /s  "
            f"(区域+环境)",
            f"污染: {p.contamination:5.0f}/{game.contamination.max_contamination}",
            f"生命: {p.health:5.1f}/{p.max_health}   移速倍率: {p.move_multiplier:.2f}",
            f"可奔跑: {p.sprint_allowed}   晕厥: {'是' if p.faint_timer > 0 else '否'}",
            f"净化点内: {'是' if game.scene.is_in_purifier(p.x, p.y) else '否'}",
            "",
            "== 手感参数 player_config.json ==",
            f"移动速度: {pc['player']['move_speed']:.0f}   冲刺: {pc['player']['sprint_speed']:.0f}",
            f"鼠标灵敏度: {pc['mouse']['sensitivity']:.0f}",
            f"子弹速度: {pc['weapon']['bullet_speed']:.0f}   射速: {pc['weapon']['fire_rate']:.2f}",
            f"摄像机平滑: {pc['camera']['follow_smoothing']:.2f}",
            f"辐射掉落(每秒): {rc.get('decay_per_second', 0):.1f}",
            f"环境辐射: {rc.get('ambient', {}).get('min_per_second', 0):.1f}"
            f"~{rc.get('ambient', {}).get('max_per_second', 0):.1f} /s",
            "",
            "T 模拟受击(测增污) | F3 关闭 | F5 热重载",
            "F7 触发熔毁演出（开发用） | F8 运行日志",
        ]
        max_w = max(self.font.size(l)[0] for l in lines) + 20
        h = len(lines) * 18 + 12
        panel = pygame.Surface((max_w, h), pygame.SRCALPHA)
        panel.fill((8, 10, 14, 200))
        surface.blit(panel, (10, 10))
        y = 16
        for l in lines:
            if l == "":
                y += 18
                continue
            color = (200, 210, 220)
            if l.startswith("=="):
                color = (255, 220, 120)
            elif l.startswith("F3") or l.startswith("F5"):
                color = (140, 200, 255)
            surface.blit(self.font.render(l, True, color), (20, y))
            y += 18
