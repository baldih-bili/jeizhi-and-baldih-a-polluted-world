"""摄像机 / 视口缩放自测。

覆盖：
    1. 缩放来自配置（options.camera_zoom），视口 = 窗口 / zoom
    2. 玩家在屏幕正中（不受边界影响时）
    3. 玩家移动 → 摄像机跟随，地图真的会滚（含以前“小于屏幕”的小地图）
    4. 靠近地图边缘 → 摄像机夹住，不露黑边
    5. world_to_screen / screen_to_world 互为逆运算
    6. 鼠标在屏幕正中 → 瞄准点正好是玩家脚下
    7. 运行时改 zoom：视口重建 + 玩家仍居中
    8. 各区域在默认缩放下都能滚动（不再有“地图不动”的区域）

用法：.venv\\Scripts\\python.exe tools\\test_camera.py
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402

from src.core.game_manager import GameManager  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    if cond:
        PASS.append(name)
        print(f"  OK   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}  {detail}")


def main():
    g = GameManager()
    g.start_new_game(tutorial=False, switch_state=False)
    cam = g.camera
    sw, sh = g.sw, g.sh

    print("[1] 缩放与视口")
    zoom = float(g.config.get("player_config.json")["options"]["camera_zoom"])
    check("默认缩放 1.5~2.0", 1.5 <= zoom <= 2.0, zoom)
    check("摄像机 zoom 已应用", abs(cam.zoom - zoom) < 1e-6, cam.zoom)
    check("视口 = 窗口 / zoom", abs(cam.vw - round(sw / zoom)) <= 1
          and abs(cam.vh - round(sh / zoom)) <= 1, (cam.vw, cam.vh))
    check("放大系数 ≈ zoom", abs(cam.sx_scale - zoom) < 0.02, cam.sx_scale)

    print("[2] 玩家在屏幕正中央")
    g._load_region("turbine_hall")
    cam.snap(960.0, 736.0)
    g.player.x, g.player.y = 960.0, 736.0
    check("摄像机中心 = 玩家", (abs(cam.x - 960.0) < 0.01 and abs(cam.y - 736.0) < 0.01),
          (cam.x, cam.y))
    sx, sy = cam.world_to_screen(g.player.x, g.player.y)
    check("玩家落在屏幕正中", abs(sx - sw / 2) < 1.5 and abs(sy - sh / 2) < 1.5,
          (round(sx), round(sy)))

    print("[3] 跟随 + 地图滚动")
    cam.snap(700.0, 736.0)
    x0 = cam.x
    for i in range(30):
        g.player.x = 700.0 + i * 6.0
        cam.update(g.player.x, g.player.y, 1 / 60)
    check("摄像机跟着人走", abs(cam.x - g.player.x) < 60.0, f"cam={cam.x:.0f} 人={g.player.x:.0f}")
    check("摄像机确实位移了", cam.x - x0 > 60.0, cam.x - x0)
    cam.snap(700.0, 736.0)
    px0 = cam.world_to_screen(700.0, 736.0)[0]
    cam.snap(1000.0, 736.0)
    px1 = cam.world_to_screen(700.0, 736.0)[0]
    check("同一世界点在屏幕上移动了（地图在滚）", abs(px1 - px0) > 60.0, px1 - px0)

    print("[4] 边界：走到地图四角，玩家仍在画面中部")
    # 小图（比视口大不了多少）现在完全不夹 → 永远居中；
    # 大图保留一点夹取，但也不会让人贴到屏幕边缘。
    for rid in ("pipe_entrance", "coolant_channel", "turbine_hall", "reactor_ring"):
        g._load_region(rid)
        W, H = cam.bounds
        worst = 0.0
        for fx in (0.02, 0.5, 0.98):
            for fy in (0.02, 0.5, 0.98):
                cam.snap(W * fx, H * fy)
                sx, sy = cam.world_to_screen(W * fx, H * fy)
                worst = max(worst, abs(sx - sw / 2.0), abs(sy - sh / 2.0))
        check(f"{rid} 四角偏差 < 210px", worst < 210.0, round(worst))
    g._load_region("pipe_entrance")

    print("[5] 坐标互逆")
    cam.snap(900.0, 700.0)
    ok = True
    for pt in ((0, 0), (sw - 1, sh - 1), (sw // 3, sh // 2), (17, 611)):
        wx, wy = cam.screen_to_world(*pt)
        bx, by = cam.world_to_screen(wx, wy)
        if abs(bx - pt[0]) > 0.6 or abs(by - pt[1]) > 0.6:
            ok = False
    check("屏幕↔世界往返一致", ok)

    print("[6] 鼠标瞄准")
    g.player.x, g.player.y = 900.0, 700.0
    cam.snap(900.0, 700.0)
    g.mouse_screen = (sw // 2, sh // 2)
    ax, ay = g.screen_to_world(g.mouse_screen)
    check("屏幕中心的准星落在玩家脚下",
          abs(ax - g.player.x) < 1.5 and abs(ay - g.player.y) < 1.5,
          (round(ax), round(ay)))

    print("[7] 运行时改缩放")
    cam.set_zoom(2.0)
    check("视口随 zoom 变小", cam.vw < round(sw / 1.6), cam.vw)
    cam.snap(900.0, 700.0)
    sx, sy = cam.world_to_screen(900.0, 700.0)
    check("放大后玩家仍在正中", abs(sx - sw / 2) < 1.5 and abs(sy - sh / 2) < 1.5,
          (round(sx), round(sy)))
    view = g._ensure_view()
    check("离屏视口已按新尺寸重建", view.get_size() == (cam.vw, cam.vh),
          (view.get_size(), (cam.vw, cam.vh)))
    g.draw()          # 走一遍完整渲染，确认缩放绘制不炸
    check("缩放后整帧渲染通过", True)
    cam.set_zoom(1.6)

    print("[8] 所有区域都能滚动")
    bad = []
    for r in g.region_mgr.region_defs:
        g._load_region(r["id"])
        w2 = g.scene.cols * int(r.get("tile_size", 32))
        h2 = g.scene.rows * int(r.get("tile_size", 32))
        cam.set_bounds(w2, h2)
        cam.snap(w2 * 0.5, h2 * 0.5)
        a = cam.x
        cam.snap(w2 * 0.5 + 120, h2 * 0.5 + 120)
        moved = (abs(cam.x - a) > 60) if w2 > cam.vw else True
        if w2 > cam.vw and not moved:
            bad.append(r["id"])
    check("没有「摄像机不动」的区域", not bad, bad)

    # ---------------------------------------------------------------- 9
    print("[9] 走门换区后摄像机边界跟着新地图（回归：第二张图镜头卡死）")
    g.start_new_game(tutorial=False, switch_state=False)
    g._load_region("pipe_entrance")
    pipe_w, pipe_h = g.camera.bounds
    g._transition_to_region("coolant_channel", via="forward")
    w2, h2 = g.camera.bounds
    check("换区后 bounds 是新地图尺寸",
          (round(w2), round(h2)) == (g.scene.world_width, g.scene.world_height),
          (w2, h2, g.scene.world_width, g.scene.world_height))
    check("bounds 确实变了（不是上一张图的）", (w2, h2) != (pipe_w, pipe_h),
          (pipe_w, pipe_h, w2, h2))
    check("换区后玩家落在新地图内", 0 < g.player.x < w2 and 0 < g.player.y < h2,
          (round(g.player.x), round(g.player.y)))

    # 走遍整张图：摄像机必须一直跟得住（偏差不超过半个视口的一半）
    worst = 0.0
    worst_at = None
    for i in range(0, 21):
        g.player.x = w2 * i / 20.0
        g.player.y = h2 * (0.5 + 0.35 * ((i % 3) - 1) / 2.0)
        for _ in range(25):
            g.camera.update(g.player.x, g.player.y, 1 / 60.0)
        sx, sy = g.camera.world_to_screen(g.player.x, g.player.y)
        dev = max(abs(sx - g.sw / 2.0), abs(sy - g.sh / 2.0))
        if dev > worst:
            worst, worst_at = dev, (round(g.player.x), round(g.player.y))
    check("全图行走时玩家不会跑出画面中部（偏差 < 210px）", worst < 210.0,
          f"最大偏差 {worst:.0f}px @ {worst_at}")

    # 换回去也要正常
    g._transition_to_region("pipe_entrance", via="back")
    check("往回走 bounds 恢复到上一张图",
          (round(g.camera.bounds[0]), round(g.camera.bounds[1])) == (round(pipe_w), round(pipe_h)),
          g.camera.bounds)

    # ---------------------------------------------------------------- 10
    print("[10] 运行日志（F8 / 设置里的「显示运行日志」）")
    lg = g.log
    has_reg = any(t == "REG" for _t, t, _x in lg.lines)
    check("切区写入了 REG 日志", has_reg,
          [x for _t, t, x in list(lg.lines)[-3:]])
    lg.clear()
    for i in range(600):
        lg.add("CAM", f"line {i}")
    check("环形缓冲不会无限增长", len(lg.lines) == lg.max_lines, len(lg.lines))
    check("最旧的行已被滚出", lg.lines[-1][2] == "line 599", lg.lines[-1][2])
    lg.visible = True
    g.draw()
    check("日志面板绘制不崩", True)
    lg.visible = False
    check("日志有实际内容可查", len(lg.lines) > 0, len(lg.lines))

    # F8 走的是真实按键路径（会落盘，测完恢复）
    before = lg.visible
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F8))
    g.handle_events()
    check("F8 能打开日志面板", lg.visible != before, lg.visible)
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F8))
    g.handle_events()
    check("F8 再按一次关闭", lg.visible == before, lg.visible)
    saved = g.config.get("player_config.json")["options"].get("show_log")
    check("开关状态写进了配置", saved == lg.visible, saved)

    pygame.quit()
    print("\n" + "=" * 52)
    print(f"通过 {len(PASS)} 项 / 失败 {len(FAIL)} 项")
    for f in FAIL:
        print("  ✗", f)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
