"""uart_frame 的 Python 参考模型（Verifier 写，照合同和 spec/architecture.md §4–§6）。

test_uart_frame.py（REF 等）和 gen_board_vectors.py（板测向量）都用它。
不读 RTL。规则来源：
  - CRC-16/CCITT-FALSE：多项式 0x1021，初值 0xFFFF，不反转，不异或（spec §6，"123456789" -> 0x29B1）
  - 帧解析 P-0..P-5（spec §6，合同假设“帧解析规则”）
  - 接收缓冲 B-1..B-3：1024 字节，满了丢，溢出计数加 1；解析器仍看到被丢的字节
  - 回环上每个发出的字节以 ferr = inject 收下（注入字节停止位为 0）
"""
from collections import deque
import random

MASK32 = 0xFFFFFFFF
RX_DEPTH = 1024
TX_DEPTH = 1024

KINDS = ("crc", "len0", "len_big", "len_mismatch", "flip", "ferr_in", "junk")


def crc16(data, crc=0xFFFF):
    for b in data:
        crc ^= (b & 0xFF) << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


assert crc16(b"123456789") == 0x29B1, "CRC-16/CCITT-FALSE 检验值不对"


class Parser:
    """spec §6 的帧解析器。feed(b, ferr) 每个收到的字符调用一次。"""

    def __init__(self):
        self.state = "HUNT"
        self.good = 0
        self.bad = 0
        self.ferr = 0
        self.aborts = 0          # 帧内帧错使帧作废的次数（P-0，状态 != HUNT）
        self.L = 0
        self.left = 0
        self.crc = 0xFFFF
        self.hi = 0

    def feed(self, b, ferr):
        b &= 0xFF
        if ferr:
            self.ferr = (self.ferr + 1) & MASK32
            if self.state != "HUNT":
                self.aborts += 1
                self.state = "HUNT"
            return
        st = self.state
        if st == "HUNT":
            if b == 0x7E:
                self.state = "LEN"
        elif st == "LEN":
            if b == 0 or b > 64:
                self.bad = (self.bad + 1) & MASK32
                self.state = "HUNT"
            else:
                self.L = b
                self.left = b
                self.crc = 0xFFFF
                self.state = "PAY"
        elif st == "PAY":
            self.crc = crc16([b], self.crc)
            self.left -= 1
            if self.left == 0:
                self.state = "CRC_HI"
        elif st == "CRC_HI":
            self.hi = b
            self.state = "CRC_LO"
        elif st == "CRC_LO":
            if ((self.hi << 8) | b) == self.crc:
                self.good = (self.good + 1) & MASK32
            else:
                self.bad = (self.bad + 1) & MASK32
            self.state = "HUNT"


class RxModel:
    """接收端整体：缓冲（1024）、溢出计数、解析器。"""

    def __init__(self, depth=RX_DEPTH):
        self.depth = depth
        self.buf = deque()
        self.ovf = 0
        self.p = Parser()

    def receive(self, b, ferr):
        self.p.feed(b, ferr)
        if len(self.buf) < self.depth:
            self.buf.append(((1 if ferr else 0) << 8) | (b & 0xFF))
        else:
            self.ovf = (self.ovf + 1) & MASK32

    def receive_all(self, items):
        for b, f in items:
            self.receive(b, f)

    def pop(self):
        """RX_DATA 读的值：非空 {ferr, byte}，空 0x8000_0000。"""
        if self.buf:
            return self.buf.popleft()
        return 0x80000000

    def counters(self):
        return dict(good=self.p.good, bad=self.p.bad, ferr=self.p.ferr, ovf=self.ovf)


# ---------------------------------------------------------------- 帧生成

def good_frame(payload):
    c = crc16(payload)
    return [0x7E, len(payload)] + list(payload) + [c >> 8, c & 0xFF]


def _payload(rng, n=None):
    if n is None:
        n = rng.randint(1, 64)
    return [rng.randrange(256) for _ in range(n)]


def make_item(rng, kind):
    """一个帧项：[(byte, inject), ...]。kind 为 'good' 或 KINDS 之一。"""
    if kind == "good":
        return [(b, 0) for b in good_frame(_payload(rng))]
    if kind == "crc":
        f = good_frame(_payload(rng))
        x = rng.randrange(1, 0x10000)
        c = ((f[-2] << 8) | f[-1]) ^ x
        f[-2], f[-1] = c >> 8, c & 0xFF
        return [(b, 0) for b in f]
    if kind == "len0":
        pl = _payload(rng)
        c = crc16(pl)
        return [(b, 0) for b in [0x7E, 0x00] + pl + [c >> 8, c & 0xFF]]
    if kind == "len_big":
        pl = _payload(rng)
        c = crc16(pl)
        L = rng.choice([65, 65, 0x7E, 0xFF, rng.randint(65, 255)])
        return [(b, 0) for b in [0x7E, L] + pl + [c >> 8, c & 0xFF]]
    if kind == "len_mismatch":
        n = rng.randint(1, 64)
        L = rng.randint(1, 64)
        while L == n:
            L = rng.randint(1, 64)
        pl = _payload(rng, n)
        c = crc16(pl)
        return [(b, 0) for b in [0x7E, L] + pl + [c >> 8, c & 0xFF]]
    if kind == "flip":
        pl = _payload(rng)
        f = good_frame(pl)
        i = 2 + rng.randrange(len(pl))
        f[i] ^= 1 << rng.randrange(8)
        return [(b, 0) for b in f]
    if kind == "ferr_in":
        f = good_frame(_payload(rng))
        i = rng.randrange(1, len(f))      # 长度字节、负载、CRC 任一个（帧头之后）
        return [(b, 1 if k == i else 0) for k, b in enumerate(f)]
    if kind == "junk":
        k = rng.randint(1, 8)
        junk = [rng.randrange(256) for _ in range(k)]
        junk = [b if b != 0x7E else 0x7D for b in junk]
        r = rng.random()
        if r < 0.25:
            junk[rng.randrange(k)] = 0x7E          # 杂字节里有 0x7E：起出假帧，吞掉后面的帧
        items = [(b, 0) for b in junk]
        if r > 0.85:
            items[rng.randrange(k)] = (rng.choice([0x7E, rng.randrange(256)]), 1)  # 帧间的帧错字节
        return items + [(b, 0) for b in good_frame(_payload(rng))]
    raise ValueError(kind)


def plan_kinds(rng, n_frames, bad_frac=1 / 3):
    """全局计划：n_frames 个帧项，其中 round(n*bad_frac) 个坏项，七种坏法均分（余数轮给前几种），洗牌。"""
    n_bad = round(n_frames * bad_frac)
    per, rem = divmod(n_bad, len(KINDS))
    kinds = []
    for i, k in enumerate(KINDS):
        kinds += [k] * (per + (1 if i < rem else 0))
    kinds += ["good"] * (n_frames - n_bad)
    rng.shuffle(kinds)
    return kinds


def flush_items(parser_state):
    """解析器不在 HUNT 时，用一个带注入标志的 0x00 让它回 HUNT（P-0）。"""
    return [] if parser_state == "HUNT" else [(0x00, 1)]


def char_cycles(items, div):
    """线上的拍数：普通字符 10·D，注入字符 11·D（T-5）。"""
    return sum((11 if f else 10) * div for _, f in items)


def tx_data_word(b, f):
    return (b & 0xFF) | ((1 if f else 0) << 8)
