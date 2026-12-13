"""局域网协议：UDP 公告包 + TCP 房间包。

两种传输入口，同一套 JSON 包体：
- **UDP**：一个报文一个包（自带边界），直接 utf-8 JSON，不额外加长度头。
- **TCP**：字节流要自己划界，用 4 字节大端长度 + JSON 负载（解决粘包/半包）。

所有包都有 `t`（类型）字段；`v` 为协议版本，版本不一致时房主拒绝握手，
避免新旧版本互相连上以后出现莫名其妙的字段缺失。
"""

import json
import struct

PROTOCOL_VERSION = 1

# ---------------------------------------------------------------- 包类型
# UDP
PKT_DISCOVER = "DISCOVER"      # 客户端 → 广播：局域网里谁开了房？
PKT_ROOM = "ROOM"              # 房主 → 客户端：房间公告（含人数 / 是否加密）
PKT_PING = "PING"              # 客户端 → 房主：测延迟
PKT_PONG = "PONG"              # 房主 → 客户端：原样带回时间戳

# TCP
PKT_HELLO = "HELLO"            # 客户端 → 房主：昵称 + 密码
PKT_WELCOME = "WELCOME"        # 房主 → 客户端：接纳，附带自己的 pid 与全员名单
PKT_REJECT = "REJECT"          # 房主 → 客户端：拒绝（密码错 / 满员 / 版本不符）
PKT_READY = "READY"            # 双向：某玩家切换准备状态
PKT_STATE = "STATE"            # 房主 → 全员：房间全量状态（名单 + 准备位 + 房主开始按钮）
PKT_LEAVE = "LEAVE"            # 双向：某人离开（客户端主动断开时只发不发都行，服务端靠 EOF 也能察觉）
PKT_START = "START"            # 房主 → 全员：开始游戏，全体切到加载场景（第三阶段）
PKT_START_DENIED = "START_DENIED"
PKT_RTP = "RTP"                # 客户端 → 房主：Ready_To_Play，本地地图已加载完
PKT_COUNTDOWN = "COUNTDOWN"    # 房主 → 全员：收齐 RTP，下发开局倒计时（秒）
PKT_COUNTDOWN_CANCEL = "CD_CANCEL"  # 房主 → 全员：倒计时期间有人掉线/退出，取消
PKT_HEARTBEAT = "HEARTBEAT"    # TCP 保活（与 UDP 的 PING 区分：那个是测延迟，这个只是证明还活着）
PKT_HEARTBEAT_ACK = "HEARTBEAT_ACK"

# ---- 第四阶段：对局内同步（全部走同一条 TCP 长连接，省一个洞、天然有序）
# 客户端 → 房主
PKT_INPUT = "IN"               # 高频：本地坐标 / 朝向 / 移动 / 开火姿态（约 20 Hz）
PKT_SHOT = "SHO"               # 事件：开了一枪（房主据此做伤害判定）
PKT_VITALS = "VIT"             # 低频：血量 / 污染 / 弹药变化时才发
PKT_PICK = "PICK"              # 事件：请求拾取某个掉落物（房主裁定归属）
PKT_DROP = "DRP"               # 客机丢弃通告：掉落物由客机本机生成，房主只建同号镜像并广播 inew
PKT_REGION = "REG"             # 低频：客户端切区域

# 房主 → 全员
PKT_SNAPSHOT = "SM"            # 高频：全员坐标 + 敌人坐标 + 血量（约 15 Hz）
PKT_EVENT = "EV"               # 事件：命中 / 击杀 / 掉落 / 拾取 / 出生
PKT_WORLD = "WORLD"            # 低频全量：当前区域的敌人与掉落物清单（开局 / 换区 / 周期校准）
PKT_DAMAGE = "DMG"             # 定向：某个远程玩家被怪物打了
PKT_ROSTER = "ROSTER"          # 开局 / 中途加入：编号 + 昵称 + 专属颜色

# ---- 中途加入（第六阶段）：对局已经开打，新玩家从局域网列表直接补进来 ----
PKT_MIDJOIN = "MJ"             # 房主 → 新玩家：当前区域 / 落点 / 阶段 / 难度 / 阵亡策略
PKT_MIDJOIN_REQ = "MJR"        # 玩家 → 房主：房间界面点「进入对局」，请把我放进正在进行的对局
PKT_JOINED_MAP = "JM"          # 新玩家 → 房主：我已经加载完当前地图，请推世界与名单

# ---- 第五阶段：准备阶段（集结区）/ 难度 / 机关同步 ----
# 上行用独立包类型（房主要通过 hooks 收到），下行全部走 EV 事件包，
# 复用同一条可靠有序的 TCP 连接，避免再多开一套分发：
#   EV k="begin"   房主 → 全员：准备阶段结束，进入正式推进
#   EV k="regall"  房主 → 全员：难度条件满足，所有人一起切到 reg 指定的区域
#   EV k="pz"      房主 → 全员：机关 solved 集合 + 占用表（全量，幂等）
#   EV k="mset"    房主 → 全员：房间设置（难度 + 阵亡处理）
#   EV k="chat"    房主 → 全员：一条聊天消息（含 pid / 名字 / 正文，房主已校验）
PKT_DOOR = "DOOR"              # 客户端 → 房主：我到了出口，请求前进
PKT_PZ_SOLVE = "PZS"           # 客户端 → 房主：我解开了某个机关（房主裁定后广播）
PKT_PZ_BUSY = "PZB"            # 客户端 → 房主：开始/结束操作某个机关（占用）
PKT_CHAT = "CHT"               # 客户端 → 房主：发一条聊天（房主查过字数/频率后广播）
PKT_REACTOR_OP = "ROP"      # 客户端 → 房主：反应堆控制台操作（拉杆/开关/引爆）


_HEADER = struct.Struct("!I")
MAX_FRAME = 1 << 20            # 单包上限 1 MB，防止异常长度把内存吃光


# ---------------------------------------------------------------- 打包 / 解包
def dumps(pkt):
    """dict → bytes（UDP 用）。"""
    if "v" not in pkt:
        pkt = dict(pkt)
        pkt["v"] = PROTOCOL_VERSION
    return json.dumps(pkt, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def loads(data):
    """bytes → dict；坏包返回 None，绝不抛异常（网络输入不可信）。"""
    try:
        pkt = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(pkt, dict) or "t" not in pkt:
        return None
    return pkt


def frame(pkt):
    """dict → 带长度前缀的 TCP 帧。"""
    body = dumps(pkt)
    return _HEADER.pack(len(body)) + body


def unpack(buf):
    """从缓冲区里尽可能多地切出完整帧。

    返回 (包列表, 剩余字节)。剩余字节要留在调用方继续拼接。
    """
    out = []
    while True:
        if len(buf) < _HEADER.size:
            break
        (length,) = _HEADER.unpack_from(buf, 0)
        if length <= 0 or length > MAX_FRAME:
            # 长度头被写坏：直接丢弃整个缓冲，等对端重连
            return out, b""
        end = _HEADER.size + length
        if len(buf) < end:
            break
        pkt = loads(buf[_HEADER.size:end])
        if pkt is not None:
            out.append(pkt)
        buf = buf[end:]
    return out, buf


def version_ok(pkt):
    return int(pkt.get("v", 0)) == PROTOCOL_VERSION
