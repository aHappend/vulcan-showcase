"""manchester 参考模型（订单 20261226-896c3a），按 spec/architecture.md 写，不看 RTL。

- tx_wave:     §4 发送器，帧内每拍的 (tx_line, tx_half)，以及 tx_ready 的时刻
- loop_trans:  §6 回环 + 翻转：一帧在线上的跳变（相对帧起点 S 的整数拍）
- peer_trans:  §5.1 仿真对端：理想波形在整数时刻采样得到的跳变
- Receiver:    §5.3 接收器，逐沿规则（帧结束 -> 超时 -> 跳变 -> 起始），事件驱动但与逐沿等价
- Top:         §7 顶层寄存器、缓冲、帧记录、计数器、拒绝
全部为纯 Python，不依赖 cocotb，可单独运行自检（python3 mc_selfcheck.py）。
"""
from fractions import Fraction
import math

MASK32 = (1 << 32) - 1
MASK64 = (1 << 64) - 1


# ---------------------------------------------------------------- 帧的位
def frame_bits(data):
    """位 0 为起始位 1；位 8j+i+1 为第 j 字节第 i 位（LSB 先）。"""
    v = [1]
    for b in data:
        for i in range(8):
            v.append((b >> i) & 1)
    return v


def thresholds(D):
    """§5.2 的整数门限。"""
    return (3 * D + 3) >> 2, (5 * D + 3) >> 2, (5 * D) >> 1


# ---------------------------------------------------------------- §4 发送器
def tx_halves(D, nbits):
    """每个半位相对 S 的起止拍 [start, end)：半位 2k 为 [kD, kD+H0)，2k+1 为 [kD+H0, (k+1)D)。"""
    H0 = D // 2
    out = []
    for k in range(nbits):
        out.append((k * D, k * D + H0))
        out.append((k * D + H0, (k + 1) * D))
    return out


def tx_expect(D, data, t):
    """帧内偏移 t（沿 S+t 之后的值）上 (active, line, half)；帧外 (0, 0, None)。"""
    v = frame_bits(data)
    B = len(v)
    if t < 0 or t >= B * D:
        return 0, 0, None
    k, w = divmod(t, D)
    H0 = D // 2
    if w < H0:
        return 1, 1 - v[k], 2 * k
    return 1, v[k], 2 * k + 1


def tx_ready_low_span(a, D, N):
    """接受沿 a 后 tx_ready 为 0 的“沿之后”值区间 [a, a+(B+3)D-2]（含两端）。

    spec §4：沿 a+1 … S+(B+3)D-2 采到 0（采到 = 前一沿之后的值），S = a+1。"""
    B = 8 * N + 1
    return a, a + (B + 3) * D - 2


# ---------------------------------------------------------------- §6 回环 + 翻转
def flip_set(flips, nhalves):
    """flips: 8 个 (pos, en)。返回实际被翻的半位集合（同一位置只翻一次，>= 2B 的忽略）。"""
    s = set()
    for pos, en in flips:
        if en and 0 <= pos < nhalves:
            s.add(pos)
    return s


def loop_levels(D, data, flips):
    """回环里一帧每个半位的电平（已按翻转取反）。"""
    v = frame_bits(data)
    lv = []
    for k, b in enumerate(v):
        lv.append(1 - b)
        lv.append(b)
    for h in flip_set(flips, len(lv)):
        lv[h] ^= 1
    return lv


def loop_trans(D, data, flips):
    """回环里一帧的跳变 [(t, 新电平)]，t 相对 S（沿 S+t 之后的值第一次是新电平）。帧前后线为低。"""
    lv = loop_levels(D, data, flips)
    spans = tx_halves(D, len(lv) // 2)
    out = []
    prev = 0
    for (s, _e), l in zip(spans, lv):
        if l != prev:
            out.append((s, l))
            prev = l
    if prev != 0:
        out.append((spans[-1][1], 0))
    return out


# ---------------------------------------------------------------- §5.1 仿真对端
def ceil_frac(x):
    return -((-x.numerator) // x.denominator)


def peer_trans(data, P, t0, prev_level=0):
    """理想波形（位时间 P、起点 t0，均为 Fraction）在整数沿采样后的跳变 [(沿, 新电平)]。

    理想时刻 t 的跳变在沿 ceil(t) 被看到（区间左闭右开）。返回 (跳变表, 帧结束的理想时刻)。"""
    v = frame_bits(data)
    out = []
    prev = prev_level
    for k, b in enumerate(v):
        for half, lvl in ((0, 1 - b), (1, b)):
            t = t0 + k * P + (P / 2 if half else 0)
            if lvl != prev:
                out.append((ceil_frac(t), lvl))
                prev = lvl
    tend = t0 + len(v) * P
    if prev != 0:
        out.append((ceil_frac(tend), 0))
    return out, tend


# ---------------------------------------------------------------- §5.3 接收器
class Receiver:
    """§5.3 的逐沿规则。feed() 按沿号递增给跳变；finish() 推进到所有帧结束。

    输出 frames: [{"bytes": [...], "n": n, "r": r, "inv": 本帧提交的无效码元, "start": 起始沿, "end": 结束沿}]
    以及 events: [(沿, "byte"|"inv"|"end", 值)]（判定沿，供逐拍时序之外的顺序核对）。
    div_at(e) 给出沿 e 上 rx_div 的值（帧起始时锁存）。"""

    def __init__(self, div_at):
        self.div_at = div_at if callable(div_at) else (lambda e, d=div_at: d)
        self.state = "IDLE"
        self.frames = []
        self.events = []
        self.invalid = 0
        self.last_x = 0

    # -- 一位提交
    def _commit(self, e, bit, invalid):
        if invalid:
            self.invalid += 1
            self.cur["inv"] += 1
            self.events.append((e, "inv", 1))
        self.sr |= (bit & 1) << self.r
        self.r += 1
        if self.r == 8:
            self.cur["bytes"].append(self.sr)
            self.events.append((e, "byte", self.sr))
            self.n += 1
            self.r = 0
            self.sr = 0

    def _step(self, e, tr):
        """沿 e 的处理；tr 为 None 或该沿的新电平。"""
        if self.state == "FRAME" and e - self.L == self.E:
            self.cur.update(n=self.n, r=self.r, end=e)
            self.frames.append(self.cur)
            self.events.append((e, "end", (self.n, self.r)))
            self.state = "IDLE"
        if self.state == "FRAME" and e - self.A == self.TI:
            if self.P == 2:
                self._commit(e, 0, True)
            else:
                self.P += 1
            self.A += self.D
        if self.state == "FRAME":
            if tr is not None:
                self.L = e
                d = e - self.A
                if d >= self.T:
                    assert d < self.TI, f"模型内部错误：d={d} >= TI={self.TI} at e={e}"
                    for _ in range(self.P):
                        self._commit(e, 0, True)
                    self._commit(e, tr, False)
                    self.A = e
                    self.P = 0
        else:
            if tr == 1:
                self.state = "FRAME"
                self.A = self.L = e
                self.P = 0
                self.r = 0
                self.sr = 0
                self.n = 0
                self.D = self.div_at(e)
                self.T, self.TI, self.E = thresholds(self.D)
                self.cur = {"bytes": [], "inv": 0, "start": e, "D": self.D}

    def _advance_to(self, e_lim):
        """处理 e < e_lim 的无跳变事件（超时、帧结束）。"""
        while self.state == "FRAME":
            nxt = min(self.A + self.TI, self.L + self.E)
            if nxt >= e_lim:
                return
            self._step(nxt, None)

    def feed(self, trans):
        for e, lvl in trans:
            if lvl == self.last_x:
                continue  # 不是跳变
            self._advance_to(e)
            self._step(e, lvl)
            self.last_x = lvl

    def finish(self):
        self._advance_to(1 << 62)
        return self.frames


def rx_loop_frame(D, data, flips):
    """回环里一帧经接收器的结果（接收器从 IDLE 开始，§6/§7 的论证：上一帧已结束）。"""
    rx = Receiver(D)
    rx.feed(loop_trans(D, data, flips))
    frames = rx.finish()
    return frames, rx.invalid


# ---------------------------------------------------------------- INJECT 保证条件
def flips_guaranteed(N, flips):
    """合同 INJECT 的四个条件是否同时成立；成立时返回被翻的位集合，否则 None。"""
    B = 8 * N + 1
    en = [(p, e) for p, e in flips if e]
    pos = [p for p, _ in en]
    if len(set(pos)) != len(pos):
        return None
    for p in pos:
        if not (2 <= p <= 2 * B - 3):
            return None
    bits = [p // 2 for p in pos]
    if len(set(bits)) != len(bits):
        return None
    sb = sorted(bits)
    for a, b in zip(sb, sb[1:]):
        if b - a < 2:
            return None
    return set(bits)


def guaranteed_expect(data, flipped_bits):
    """保证条件下：字节数不变，被翻的位记 0，其余不变；无效码元 = 翻转个数。"""
    out = list(data)
    for k in flipped_bits:
        j, i = divmod(k - 1, 8)
        out[j] &= ~(1 << i) & 0xFF
    return out, len(flipped_bits)


# ---------------------------------------------------------------- §7 顶层
REG = dict(ID=0x00, VERSION=0x01, CTRL=0x20, DIV=0x21, TX_DATA=0x22, TX_START=0x23, CLEAR=0x24,
           STATUS=0x30, TX_LEVEL=0x31, RX_DATA=0x32, RX_LEN=0x33, RX_LEVEL=0x34, LAST_REJ=0x35,
           TX_DIV_ACTIVE=0x36, CNT_TX_FRAMES=0x40, CNT_RX_FRAMES=0x41, CNT_INVALID=0x42,
           CNT_START_REJ=0x43, CNT_TX_OVF=0x44, CNT_RX_DROP=0x45, CNT_RXD_UNDER=0x46,
           CNT_RXL_UNDER=0x47, CNT_RESID=0x48, CNT_RX_BYTES=0x49)
for _k in range(8):
    REG[f"FLIP{_k}"] = 0x28 + _k
REG_NAME = {v: k for k, v in REG.items()}
COUNTERS = ["CNT_TX_FRAMES", "CNT_RX_FRAMES", "CNT_INVALID", "CNT_START_REJ", "CNT_TX_OVF",
            "CNT_RX_DROP", "CNT_RXD_UNDER", "CNT_RXL_UNDER", "CNT_RESID", "CNT_RX_BYTES"]
STATUS_REGS = ["STATUS", "TX_LEVEL", "RX_LEVEL", "LAST_REJ", "TX_DIV_ACTIVE"] + COUNTERS

ST_TX_BUSY, ST_RX_BUSY, ST_TX_EMPTY, ST_TX_FULL = 1 << 0, 1 << 1, 1 << 2, 1 << 3
ST_RXD_EMPTY, ST_RXL_EMPTY, ST_LOOPBACK, ST_IDLE = 1 << 4, 1 << 5, 1 << 6, 1 << 7
ST_TX_OVF, ST_START_REJ, ST_RX_DROP, ST_RXD_UNDER, ST_RXL_UNDER = 1 << 8, 1 << 9, 1 << 10, 1 << 11, 1 << 12
STICKY = ST_TX_OVF | ST_START_REJ | ST_RX_DROP | ST_RXD_UNDER | ST_RXL_UNDER

REJ_BUSY, REJ_LEN, REJ_LEVEL, REJ_DIV = 1, 2, 4, 8

RESET_VALUES = {"ID": 0x4D414E43, "VERSION": 2, "CTRL": 0, "DIV": 100, "STATUS": 0xB4, "TX_LEVEL": 0,
                "RX_LEVEL": 0, "LAST_REJ": 0, "TX_DIV_ACTIVE": 100,
                **{f"FLIP{k}": 0 for k in range(8)}, **{c: 0 for c in COUNTERS}}


class Top:
    """§7 的顶层，事务级：帧在 TX_START 被接受后由 run_frame() 一次算完（主机在 IDLE 之后再读）。

    busy 只在 start() 和 run_frame() 之间为真（用于 BUSY 拒绝）。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.ctrl = 0
        self.div = 100
        self.flip = [0] * 8
        self.tx = []
        self.rxd = []          # 已提交字节
        self.rxl = []          # 记录 (r, n)
        self.cnt = {c: 0 for c in COUNTERS}
        self.sticky = 0
        self.last_rej = 0
        self.div_active = 100
        self.busy = None       # 已接受未完成的帧 (D, data, flips)
        self.log = []          # 每个完成的帧: dict

    def _inc(self, c, k=1):
        self.cnt[c] = (self.cnt[c] + k) & MASK32

    def status(self):
        s = 0
        if self.busy is not None:
            s |= ST_TX_BUSY | ST_RX_BUSY
        if not self.tx:
            s |= ST_TX_EMPTY
        if len(self.tx) == 1024:
            s |= ST_TX_FULL
        if not self.rxd:
            s |= ST_RXD_EMPTY
        if not self.rxl:
            s |= ST_RXL_EMPTY
        if self.ctrl & 1:
            s |= ST_LOOPBACK
        if self.busy is None:
            s |= ST_IDLE
        return s | self.sticky

    def read(self, addr):
        n = REG_NAME.get(addr)
        if n is None or n in ("TX_DATA", "TX_START", "CLEAR"):
            return 0
        if n == "ID":
            return 0x4D414E43
        if n == "VERSION":
            return 2
        if n == "CTRL":
            return self.ctrl
        if n == "DIV":
            return self.div
        if n.startswith("FLIP"):
            return self.flip[int(n[4:])]
        if n == "STATUS":
            return self.status()
        if n == "TX_LEVEL":
            return len(self.tx)
        if n == "RX_LEVEL":
            return len(self.rxd) | (len(self.rxl) << 32)
        if n == "LAST_REJ":
            return self.last_rej
        if n == "TX_DIV_ACTIVE":
            return self.div_active
        if n in self.cnt:
            return self.cnt[n]
        if n == "RX_DATA":
            if self.rxd:
                return 0x100 | self.rxd.pop(0)
            self._inc("CNT_RXD_UNDER")
            self.sticky |= ST_RXD_UNDER
            return 0
        if n == "RX_LEN":
            if self.rxl:
                r, nn = self.rxl.pop(0)
                return (1 << 16) | (r << 12) | nn
            self._inc("CNT_RXL_UNDER")
            self.sticky |= ST_RXL_UNDER
            return 0
        raise AssertionError(n)

    def write(self, addr, data):
        data &= MASK64
        n = REG_NAME.get(addr)
        if n == "CTRL":
            self.ctrl = data & 1
        elif n == "DIV":
            self.div = data & MASK32
        elif n is not None and n.startswith("FLIP"):
            self.flip[int(n[4:])] = data & 0x1FFFF
        elif n == "TX_DATA":
            if len(self.tx) >= 1024:
                self._inc("CNT_TX_OVF")
                self.sticky |= ST_TX_OVF
            else:
                self.tx.append(data & 0xFF)
        elif n == "TX_START":
            return self.start(data)
        elif n == "CLEAR":
            if data & 1:
                self.sticky = 0
            if data & 2 and self.busy is None:
                self.tx = []
            if data & 4 and self.busy is None:
                self.rxd = []
                self.rxl = []
        return None

    def start(self, N):
        rej = 0
        if self.busy is not None:
            rej |= REJ_BUSY
        if N == 0 or N > 1024:
            rej |= REJ_LEN
        if N > len(self.tx):
            rej |= REJ_LEVEL
        if self.div < 16 or self.div > 65535:
            rej |= REJ_DIV
        if rej:
            self._inc("CNT_START_REJ")
            self.sticky |= ST_START_REJ
            self.last_rej = rej
            return rej
        D = self.div & 0xFFFF
        self.div_active = D
        flips = [(f & 0xFFFF, (f >> 16) & 1) for f in self.flip]
        data = self.tx[:N]
        del self.tx[:N]
        self.busy = (D, data, flips)
        return 0

    def run_frame(self):
        """完成已接受的帧：回环时按接收器结果提交；返回本帧的统计。"""
        D, data, flips = self.busy
        self.busy = None
        self._inc("CNT_TX_FRAMES")
        info = {"D": D, "data": data, "flips": flips, "rx": [], "invalid": 0}
        if self.ctrl & 1:
            frames, inv = rx_loop_frame(D, data, flips)
        else:
            frames, inv = [], 0
        info["invalid"] = inv
        self._inc("CNT_INVALID", inv)
        for f in frames:
            stored = []
            drop = False
            for b in f["bytes"]:
                if len(self.rxd) + len(stored) == 1024:
                    drop = True
                if not drop:
                    stored.append(b)
            self._inc("CNT_RX_FRAMES")
            if f["r"] > 0:
                self._inc("CNT_RESID")
            if drop or len(self.rxl) >= 1024:
                self._inc("CNT_RX_DROP")
                self.sticky |= ST_RX_DROP
                info["rx"].append(dict(f, dropped=True))
            else:
                self.rxl.append((f["r"], f["n"]))
                self.rxd.extend(stored)
                self._inc("CNT_RX_BYTES", f["n"])
                info["rx"].append(dict(f, dropped=False))
        self.log.append(info)
        return info


def frame_cycles(D, N):
    """接受到 tx_ready 回 1 的拍数，约 (B+3)·D。"""
    return (8 * N + 1 + 3) * D
