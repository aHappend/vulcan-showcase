"""pwm_bank 的 Python 参考模型（Verifier 按合同和 spec/architecture.md §3-§5 独立写成，不看 RTL）。

记号与 spec 相同：S(t) 是沿 t 更新后的状态；沿 t 采样的读返回 S(t-1)。
模型以 `now`（当前状态对应的沿号）为时间轴，按沿推进：
  - at(t)：把状态推进到 S(t)（中间的沿都没有访问、rst_n=1）；
  - 一次在沿 t 采样的写：先 at(t-1)，再 write()，得到 S(t)；
  - 一次在沿 t 采样的读：先 at(t-1)，再 read()。
通道推进用闭式（advance），它与逐拍定义（step_one）的一致性由 selfcheck() 检验。
"""
import random

M32 = 0xFFFFFFFF
NCH = 8

# 寄存器索引（spec §5）
RUN = 0x000
BUSY = 0x001
CLEAR = 0x002
ENABLE = 0x003
OFF_PERIOD, OFF_DUTY, OFF_COUNT, OFF_HIGH, OFF_WRAPS = range(5)
OFF_NAMES = ["PERIOD", "DUTY", "COUNT", "HIGH_CYCLES", "WRAPS"]


def ch_reg(i, off):
    return 0x100 + 8 * i + off


def reg_name(idx):
    if idx == RUN:
        return "RUN"
    if idx == BUSY:
        return "BUSY"
    if idx == CLEAR:
        return "CLEAR"
    if idx == ENABLE:
        return "ENABLE"
    if 0x100 <= idx < 0x140 and (idx - 0x100) % 8 < 5:
        i, off = divmod(idx - 0x100, 8)
        return f"{OFF_NAMES[off]}_{i}"
    return f"UNMAPPED_{idx:#x}"


def step_one(c, h, r, p, d):
    """spec §4 的一拍推进（逐拍定义）。"""
    pm1 = (p - 1) & M32
    pwm = 1 if c < d else 0
    h = (h + pwm) & M32
    if c >= pm1:
        c = 0
        r = (r + 1) & M32
    else:
        c = c + 1
    return c, h, r


def _below(lo, hi, d):
    """[lo, hi) 中小于 d 的整数个数。"""
    return max(0, min(hi, d) - lo)


def advance(c, h, r, p, d, k):
    """闭式推进 k 拍（等于 step_one 连续做 k 次）。"""
    if k <= 0:
        return c, h, r
    pm1 = (p - 1) & M32
    period = pm1 + 1  # P=0 时为 2^32
    if c > pm1:  # 停住的 COUNT 大于新 PERIOD-1：下一拍回 0、WRAPS+1
        h += 1 if c < d else 0
        c = 0
        r += 1
        k -= 1
        if k == 0:
            return c, h & M32, r & M32
    s0 = pm1 - c + 1  # 到第一次回 0 的拍数
    if k < s0:
        h += _below(c, c + k, d)
        c += k
    else:
        h += _below(c, pm1 + 1, d)
        r += 1
        k -= s0
        q, rem = divmod(k, period)
        h += q * min(d, period) + min(rem, d)
        r += q
        c = rem
    return c, h & M32, r & M32


def selfcheck(cases=3000, seed=12345):
    """闭式推进与逐拍定义比对；再比对大 k 的分段推进。失败抛 AssertionError。"""
    rnd = random.Random(seed)
    specials = [0, 1, 2, 3, 5, 7, 0xFFFFFFFF, 0xFFFFFFFE, 0x80000000, 0x7FFFFFFF]
    for n in range(cases):
        p = rnd.choice(specials[:6] + [rnd.randint(0, 40)])
        if n % 7 == 0:
            p = rnd.choice(specials)
        d = rnd.choice([0, p, p + 1, max(0, p - 1), rnd.randint(0, 50), 0xFFFFFFFF]) & M32
        c = rnd.choice([0, rnd.randint(0, 60), 0xFFFFFFFF, 0xFFFFFFF0, 0x7FFFFFFF]) & M32
        h = rnd.randint(0, M32)
        r = rnd.choice([0, rnd.randint(0, M32), M32])
        k = rnd.randint(0, 200)
        want = (c, h, r)
        for _ in range(k):
            want = step_one(*want, p, d)
        got = advance(c, h, r, p, d, k)
        assert got == want, f"model selfcheck: p={p:#x} d={d:#x} c={c:#x} k={k}: closed {got}, step {want}"
    for n in range(cases):
        p = rnd.choice([0, 1, 2, rnd.randint(2, 1000), rnd.randint(1, M32), 0x80000001])
        d = rnd.choice([0, p, rnd.randint(0, M32), 0xFFFFFFFF]) & M32
        c = rnd.randint(0, M32)
        k1 = rnd.randint(0, 1 << 33)
        k2 = rnd.randint(0, 1 << 33)
        a = advance(*advance(c, 0, 0, p, d, k1), p, d, k2)
        b = advance(c, 0, 0, p, d, k1 + k2)
        assert a == b, f"model selfcheck split: p={p:#x} d={d:#x} c={c:#x} k1={k1} k2={k2}: {a} vs {b}"
    return True


class PwmModel:
    """寄存器级模型，状态是 S(now)。"""

    def __init__(self):
        self.now = 0
        self.reset()

    def reset(self):
        self.P = [0] * NCH
        self.D = [0] * NCH
        self.C = [0] * NCH
        self.H = [0] * NCH
        self.R = [0] * NCH
        self.enable = 0  # ENABLE 存的 32 位
        self.rem = 0     # RUN 剩余拍数；BUSY = rem != 0

    @property
    def busy(self):
        return 1 if self.rem else 0

    def run_edges(self, k):
        """k 个没有访问的沿（rst_n=1）。"""
        n = min(k, self.rem)
        if n > 0:
            for i in range(NCH):
                if (self.enable >> i) & 1:
                    self.C[i], self.H[i], self.R[i] = advance(
                        self.C[i], self.H[i], self.R[i], self.P[i], self.D[i], n)
            self.rem -= n
        self.now += k

    def at(self, t):
        assert t >= self.now, f"model time goes back: now {self.now}, asked {t}"
        self.run_edges(t - self.now)

    def read(self, idx):
        """当前状态下读 idx 的 64 位值（spec §5）。"""
        if idx == RUN:
            return self.rem
        if idx == BUSY:
            return self.busy
        if idx == CLEAR:
            return 0
        if idx == ENABLE:
            return self.enable
        if 0x100 <= idx < 0x140:
            i, off = divmod(idx - 0x100, 8)
            return [self.P, self.D, self.C, self.H, self.R][off][i] if off < 5 else 0
        return 0

    def write(self, idx, data):
        """一次在沿 now+1 采样的写；调用后 now 加 1。返回写是否生效。"""
        if self.rem:  # R5：BUSY=1 时整个写被忽略，该沿是运行拍
            self.run_edges(1)
            return False
        self.now += 1
        lo = data & M32
        if idx == RUN:
            self.rem = lo  # N=0：什么都不发生
        elif idx == CLEAR:
            for i in range(NCH):
                self.C[i] = self.H[i] = self.R[i] = 0
        elif idx == ENABLE:
            self.enable = lo
        elif 0x100 <= idx < 0x140:
            i, off = divmod(idx - 0x100, 8)
            if off == OFF_PERIOD:
                self.P[i] = lo
            elif off == OFF_DUTY:
                self.D[i] = lo
        return True

    def reset_edge(self):
        """一个 rst_n=0 的沿：S(now+1) 全 0，该沿采样的访问被丢弃。"""
        self.reset()
        self.now += 1

    def copy_counts(self):
        return list(self.C), list(self.H), list(self.R)
