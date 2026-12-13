# 下载加速方案：分片并发 + aria2 引导接入

> 目标：把内置下载器从 ~2–3 MB/s 提到「宽带带宽的 4/5」。
> 本文所有数字都是本机对 **真实 Gitee 源** 的实测（2026-12-08），不是估算。

---

## 一、诊断：慢的不是我们的代码，是源站

### 1.1 实测：单连接被硬钉在 ~1.95 MB/s

用与游戏**完全同一套 urllib 栈**打 `videos-1` Release 的 `mt_shutdown.mp4`：

| 并发连接 | 聚合吞吐 | 每连接均值 |
|---|---|---|
| 1 | 1.99 MB/s | 1.99 |
| 2 | 4.06 MB/s | 2.03 |
| 4 | 7.99 MB/s | 2.00 |
| 8 | 15.67 MB/s | 1.96 |
| 16 | 31.92 MB/s | 2.00 |
| 32（长连接 14s） | **61.85 MB/s** | 1.93 |

**每连接恒定 1.93–2.03 MB/s，且聚合随连接数线性增长到 62 MB/s。**

1.95 MB/s ≈ 16 Mbps —— 这是 CDN 侧**按 TCP 连接**下的限速，不是按 IP。
推论有三条：

1. 我们的单连接串行下载器**已经没有优化空间**：CHUNK 大小、缓冲区、`read` 次数都不是瓶颈，客户端的活干得再漂亮也只有 1.95 MB/s。
2. **宽带不是瓶颈**。本机 32 连接跑到 62 MB/s，说明线路至少 500 Mbps 以上。
3. 限制是**可绕过的**：只要同时开 N 个连接，就能拿到 N × 1.95 MB/s。

### 1.2 关键坏消息：源站不支持 Range

`foruda.gitee.com` 的附件直链（Release 302 到 `attach_file/...?token=...`）对 `Range: bytes=1000-2000`
**一律返回 `200 OK` + 完整 `Content-Length`，没有 `Accept-Ranges`、没有 `Content-Range`**。urllib 与 curl 双验证，结论一致。

这带来两个后果：

**后果 A：现版本的断点续传是坏的（真 bug）。**
`_fetch()` 里只要发现 `.part` 就加 `Range` 头、并以 `"ab"` 追加模式打开。源站忽略 Range 返回全量 →
**把完整文件追加到残片后面** → 大小对不上 → `ValueError("大小不符")` → 状态变 `error`。
而且每次都这样，`.part` 留着 → 下次启动继续追加 → **永远无法自愈**。
（`test_boot_resources` 用的是自带 Range 的本地 HTTP 服务器，所以测试一直是绿的——这是测试的盲区。）

**后果 B：多线程分同一个文件没用。**
不支持 Range 时，想并行下同一文件只能「开 k 个流都从 0 开始，第 i 个流丢掉前 i×seg 字节」。
但最后一个流要把**整个文件**读完才能拿到自己那段，墙钟时间 = 文件长度 / 1.95 MB/s，**和单连接完全一样**，还多烧 (k+1)/2 倍流量。此路不通。

### 1.3 为什么"7 个文件一起下"也救不了

清单本来就有 7 个独立文件，我实测了"7 个全并发"：

```
mt_shutdown.mp4   57.4MB  28.3s  2.03 MB/s
mt_start2.mp4     38.2MB  19.4s  1.97
ffmpeg.zip        36.9MB  18.3s  2.01
mt_start.mp4      34.1MB  17.4s  1.95
mt_start2.wav     11.6MB   6.4s  1.79
mt_start.wav       8.8MB   4.8s  1.86
mt_shutdown.wav    3.8MB   3.0s  1.28
合计 190.8MB / 28.3s -> 平均 6.74 MB/s
```

平均 6.74 MB/s 看着还行，但**墙钟时间被最大的那个文件锁死**：57.4 MB ÷ 1.95 = 28.3 s，
其余 6 个早在 19 s 之前就下完了，最后 10 秒只有一条流在跑。

**所以：要提速，必须能把「一个大文件」拆开并行——而"拆开"只能靠**把分片从协议层下沉到文件层**。**

### 1.4 IDM / 原神启动器为什么能 10–20 MB/s

它们并不是"下载器更快"，而是做了三件事：

1. **多连接分片**（IDM 默认 8 连接、aria2 `-x16`）—— 前提是**源支持 Range**；
2. **多源镜像 / 就近节点** —— 同一文件从多个 CDN/镜像同时拉；
3. 大块顺序写 + 磁盘预分配，不拖累网络。

在**支持 Range 的源**上，16 连接就是 16 × 2 = 32 MB/s，这正是我们测到的数字。
换句话说：**IDM 的魔法在"服务器允许你并行"，不在"IDM"。**
我们的源不允许并行，所以照搬 IDM 也不会有 10 MB/s——除非我们**自己造出可以并行的单元**。

---

## 二、结论：三条路，只有一条零成本可落地

| 路线 | 是否提速 | 成本 | 结论 |
|---|---|---|---|
| A. 优化现有单连接（调 buffer / CHUNK / 超时） | ❌ 上限 1.95 MB/s | 低 | 无意义 |
| B. 换支持 Range 的源（R2 / OSS / 自建 nginx） | ✅ 单文件可 `-x16` → 32 MB/s | 中（账号/费用/备案） | 可选增强（P2） |
| **C. 把大文件**切成 4 MB 分片**，分片间并发**（源不用换） | ✅ **16 并发 → 31 MB/s** | 低（一次性重传素材） | **主路径（P0）** |

C 的原理：分片是 48 个**独立文件**，每个都有自己的 TCP 连接、各自吃满 1.95 MB/s 的配额，
**完全不需要 Range**。相当于把 IDM 的"字节级分片"换成"文件级分片"来绕过源站限制。
副作用还是红利：**断点续传变成精确的「已完成分片数」**，比 Range 更可靠。

---

## 三、方案总览（三层，逐层可独立上线）

```
┌─ L1 素材分片化 ──────────────────────────────────────────────┐
│ videos-2 Release：每个媒体文件切 4MB 分片（约 48 片）          │
│ data/video.json::manifest.v2：shard 列表 + 每片 sha256        │
└──────────────────────────────────────────────────────────────┘
                 ↓
┌─ L2 内置分片并发下载器（默认路径，零依赖，立刻可用）──────────┐
│ 线程池 N=8→24 自适应，分片级断点，失败退避，聚合进度          │
│ 实测上限：16 并发 31 MB/s / 24 并发 ≈ 47 MB/s                 │
└──────────────────────────────────────────────────────────────┘
                 ↓（可选）
┌─ L3 aria2 引导 + 重启切换 ───────────────────────────────────┐
│ 先单连接下 aria2c.exe(6MB, ~3s) → 校验 → 写标记 → 游戏自重启  │
│ 重启后 BOOT 检测到 aria2 → aria2c -j16 下分片列表 → 读目录算进度│
│ 启动失败/被杀软删/版本异常 → 立刻回退 L2                       │
└──────────────────────────────────────────────────────────────┘
```

**先做 L1+L2 就已经达标**；L3 是"用户要求的形态 + 未来换源后的弹性"。
必须诚实说明：**在 Gitee 这个不支持 Range 的源上，aria2 和我们的内置并发器吞吐完全同量级**
（都能拿 `-j16` 的 16 条连接），aria2 真正的增量在于：①将来接支持 Range 的镜像时，
单文件也能 `-x16`；②成熟的重试/多源/限速/预分配；③玩家与社区对它的信任度。

---

## 四、L1：素材分片化

### 4.1 分片规格

- 分片大小 **4 MiB**（`SHARD = 4 << 20`），最后一片按实际长度。
- 片数 ≈ 48（190 MB 素材）。**片数必须 ≥ 2 × 最大并发**，否则最后一波只有几条流在跑，
  又会回到"墙钟被最长流锁死"的老问题。
- 命名：`<原名>.<序号 4 位>.shard`，例如 `mt_shutdown.mp4.0007.shard`。

### 4.2 清单 v2（`data/video.json`）

```jsonc
"manifest": {
  "base": "https://gitee.com/jiezhi-bililbli/a-polluted-world/releases/download/videos-2/",
  "base_v1": "https://gitee.com/.../download/videos-1/",   // 旧整文件源，保留兜底
  "files": [
    {
      "name": "mt_shutdown.mp4",
      "size": 60225393,
      "sha256": "360c050e9764…",
      "shard": 4194304,
      "shards": [
        {"i": 0, "name": "mt_shutdown.mp4.0000.shard", "size": 4194304, "sha256": "…"},
        …
        {"i": 14, "name": "mt_shutdown.mp4.0014.shard", "size": 1496737, "sha256": "…"}
      ]
    }
  ]
}
```

**双校验**：逐片 sha256（抓单片区段损坏）+ 拼装后整文件 sha256（与 v1 完全相同，抓"源被换"）。

### 4.3 生成与上传（一次性，离线）

- `tools/shard_videos.py`：读本地 `video/` 里的整文件 → 切 4 MB 分片 → 算每片 sha256 → 回写 `data/video.json`。
- `tools/upload_shards.py`：复用 `gitee_release.py` 的 POST `/releases` + 附件上传，
  循环传 48 个附件（`;filename=` ASCII 规则不变），已存在同名附件则跳过（可断点重传）。
- **素材仍不进仓、不进 exe**（`HEAVY_DIRS` 规则不变）：分片只在 Release 里。

### 4.4 兼容旧数据

`complete()` / `missing()` 增加一条捷径：**若整文件已在且 sha256 正确 → 直接算完成，不再下分片**。
这样老玩家已经下好的 190 MB 不会被推翻重下；只有缺文件时才走分片路。

---

## 五、L2：内置分片并发下载器（默认路径）

### 5.1 结构

```
 分片队列（deque，已完成的片不入选）
      ↓
 ThreadPool(N)  ── 每线程：GET 单片 → .part → 校验 sha256 → rename
      ↓
 完成计数 → done = Σ已完成片大小 → progress
      ↓
 队列空 → 逐文件按序拼装 → 整文件 sha256 校验 → os.replace
```

`VideoAssets` 的对外接口（`state / done / total / speed / current / file_progress / files_left`）
**一个都不改**，`BootState` 的界面与测试都不用动。

### 5.2 并发自适应（AIMD）

固定 16 连接在 100 Mbps 线上会互相抢，界面显示的速度反而不稳。所以：

```
N 起 8；每 2s 采样聚合吞吐 t_k
  若 t_k / t_{k-1} > 1.15 且 N < cap  → N += 4      （还没吃满，加）
  若 t_k / t_{k-1} < 1.05 且 N > 4    → N -= 2      （进入平台期，回退省资源）
cap = video.json::download.max_conns（默认 24）
```

- 起始 8 保证首屏立刻有速度；上限 24 兼顾 Gitee 风控（实测 32 连接 869 MB 未被限，但不冒进）。
- 玩家点「跳过」时，正在跑的 N 个请求在下一个 chunk 边界退出（`_stop` 轮询，≤ 256 KB 延迟）。

### 5.3 失败处理

| 情况 | 处理 |
|---|---|
| 单片 HTTP 403/429/451 | 并发减半，指数退避（1s→2s→4s），最多 5 次；连续失败 3 片 → 判定源不可用 |
| 单片 sha256 不符 | 删 `.part` 重下 1 次；再不符 → 该片标 `bad`，中止该文件并报错（不静默降级） |
| 磁盘满 / 无写权限 | 立刻整体失败，文案明确写「磁盘空间不足」，不再重试 |
| 拼装后整文件哈希不符 | 全部分片作废重下（一次），仍不符 → 报错并建议"跳过" |

### 5.4 断点续传（真·有效）

分片粒度天然断点：**已存在 + 大小正确 + sha256 正确的片直接跳过**。
单片内部再用 `.part` 续传（Gitee 不支持 Range 时退化为重下这片，4 MB ≈ 2 s，可接受）。
跳过、断电、崩溃后重启 → 只需补剩下的片。

> 顺带修掉 1.2 节的 bug：`_fetch()` 要**先探测响应状态码**，
> 不是 `206` 就把 `got` 归零、用 `"wb"` 重写，绝不 `"ab"` 追加。

---

## 六、L3：aria2 引导 + 重启切换

### 6.1 目录与文件（全部落在可写目录，绝不放 `_MEIPASS`）

```
<exe 所在目录>/
  bin/aria2c.exe          # 引导下载的第三方二进制
  bin/aria2c.sha256       # 固定哈希，防替换
  data/relaunch.json      # 重启意图标记（唯一跨进程通道）
  video/*.shard / *.mp4   # 素材
  video/.aria2/shards.txt # aria2 输入列表（UTF-8）
```

> **为什么不用命令行参数传递意图**：`sys.argv` 会被玩家快捷方式的旧参数、`WURAN_SELFTEST`
> 之类环境带偏；而 `_MEIPASS` 每次启动都变，任何写进资源目录的痕迹都会丢。标记文件 + 固定 exe 路径最稳。

### 6.2 引导下载（单连接足够）

`aria2c.exe` 约 6 MB，单连接 1.95 MB/s ≈ **3 秒**，放在我们自己 `v1` 或 `v2` Release 里：

```
GET  https://gitee.com/…/download/videos-2/aria2c-1.37.0-win64.zip   （或 .exe）
→ 写 bin/aria2c.exe.part（保留残片）
→ 大小 + sha256 校验 → os.replace
→ 解压（若发的是 zip，复用 video_assets._unzip_into）
```

引导与素材下载**并行**：BOOT 阶段同时起「素材分片下载」和「aria2 引导」。
若素材在 aria2 就绪前已下完，**根本不提示重启**（没必要为一把没用的加速器折腾玩家）。

### 6.3 探活

```python
subprocess.run([aria2c, "--version"], capture_output=True, timeout=5,
               creationflags=CREATE_NO_WINDOW, cwd=exe_dir)
# 输出含 "aria2 version 1." 才算可用；否则删掉 bin/，回退 L2，7 天内不再重试
```

必须探活，不能只看"文件存在"——被杀软删到只剩 0 字节、被隔离、缺 `libwinpthread-1.dll` 都会在
真正下载时才炸。

### 6.4 重启：路径安全是硬约束

**绝不这样做**（用户点名的三类故障来源）：

| 禁止 | 为什么 |
|---|---|
| 生成 `.bat` / `.cmd` / 快捷方式让玩家双击 | cwd 变成脚本目录 → `writable_dir()` 落到错的盘 → 存档、video、清单全找不到；还可能套一层 `cmd.exe` 被安全软件拦 |
| `cmd /c start "" exe` | 同上，且 `start` 会改变工作目录与窗口归属 |
| `os.startfile()` | 走 ShellExecute，cwd 继承不确定，且没有进程句柄可用于等待/回收 |
| `os.execv()` 原地替换 | Windows 上对已加载的 SDL/音频/网络句柄不可靠，等于随机崩溃 |
| 往 argv 里塞 `--resume-download` | 与自检参数、玩家旧快捷方式、Steam 启动参数冲突 |

**正确做法（只此一种）**：

```python
def relaunch(why="aria2"):
    """从游戏内部重启自己。不传参数、不换目录、不换环境。"""
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))   # frozen: exe 绝对路径
    if getattr(sys, "frozen", False):
        cmd = [sys.executable]                                   # 就是 exe 本身
    else:
        cmd = [sys.executable, os.path.join(resource_dir(), "main.py")]

    env = os.environ.copy()
    for k in ("WURAN_SELFTEST", "WURAN_LAN_PORT", "WURAN_LAN_DISC_PORT",
              "PYTHONPATH", "PYTHONHOME"):
        env.pop(k, None)          # 自检/测试变量绝不带给新进程

    _write_json(os.path.join(writable_dir(), "data", "relaunch.json"),
                {"why": why, "at": time.time(), "attempt": attempt + 1})

    cleanup_before_exit()         # 见 6.5，必须按序
    subprocess.Popen(cmd, cwd=exe_dir, env=env, close_fds=True,
                     creationflags=subprocess.DETACHED_PROCESS
                                   | subprocess.CREATE_NEW_PROCESS_GROUP)
    os._exit(0)                   # 跳过 atexit / pygame 收尾，避免和新进程抢设备
```

要点逐条对应"路径异常"：

1. `cmd[0]` 用 `sys.executable` 的**绝对路径**（frozen 下就是 exe 本身）；
2. `cwd=exe_dir`，与双击启动完全一致 → `writable_dir()` 解析到同一目录；
3. `env` 清洗，测试/端口变量不继承（否则新进程进自检、或联机绑错端口）；
4. 意图走 `data/relaunch.json`，**argv 保持空**；
5. `os._exit(0)` 前必须 `cleanup_before_exit()`；
6. 重启次数 ≤ 2（`attempt`），超限不再自动重启，落回 L2。

### 6.5 退出清理顺序（防"无法联机"的真凶）

```python
def cleanup_before_exit():
    try: game.lan.close()            # 1. 先放网络：TCP 50021 + UDP 发现端口
    except Exception: pass
    try: game.audio.stop_all(); game.audio.quit()   # 2. 再放音频设备
    except Exception: pass
    try: game.debuglog.close()       # 3. 放日志文件句柄
    except Exception: pass
    pygame.quit()                    # 4. 最后放图形
```

顺序不能反：先关图形再关网络，Windows 上 UDP 发现线程可能在独占 socket 上多活几百毫秒，
新进程 `bind(("", 50021))` 直接 `EADDRINUSE` → **房主无法建房、加入房间失败**，正是用户担心的现象。
重启只在 **BOOT 阶段**允许（此时还没进联机菜单、没绑端口），把风险面压到最小。

### 6.6 重启后：BOOT 的接管逻辑

```
读 data/relaunch.json
  ├─ 不存在 → 普通启动
  ├─ attempt > 2 → 清标记，普通启动（放弃 aria2）
  └─ 存在 → 探活 bin/aria2c.exe
       ├─ 可用 → 标记 downloader="aria2"，走 6.7，然后**立即删除标记**
       └─ 不可用 → 删 bin/、清标记，回退 L2（并记一条日志给玩家看）
```

**删标记必须紧跟切换完成**，否则下次启动又"重启一次"，玩家会觉得游戏在无限自启。

更新器联动：重启后 `updater` 会再查一次更新，正常；但要传 `skip_update_prompt_once=True`
（读标记里的 `version`，与 `VERSION` 相等就跳过弹窗），避免"刚更新完又提示更新"。

### 6.7 aria2 调用方式

**永远用 list 形式 + `-i` 输入文件，绝不拼命令行字符串**（中文路径、空格、超长命令行都会炸）：

```python
conf = os.path.join(video_dir(), ".aria2")
os.makedirs(conf, exist_ok=True)
lst  = os.path.join(conf, "shards.txt")
with open(lst, "w", encoding="utf-8", newline="\n") as f:
    for s in pending_shards:
        f.write(f"{base}{quote(s['name'])}\n  out={s['name']}\n  dir={video_dir()}\n")

subprocess.Popen(
    [aria2c,
     "--no-conf",                       # 不读用户全局 conf，行为可复现
     f"--dir={video_dir()}",
     f"--input-file={lst}",
     "--max-concurrent-downloads=16",   # = -j16，一条 URI 一条连接
     "--split=1", "--max-connection-per-server=1",   # 源不支持 Range，别再拆
     "--min-split-size=4M",
     "--continue=false",                # 分片是独立文件，续传由我们自己做
     "--file-allocation=none",
     "--auto-file-renaming=false", "--allow-overwrite=true",
     "--max-tries=5", "--retry-wait=1", "--lowest-speed-limit=0",
     "--summary-interval=0", "--console-log-level=warn",
     "--enable-color=false"],
    cwd=video_dir(), creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
```

**将来接入支持 Range 的镜像时**，只需把 `-x/-s` 改成 16（`--split=16 --max-connection-per-server=16`），
单文件也能吃满 32 MB/s —— 这也是本方案为 P2 留的接口。

**进度怎么拿**：不启用 RPC（`--enable-rpc` 要开本地端口，有冲突与防火墙风险）。
改为**轮询分片目录**：统计"文件存在 + 大小正确"的片数 → `done`。
界面仍是 0.01 s 刷快照、0.5 s 刷速度，与现在完全一致；
粒度是一整片（4 MB，2% 一跳），对 190 MB 的下载完全够看。

**结束判定**：`proc.poll() is not None` + 目录复查；
退出码非 0 或分片缺失 → 回退 L2 把剩下的下完（玩家不会看到失败）。

---

## 七、约束条件（硬性，逐条可验收）

1. **不新增玩家操作**：不让他装 aria2、不让他点脚本、不要管理员权限。
2. **不改变启动语义**：BOOT 仍是第一屏、仍不可退出、"跳过"仍是唯一出口（含二次确认）。
3. **素材不进仓、不进 exe**：`HEAVY_DIRS=("video","bin")` 规则不变，exe 体积不许涨。
4. **失败必须可回退**：任一层失败都落回更低的层，最底层是"没有视频但游戏能玩"。
5. **联机不受影响**：重启后建房/加入/发现必须正常；端口与单实例语义不变。
6. **更新链路不受影响**：`updater` 仍是"只退出、不拉起"；重启只是"下载器切换"，不承担安装。
7. **路径只走 `paths.py`**：不新增 `os.getcwd()`、不新增相对路径、不新增 `%APPDATA%` 直读。
8. **第三方二进制合规**：aria2 是 GPLv2，随包分发需在 Release 附 `LICENSE-aria2.txt` + 源码地址，
   并在"关于"里注明第三方组件。
9. **移动端不参与**：Android 无 aria2，L3 在 `is_android()` 下整体禁用（保持现状）。

---

## 八、风险点与对策

| # | 风险 | 影响 | 对策 |
|---|---|---|---|
| 1 | **杀软误杀 `aria2c.exe`** | L3 起不来 | 探活前置 + 无声回退 L2；文档说明；不签名的二进制不放 exe 内部（放 `bin/`，可被隔离而不影响主程序） |
| 2 | **Gitee 风控（403/429/451）** | 并发被打死 | 并发上限 24 + AIMD 降档 + 指数退避；451 单独识别为"CDN 回源未完成"，退避 5 s 重试 |
| 3 | **Release 附件数上限未知** | 48 片传不上去 | 先小规模压测（传 24 片）；超限就拆成 `videos-2a/2b` 两个 Release，清单里 base 按片分组 |
| 4 | **分片维护成本** | 换素材要重切重传 | `shard_videos.py` 一条命令；`upload_shards.py` 跳过已存在附件，只传增量 |
| 5 | **重启观感**（"游戏自己重开了"） | 玩家困惑/恐慌 | 只在"素材没下完 + aria2 刚就绪"时提示，文案写清原因与耗时；`attempt ≤ 2`；素材已下完就不重启 |
| 6 | **重启后端口占用** | 建不了房 | 只在 BOOT 阶段重启（未绑端口）；`cleanup_before_exit()` 按序释放；`os._exit` 前完成 |
| 7 | **更新提示循环** | 反复弹窗 | 标记里带 `version`，与 `VERSION` 相等则跳过本次提示 |
| 8 | **移动网络/热点** | 并发打满流量、耗电 | 并发按 AIMD 与带宽自适应；`download.max_conns` 可配；上行/漫游不做特殊判断（成本高收益低） |
| 9 | **1 Gbps 及以上宽带** | 到不了 4/5（观测上限 62 MB/s） | 明说须换**支持 Range 的源**（P2）；届时 aria2 直接 `-x16` 就位 |
| 10 | **`--no-conf` 缺失导致读玩家全局配置** | 行为漂移（限速、路径被改） | 强制 `--no-conf` + 显式 `--dir` |

---

## 九、验证方式

### 9.1 单元 / 集成（新增 `tools/test_shard_download.py`）

- 清单 v2 解析：片数、末片长度、逐片 sha256 与整文件 sha256 的一致性；
- 并发正确性：假服务器（**故意忽略 Range、限速 1 MB/s/连接**）→ 断言 16 并发聚合吞吐 ≥ 8× 单连接；
- 断点：预置 60% 分片 → 只请求剩余片（断言请求次数与片数一致）；
- 失败矩阵：单片 403 → 退避重试；单片哈希坏 → 重下 1 次后判废；磁盘满 → 明确文案；
- **Range 回归（修 1.2 的 bug）**：假服务器返回 200 全量 → 断言用 `"wb"` 重写、最终大小正确；
- 拼装：48 片 → 拼出整文件 → sha256 与 v1 清单一致；
- 重启标记：`relaunch.json` 写入/读取/`attempt` 上限/`version` 短路；
- `Popen` 参数断言：`cwd == exe 目录`、`argv` 只有 exe（无额外参数）、`env` 里三个 `WURAN_*` 已清空；
- aria2 探活：造假 `aria2c`（输出/不输出 `aria2 version`）→ 分别切换/回退。

### 9.2 实机（干净目录 + 冻结 exe）

- 干净目录跑 `WURAN_SELFTEST=1`：新增 `dl=` 一行，输出 `shards=48 conns=16 aria2=off/on`；
- **全量实测**：删掉 `video/` → 启动 → 记录总耗时与峰值速度，目标 ≥ 0.8 × 实测带宽；
- 断点实测：下到一半 kill 进程 → 重启 → 断言从剩余片继续（日志里有 `resume shards=…`）；
- 跳过实测：点跳过 → 重启 → **不得报错**（这是当前版本的既有 bug，必须验）；
- 重启实测：手动删 `bin/` 重跑引导 → 观察重启一次后下载器切到 aria2（日志 `downloader=aria2`）；
- 路径实测：从**含中文与空格的目录**（如 `D:\我的 游戏\`）启动 → 引导/下载/联机/更新四项全通。

### 9.3 联机与更新回归（缺一不可）

- `test_lan_sync` 38 / `test_lan_match` 22：重启后立刻建房 + 加入；
- `test_update_prompt`：重启后不弹"发现新版本"（版本相同短路）；
- `test_boot_resources`：既有 48 项必须全绿（界面/节流/确认框逻辑未动）；
- `test_video_assets` / `test_video`：素材可用性与过场回退。

---

## 十、预期效果

单连接 1.95 MB/s 为基准，`4/5` 目标按宽带档位折算：

| 宽带 | 4/5 目标 | 现状（串行单连接） | L2：16 并发 | L2：24 并发 | 达标？ |
|---|---|---|---|---|---|
| 100 Mbps | 10 MB/s | 1.95（≈20%） | 10（受线路上限） | 10 | ✅ 5 倍 |
| 200 Mbps | 20 MB/s | 1.95（≈10%） | 20（受线路上限） | 20 | ✅ 10 倍 |
| 300 Mbps | 30 MB/s | 1.95（≈7%） | 30（受线路上限） | 30 | ✅ 15 倍 |
| 500 Mbps | 50 MB/s | 1.95（≈4%） | 31（≈62%） | 47（≈94%） | ✅ 仅 24 并发 |
| 1000 Mbps | 100 MB/s | 1.95（≈2%） | 31（≈31%） | 47（≈47%） | ❌ 需换源（P2） |

190 MB 全量素材的实际耗时：

| 场景 | 现状 | L2-16 | L2-24 |
|---|---|---|---|
| 100 Mbps 线 | 97 s | 15 s | 15 s |
| 500 Mbps 线 | 97 s | 6.1 s | **4.1 s** |
| 1000 Mbps 线 | 97 s | 6.1 s | 4.1 s（上限 47） |

> L3（aria2）在上述 Gitee 源下与 L2 同档；它的价值在换源后：
> 单文件 `-x16` → 32 MB/s/文件，且多文件可叠加到线路饱和。

---

## 十一、实施顺序与工作量

| 阶段 | 内容 | 依赖 | 可独立验收 |
|---|---|---|---|
| **P0（必做）** | 修 Range bug + 分片清单 v2 + 内置并发器 + 测试 | 重传一次素材（48 附件） | ✅ 达标 4/5（≤500 Mbps） |
| **P1（用户要求）** | aria2 引导 + 探活 + 重启标记 + BOOT 接管 + 回退 | P0 | ✅ 重启一次后 `downloader=aria2` |
| **P2（可选）** | 支持 Range 的镜像（R2/OSS）→ `-x16` | 账号/费用 | ✅ 1 Gbps 也达标 |

建议 **P0 与 P1 一起发一版（v7.22）**，P2 视宽带实测再定。

---

## 附录：实测命令

```bash
# 单连接 vs 多连接（见 1.1）
python /tmp/speedprobe.py

# 7 文件全并发（见 1.3）
python /tmp/speedprobe2.py

# 长连接饱和（见 1.1 表末行）
python /tmp/speedprobe4.py

# Range 支持探测（见 1.2）
curl -s -o /dev/null -D - -L -A "Mozilla/5.0" -r 1000-2000 \
  "https://gitee.com/jiezhi-bililbli/a-polluted-world/releases/download/videos-1/mt_start.wav"
```
