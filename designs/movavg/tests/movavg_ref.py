"""movavg 的参考模型（按 spec/architecture.md 与合同写，不看 RTL）。

仿真测试（test_movavg.py）和板测生成器（gen_board_vectors.py）都用它。
- round_avg：|S|/n 按 0.5 远离 0 舍入：sign(S) * floor((2|S| + n) / (2n))，不用 Python 的 round()。
- RefFilter：功能模型（历史、N、清空），accept(x) 给出该样本的 OUT 字。
- BusChecker：逐沿的寄存器级检查器。输出完成拍和读应答拍数只按 spec 给的范围约束：
  每个在途输出的“可见沿” V（读在沿 e >= V 时能看到它）在 [接受沿 + 1, 接受沿 + 65] 之内，按接受顺序不减，
  由 STATUS.READY 和 OUT 的读数逐步收窄。
- 激励类别（随机、极值、交替、阶跃、舍入平局）。
"""
from bisect import bisect_right
from fractions import Fraction
import random

# 寄存器下标（spec §3）
REG_ID, REG_CTRL, REG_N, REG_SAMPLE, REG_OUT, REG_STATUS, REG_DROP, REG_ACC, REG_POP = range(9)
REG_NAMES = {0: "ID", 1: "CTRL", 2: "N", 3: "SAMPLE", 4: "OUT", 5: "STATUS",
             6: "DROP_COUNT", 7: "ACCEPTED", 8: "POPPED"}
ID_VALUE = 0x4D41564700000001
M64 = (1 << 64) - 1
DEPTH = 1024          # 输出缓冲槽数（OCC 上限）
HIST_MAX = 256        # 历史深度
DONE_MAX = 64         # 接受沿之后至多 64 拍进入输出缓冲
VIS_MAX = DONE_MAX + 1  # 读在接受沿 + 65 及以后一定看得到
CTRL_CLEAR_HIST = 0x1
CTRL_CLEAR_FLAGS = 0x2
STATUS_READY_MASK = 0x7FF


def s16(x):
    x &= 0xFFFF
    return x - 0x10000 if x & 0x8000 else x


def round_avg(S, n):
    """|S|/n 按 0.5 远离 0 舍入（spec §4.1）。"""
    assert n >= 1
    a = (2 * abs(S) + n) // (2 * n)
    return -a if S < 0 else a


def round_avg_fraction(S, n):
    """独立的第二种写法（Fraction），只用于自检 round_avg。"""
    q = Fraction(S, n)
    a = abs(q)
    fl = a.numerator // a.denominator
    r = a - fl
    m = fl + 1 if r >= Fraction(1, 2) else fl
    return -m if q < 0 else m


def out_word(seq, n, avg):
    return (1 << 63) | ((seq & 0xFFFF) << 32) | ((n & 0x1FF) << 16) | (avg & 0xFFFF)


def decode_out(w):
    return "VALID=%d SEQ=%d n=%d avg=%d rest=%#x" % (
        (w >> 63) & 1, (w >> 32) & 0xFFFF, (w >> 16) & 0x1FF, s16(w),
        w & ~((1 << 63) | (0xFFFF << 32) | (0x1FF << 16) | 0xFFFF) & M64)


def status_word(ready, occ, hist, ovf, nerr):
    busy = 1 if occ != ready else 0
    return (ready & 0x7FF) | ((occ & 0x7FF) << 16) | ((hist & 0x1FF) << 32) | \
        (ovf << 48) | (nerr << 49) | (busy << 50)


def decode_status(w):
    return "READY=%d OCC=%d HIST=%d OVERFLOW=%d N_ERR=%d BUSY=%d rest=%#x" % (
        w & 0x7FF, (w >> 16) & 0x7FF, (w >> 32) & 0x1FF, (w >> 48) & 1, (w >> 49) & 1,
        (w >> 50) & 1, w & ~(0x7FF | (0x7FF << 16) | (0x1FF << 32) | (7 << 48)) & M64)


class RefFilter:
    """功能参考：清空以来被接受的样本、当前 N、SEQ 计数。"""

    def __init__(self):
        self.N = 1
        self.clear()

    def clear(self):
        self.P = [0]       # 前缀和：P[k] = 清空以来前 k 个样本之和
        self.c = 0
        self.seq = 0

    @property
    def hist(self):
        return min(self.c, HIST_MAX)

    def write_n(self, v):
        v &= M64
        if 1 <= v <= 256:
            self.N = v
            return True
        return False

    def accept(self, x):
        """接受一个样本，返回它的 OUT 字（全 64 位）。"""
        x = s16(x)
        self.c += 1
        self.P.append(self.P[-1] + x)
        n = min(self.N, self.c)
        S = self.P[self.c] - self.P[self.c - n]
        assert abs(S) <= (1 << 23)
        avg = round_avg(S, n)
        assert -32768 <= avg <= 32767
        w = out_word(self.seq, n, avg)
        self.seq = (self.seq + 1) & 0xFFFF
        return w


class CheckError(AssertionError):
    pass


class BusChecker:
    """逐沿的寄存器级模型。process() 按沿的先后处理每个访问；读要带上它的应答值。"""

    def __init__(self):
        self.reset()
        self.popped_log = []   # (edge, word) 每次有效弹出
        self.status_log = []   # (edge, word) 每次 STATUS 读
        self.n_reads = 0
        self.n_out_valid = 0
        self.n_out_invalid = 0
        self.n_dropped = 0     # 累计丢弃的样本（不随 CLEAR_FLAGS 和复位清零）

    def reset(self):
        self.ref = RefFilter()
        self._clear_buf()
        self.ovf = 0
        self.nerr = 0
        self.drop = 0
        self.acc = 0
        self.pop = 0

    def _clear_buf(self):
        self.w = []
        self.lo = []
        self.hi = []
        self.head = 0

    # ---- 在途输出的可见性 ----
    @property
    def occ(self):
        return len(self.w) - self.head

    def bounds(self, e):
        """沿 e 上读看到的 READY 的范围：[一定可见的个数, 可能可见的个数]。"""
        d = bisect_right(self.hi, e, self.head) - self.head
        p = bisect_right(self.lo, e, self.head) - self.head
        return d, p

    def narrow(self, e, j, exact):
        """沿 e 上观察到前 j 个可见（exact：恰好 j 个，其余不可见）。"""
        h = self.head
        if j > 0:
            k = bisect_right(self.hi, e, h, h + j)
            for i in range(k, h + j):
                self.hi[i] = e
        if exact:
            end = len(self.lo)
            k = bisect_right(self.lo, e, h + j, end)
            for i in range(h + j, k):
                self.lo[i] = e + 1

    def _fail(self, e, msg):
        raise CheckError("edge %d: %s" % (e, msg))

    # ---- 事件 ----
    def do_reset(self, e):
        self.reset()

    def write(self, e, addr, data):
        data &= M64
        if addr == REG_SAMPLE:
            if self.occ < DEPTH:
                word = self.ref.accept(data & 0xFFFF)
                self.w.append(word)
                self.lo.append(e + 1)
                self.hi.append(e + VIS_MAX)
                self.acc = (self.acc + 1) & M64
            else:
                self.ovf = 1
                self.drop = min(self.drop + 1, 0xFFFFFFFF)
                self.n_dropped += 1
        elif addr == REG_N:
            if not self.ref.write_n(data):
                self.nerr = 1
        elif addr == REG_CTRL:
            if data & CTRL_CLEAR_HIST:
                self.ref.clear()
                self._clear_buf()
            if data & CTRL_CLEAR_FLAGS:
                self.ovf = 0
                self.nerr = 0
                self.drop = 0
        # 其他下标的写：忽略

    def read(self, e, addr, got):
        got &= M64
        self.n_reads += 1
        name = REG_NAMES.get(addr, "unmapped[%#x]" % addr)
        if addr == REG_OUT:
            d, p = self.bounds(e)
            if got & (1 << 63):
                if p == 0:
                    self._fail(e, "read OUT got VALID word %#018x (%s) but no output can be ready yet "
                               "(OCC=%d, nothing accepted at least 1 edge before)" %
                               (got, decode_out(got), self.occ))
                want = self.w[self.head]
                if got != want:
                    self._fail(e, "read OUT got %#018x (%s), want %#018x (%s)" %
                               (got, decode_out(got), want, decode_out(want)))
                self.narrow(e, 1, False)
                self.head += 1
                self.pop = (self.pop + 1) & M64
                self.popped_log.append((e, got))
                self.n_out_valid += 1
            else:
                if got != 0:
                    self._fail(e, "read OUT got %#018x with VALID=0: an empty read must be all 0" % got)
                if d > 0:
                    a = self.hi[self.head] - VIS_MAX
                    self._fail(e, "read OUT got 0 (empty) but %d output(s) must be ready: the oldest, "
                               "want %#018x (%s), was accepted at edge %d (more than %d edges ago) or seen ready"
                               % (d, self.w[self.head], decode_out(self.w[self.head]), a, DONE_MAX))
                self.narrow(e, 0, True)
                self.n_out_invalid += 1
            return
        if addr == REG_STATUS:
            d, p = self.bounds(e)
            r = got & STATUS_READY_MASK
            want = status_word(r, self.occ, self.ref.hist, self.ovf, self.nerr)
            if got != want or not (d <= r <= p):
                lo_w = status_word(d, self.occ, self.ref.hist, self.ovf, self.nerr)
                self._fail(e, "read STATUS got %#018x (%s), want READY in [%d, %d] and the rest "
                           "OCC=%d HIST=%d OVERFLOW=%d N_ERR=%d BUSY=(OCC!=READY): e.g. %#018x (%s)"
                           % (got, decode_status(got), d, p, self.occ, self.ref.hist, self.ovf,
                              self.nerr, lo_w, decode_status(lo_w)))
            self.narrow(e, r, True)
            self.status_log.append((e, got))
            return
        if addr == REG_ID:
            want = ID_VALUE
        elif addr == REG_N:
            want = self.ref.N
        elif addr == REG_DROP:
            want = self.drop
        elif addr == REG_ACC:
            want = self.acc
        elif addr == REG_POP:
            want = self.pop
        else:
            want = 0   # CTRL、SAMPLE（只写）和未映射的下标
        if got != want:
            self._fail(e, "read %s (index %#x) got %#018x, want %#018x" % (name, addr, got, want))


# ---- 激励类别（仿真和板测共用） ----
CLASSES = ("RAND", "MAX", "MIN", "ALT", "STEP")


def gen_rand(rng, k, flavour=None):
    """随机样本：均匀、靠近两端、小值（多舍入平局）、混合。"""
    flavour = flavour or rng.choice(("uniform", "uniform", "edges", "small", "mix"))
    out = []
    for _ in range(k):
        f = flavour if flavour != "mix" else rng.choice(("uniform", "edges", "small"))
        if f == "uniform":
            out.append(rng.randint(-32768, 32767))
        elif f == "edges":
            out.append(rng.choice((rng.randint(32000, 32767), rng.randint(-32768, -32000))))
        else:
            out.append(rng.randint(-3, 3))
    return out


def gen_alt(rng, k, kind=None):
    kind = kind or rng.choice(("ext", "ext_neg_first", "pair", "sym"))
    if kind == "ext":
        a, b = 32767, -32768
    elif kind == "ext_neg_first":
        a, b = -32768, 32767
    elif kind == "sym":
        a = rng.randint(1, 32767)
        b = -a
    else:
        a, b = rng.randint(1, 32767), rng.randint(-32768, -1)
        if rng.random() < 0.5:
            a, b = b, a
    return [a if i % 2 == 0 else b for i in range(k)]


def gen_step(rng, k, kind=None, at=None):
    kind = kind or rng.choice(("min2max", "max2min", "rand", "multi"))
    at = at if at is not None else rng.randint(1, max(1, k - 1))
    if kind == "min2max":
        return [-32768] * at + [32767] * (k - at)
    if kind == "max2min":
        return [32767] * at + [-32768] * (k - at)
    if kind == "rand":
        a, b = rng.randint(-32768, 32767), rng.randint(-32768, 32767)
        return [a] * at + [b] * (k - at)
    # 多级阶跃
    out = []
    while len(out) < k:
        out += [rng.choice((-32768, 32767, rng.randint(-32768, 32767)))] * rng.randint(1, 300)
    return out[:k]


def gen_class(rng, cls, k):
    if cls == "RAND":
        return gen_rand(rng, k)
    if cls == "MAX":
        return [32767] * k
    if cls == "MIN":
        return [-32768] * k
    if cls == "ALT":
        return gen_alt(rng, k)
    if cls == "STEP":
        return gen_step(rng, k)
    raise ValueError(cls)


def selfcheck_rounding(rng=None, count=200000):
    """round_avg 对照 Fraction 写法，并核对合同和 spec 的例子。"""
    rng = rng or random.Random(12345)
    assert round_avg(-3, 2) == -2 and round_avg(3, 2) == 2       # (−1,−2) 得 −2；(1,2) 得 2
    assert round_avg(-1, 2) == -1 and round_avg(1, 2) == 1       # ±0.5 远离 0
    assert round_avg(0, 7) == 0
    assert round_avg(256 * 32767, 256) == 32767 and round_avg(-256 * 32768, 256) == -32768
    for _ in range(count):
        n = rng.randint(1, 256)
        S = rng.randint(-32768 * n, 32767 * n)
        assert round_avg(S, n) == round_avg_fraction(S, n), (S, n)
    for n in range(1, 257):
        for S in (n // 2, -(n // 2), (n + 1) // 2, -((n + 1) // 2), 32767 * n, -32768 * n):
            assert round_avg(S, n) == round_avg_fraction(S, n), (S, n)
    f = RefFilter()
    f.write_n(4)
    ws = [f.accept(v) for v in (10, 20, 30, 40)]
    f.write_n(2)
    ws.append(f.accept(50))
    f.write_n(4)
    ws.append(f.accept(60))
    assert [s16(w) for w in ws] == [10, 15, 20, 25, 45, 45], [s16(w) for w in ws]
    assert [(w >> 16) & 0x1FF for w in ws] == [1, 2, 3, 4, 2, 4]
    return True
