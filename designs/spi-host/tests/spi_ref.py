"""spi_host 的 Python 参考模型（Verifier 按合同和 spec/architecture.md 自写，不读 RTL）。

两层：
1. 帧级：位序、帧时序（P-2..P-8）、测量期望（M-2）、回显从机记忆（S-2..S-5）、CONFIG 编码（R- 表）。
   PINS 台架、顶层测试和板测向量生成器共用。
2. HostModel：spi_host 顶层逐拍精确的状态引擎（R-1..R-9）：TX/RX FIFO、u_spi 起止沿、busy、
   WAIT 应答拍数、ERR、COUNTS、MEAS。test_status 用它逐拍比对。

记号与 spec 相同：D = DIV+1，S、H，N；沿 e0 起始，T_k = e0 + S + k*D，e_end = T_{2N-1} + H。
"""

from collections import deque

# ---------------------------------------------------------------- 寄存器索引（spec 第 6 节）
ID, CONFIG, TX_DATA, RX_DATA, STATUS, ERR, COUNTS, MEAS0, MEAS1, LEVELS = range(10)
RX_ALIAS_LO, RX_ALIAS_HI = 0x08000, 0x0FFFF
WAIT_LO, WAIT_HI = 0x20000, 0x3FFFF
ID_VALUE = 0x5350_4948_0000_0001
CONFIG_RESET = 0x0000_0000_0101_0000
STATUS_RESET = 0x0A
WAIT_MAX = 960            # R-7：忙时 WAIT 恰好挂 960 拍
FIFO_DEPTH = 16
M64 = (1 << 64) - 1

ERR_CFG_BUSY, ERR_CFG_BAD, ERR_TX_OVF, ERR_RX_UNF = 1, 2, 4, 8

LEN_BITS = {0: 8, 1: 16, 2: 32}
LEN_CODE = {8: 0, 16: 1, 32: 2}


def mask(n):
    return (1 << n) - 1


class Cfg:
    """一帧的配置。字段与 CONFIG 的位一一对应。"""
    __slots__ = ("cpol", "cpha", "n", "lsb", "path", "cs", "div", "setup", "hold")

    def __init__(self, cpol=0, cpha=0, n=8, lsb=0, path=0, cs=0, div=0, setup=1, hold=1):
        self.cpol, self.cpha, self.n, self.lsb = cpol, cpha, n, lsb
        self.path, self.cs, self.div, self.setup, self.hold = path, cs, div, setup, hold

    @property
    def mode(self):
        return self.cpol * 2 + self.cpha

    @property
    def d(self):
        return self.div + 1

    def word(self):
        return encode_config(self.cpol, self.cpha, LEN_CODE[self.n], self.lsb, self.path,
                             self.cs, self.div, self.setup, self.hold)

    def copy(self, **kw):
        c = Cfg(self.cpol, self.cpha, self.n, self.lsb, self.path, self.cs, self.div, self.setup, self.hold)
        for k, v in kw.items():
            setattr(c, k, v)
        return c

    def __repr__(self):
        return (f"Cfg(mode={self.mode} cpol={self.cpol} cpha={self.cpha} N={self.n} "
                f"{'lsb' if self.lsb else 'msb'}-first path={'slave' if self.path else 'loop'} "
                f"cs={self.cs} DIV={self.div} S={self.setup} H={self.hold})")


def encode_config(cpol, cpha, len_code, lsb, path, cs, div, setup, hold):
    return ((cpol & 1) | (cpha & 1) << 1 | (len_code & 3) << 2 | (lsb & 1) << 4 | (path & 1) << 5
            | (cs & 3) << 6 | (div & 0xFF) << 8 | (setup & 0xFF) << 16 | (hold & 0xFF) << 24)


def decode_config(w):
    """CONFIG 字 -> (len_code, Cfg 或 None)。len_code==3 时 Cfg 为 None。"""
    lc = (w >> 2) & 3
    c = None
    if lc != 3:
        c = Cfg(w & 1, (w >> 1) & 1, LEN_BITS[lc], (w >> 4) & 1, (w >> 5) & 1, (w >> 6) & 3,
                (w >> 8) & 0xFF, (w >> 16) & 0xFF, (w >> 24) & 0xFF)
    return lc, c


def config_legal(w):
    return ((w >> 2) & 3) != 3 and ((w >> 16) & 0xFF) != 0 and ((w >> 24) & 0xFF) != 0


# ---------------------------------------------------------------- 位序（P-2、P-5）
def bit_j(word, j, n, lsb):
    """第 j 位（j=0 最先发）：高位先发 word[N-1-j]，低位先发 word[j]。"""
    return (word >> (j if lsb else n - 1 - j)) & 1


def pack_bits(bits, n, lsb):
    w = 0
    for j, b in enumerate(bits):
        w |= (b & 1) << (j if lsb else n - 1 - j)
    return w


# ---------------------------------------------------------------- 帧时序（P-3、P-6、R-9）
def frame_len(c):
    """e0 到 e_end 的拍数 = S + (2N-1)·D + H。"""
    return c.setup + (2 * c.n - 1) * c.d + c.hold


def busy_after_write(c):
    """R-9：TX 写在沿 w 且之前空闲时，STATUS.busy 沿前为 0 的第一个沿是 w + F。"""
    return 3 + frame_len(c)


def wait_reads_needed(c):
    """V-2：K = ceil(F/960) + 2。"""
    f = busy_after_write(c)
    return -(-f // WAIT_MAX) + 2


def sck_edges(c, e0):
    """[(T_k, sck 在 T_k 之后的值)]，k = 0..2N-1。"""
    out = []
    for k in range(2 * c.n):
        out.append((e0 + c.setup + k * c.d, c.cpol ^ (1 if k % 2 == 0 else 0)))
    return out


def sample_edges(c, e0):
    """A_j，j = 0..N-1（P-5）：CPHA=0 时 T_{2j}，CPHA=1 时 T_{2j+1}。"""
    base = e0 + c.setup
    return [base + (2 * j + c.cpha) * c.d for j in range(c.n)]


def mosi_values(c, e0, tx):
    """mosi 在帧内各变化沿上被赋的值 [(沿, 值)]（P-2、P-4、P-6）；值未必与之前不同。"""
    n, base, d = c.n, e0 + c.setup, c.d
    ev = []
    if c.cpha == 0:
        ev.append((e0, bit_j(tx, 0, n, c.lsb)))
        for j in range(1, n):
            ev.append((base + (2 * j - 1) * d, bit_j(tx, j, n, c.lsb)))
    else:
        for j in range(n):
            ev.append((base + 2 * j * d, bit_j(tx, j, n, c.lsb)))
    ev.append((e0 + frame_len(c), 0))
    return ev


def meas_expect(c):
    """M-2/R- 表：(MEAS0, MEAS1)。"""
    per = 2 * c.d
    meas0 = per | per << 16 | (2 * c.n) << 32
    meas1 = c.setup | c.hold << 16 | (1 << c.cs) << 32
    return meas0, meas1


# ---------------------------------------------------------------- 帧级模型：回环 / 回显
class FrameModel:
    """逐帧的期望 RX（合同 LOOPBACK、ECHO；spec S-2..S-5）。

    path 只在“被接受的 CONFIG 写使 path 的值真正改变”时清 M；回环帧不改 M。
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.path = 0
        self.m = 0

    def config_accepted(self, new_path):
        if new_path != self.path:
            self.m = 0
        self.path = new_path

    def frame(self, c, tx):
        """返回本帧应收到的数据（低 N 位，高位 0），并更新从机记忆。"""
        n = c.n
        txn = tx & mask(n)
        if c.path == 0:
            return txn
        rx = self.m & mask(n)
        self.m = txn
        return rx


# ---------------------------------------------------------------- 顶层逐拍精确模型（test_status 用）
class _Frame:
    __slots__ = ("e0", "e_end", "cfg", "tx", "rx")


class HostModel:
    """spi_host 寄存器层的逐拍精确模型。

    外部访问按沿给出（总线在沿 s 采样到 reg_read/reg_write），并按沿号递增调用。
    内部事件：起始沿 e0（TX FIFO 弹出、锁存 CONFIG），帧完成沿 e_end+1（RX 压入、MEAS/COUNTS 更新、
    从机记忆更新、u_spi 回到空闲）。读返回沿 s 之前的状态（R-1）。
    """

    def __init__(self, release_edge):
        # release_edge：rst_n=0 的最后一个采样沿；之后的沿都不在复位中
        self.config = CONFIG_RESET
        self.fm = FrameModel()
        self.tx = deque()          # (push_edge, word)
        self.rx = deque()
        self.core = None           # _Frame 或 None
        self.last_end = -10
        self.p_last = release_edge  # 已处理到的最后一个外部事件沿
        self.frames_done = 0
        self.meas_frames = 0
        self.meas0 = 0
        self.meas1 = 0
        self.err = 0
        self.done = []             # 完成的帧
        self.processed = release_edge  # 已处理完内部事件的最后一个沿

    # ---- 内部事件
    def _next_internal(self):
        if self.core is not None:
            return self.core.e_end + 1
        if self.tx and len(self.rx) < FIFO_DEPTH:
            return max(self.tx[0][0] + 1, self.last_end + 2, self.p_last + 1, self.processed + 1)
        return None

    def _apply(self, e):
        if self.core is not None:
            f = self.core
            assert e == f.e_end + 1
            self.rx.append(f.rx)
            self.meas0, self.meas1 = meas_expect(f.cfg)
            self.frames_done = (self.frames_done + 1) & 0xFFFFFFFF
            self.meas_frames = (self.meas_frames + 1) & 0xFFFFFFFF
            self.last_end = f.e_end
            self.core = None
            self.done.append(f)
        else:
            _, word = self.tx.popleft()
            _, c = decode_config(self.config)
            f = _Frame()
            f.e0, f.cfg, f.tx = e, c, word
            f.e_end = e + frame_len(c)
            f.rx = self.fm.frame(c, word)
            self.core = f

    def advance_through(self, e):
        """处理所有沿号 <= e 的内部事件（之后的状态 = 沿 e 之后）。"""
        while True:
            n = self._next_internal()
            if n is None or n > e:
                break
            self._apply(n)
        self.processed = max(self.processed, e)

    # ---- 状态
    def busy(self):
        return bool(self.tx) or self.core is not None

    def status(self):
        p = (self.config >> 5) & 1
        return (int(self.busy()) | int(not self.tx) << 1 | int(len(self.tx) == FIFO_DEPTH) << 2
                | int(not self.rx) << 3 | int(len(self.rx) == FIFO_DEPTH) << 4
                | int(self.core is not None) << 5 | p << 6)

    def levels(self):
        return len(self.tx) | len(self.rx) << 8

    def counts(self):
        return self.frames_done | self.meas_frames << 32

    def _reg_value(self, a):
        if a == ID:
            return ID_VALUE
        if a == CONFIG:
            return self.config
        if a == STATUS:
            return self.status()
        if a == ERR:
            return self.err
        if a == COUNTS:
            return self.counts()
        if a == MEAS0:
            return self.meas0
        if a == MEAS1:
            return self.meas1
        if a == LEVELS:
            return self.levels()
        return 0

    # ---- 外部访问
    def _begin(self, s):
        assert s > self.p_last, f"模型：访问沿 {s} 不晚于上一个 {self.p_last}"
        self.advance_through(s - 1)

    def write(self, s, addr, data):
        self._begin(s)
        busy_before = self.busy()
        tx_full_before = len(self.tx) == FIFO_DEPTH
        self.advance_through(s)       # 沿 s 本身的内部事件（只取决于沿 s 之前的状态）
        data &= M64
        if addr == CONFIG:
            w = data & 0xFFFFFFFF
            if busy_before:
                self.err |= ERR_CFG_BUSY
            elif not config_legal(w):
                self.err |= ERR_CFG_BAD
            else:
                self.config = w
                self.fm.config_accepted((w >> 5) & 1)
        elif addr == TX_DATA:
            if tx_full_before:
                self.err |= ERR_TX_OVF
            else:
                self.tx.append((s, data & 0xFFFFFFFF))
        elif addr == ERR:
            self.err &= ~data & 0xF
        self.p_last = s

    def read(self, s, addr):
        """普通读（含 RX_DATA 及其别名）：返回 (k=0, 值)。WAIT 用 wait_read。"""
        self._begin(s)
        if addr == RX_DATA or RX_ALIAS_LO <= addr <= RX_ALIAS_HI:
            nonempty = bool(self.rx)
            val = (1 << 32) | self.rx[0] if nonempty else 0
            self.advance_through(s)
            if nonempty:
                self.rx.popleft()
            else:
                self.err |= ERR_RX_UNF
        else:
            val = self._reg_value(addr)
            self.advance_through(s)
        self.p_last = s
        return val

    def wait_read(self, s):
        """WAIT（R-7）：返回 (k, 值)，在沿 s+k 应答，值为沿 s+k 之前的 STATUS。"""
        self._begin(s)
        k = None
        if not self.busy():
            k = 0
        else:
            while True:
                n = self._next_internal()
                if n is None or n > s + WAIT_MAX - 1:
                    k = WAIT_MAX
                    self.advance_through(s + WAIT_MAX - 1)
                    break
                self._apply(n)
                if not self.busy():
                    k = n + 1 - s
                    self.processed = max(self.processed, n)
                    break
        val = self.status()
        self.advance_through(s + k)
        self.p_last = s + k
        return k, val
