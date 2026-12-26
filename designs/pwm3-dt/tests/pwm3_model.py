"""pwm3_dt 的 Python 参考模型（Verifier 按 spec/architecture.md 第 3、4、5 节独立编写）。

Core : u_pwm（模块 pwm3_core）的逐沿模型。step() 处理一个上升沿，之后 H/L/zero/run/active/aP/aC/aD
       就是该沿之后那一拍（第 n 拍）的输出。
Top  : 顶层 pwm3_dt：主机寄存器 + Core + 统计（快照、最小死区间隔、重叠计数、清零、PERIODS）。
       edge() 处理一个上升沿上的总线访问；idle() 在没有总线访问时快进（事件跳跃，与逐沿等价，有自检）。

记号与 spec 第 0 节相同：沿 n 采样的是第 n-1 拍的值；寄存器在沿 n 更新，第 n 拍可见。
"""

OFF, LO, HI = 0, 1, 2
RUNCAP = 256

# ---------------------------------------------------------------- 寄存器索引（spec 第 4 节）
ID = 0x00000
ID_VALUE = 0x5057_4D33_4454_0001
CTRL, PERIOD, CMP0, CMP1, CMP2, DEAD, CLEAR = 0x20, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26
HCNT0, LCNT0 = 0x30, 0x33
MINGAP0 = 0x38
OVERLAP0 = 0x3C
STATUS, PERIODS, ACT_PD, ACT_CMP = 0x40, 0x41, 0x42, 0x43
WAIT0, WAIT_N = 0x2000, 512
WAIT_LATENCY = 960           # 读 WAIT 在第 t+959 拍应答（普通读在第 t 拍），spec 第 4 节
RESET_VALUES = {
    ID: ID_VALUE, CTRL: 0, PERIOD: 0x3E8, CMP0: 0, CMP1: 0, CMP2: 0, DEAD: 0x10, CLEAR: 0,
    HCNT0: 0, HCNT0 + 1: 0, HCNT0 + 2: 0, LCNT0: 0, LCNT0 + 1: 0, LCNT0 + 2: 0,
    MINGAP0: 0xFFFF, MINGAP0 + 1: 0xFFFF, MINGAP0 + 2: 0xFFFF,
    OVERLAP0: 0, OVERLAP0 + 1: 0, OVERLAP0 + 2: 0,
    STATUS: 0, PERIODS: 0, ACT_PD: 0, ACT_CMP: 0,
}


def is_wait(addr):
    return WAIT0 <= addr < WAIT0 + WAIT_N


class Core:
    """u_pwm 的逐沿模型（spec 3.1-3.4）。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.run = 0          # mode = RUN
        self.K = 0
        self.aP = 0
        self.aC = [0, 0, 0]
        self.aD = 0
        self.hold = 0
        self.prev_r = [OFF, OFF, OFF]
        self.runlen = [1, 1, 1]
        self.H = [0, 0, 0]
        self.L = [0, 0, 0]
        self.zero = 0
        self.active = 0

    def ref(self, i):
        """当前拍第 i 对的参考电平（由当前状态算）。"""
        if not self.active:
            return OFF
        Pe = self.aP or 1
        K = self.K
        t = K if K < Pe else 2 * Pe - 1 - K
        c = self.aC[i]
        return HI if (c >= Pe or t + c >= Pe) else LO

    def step(self, en, period, cmp, dead, estop):
        """一个上升沿：en/period/cmp/dead/estop 是该沿采样到的输入。"""
        if not en:
            self.run = 0
            self.K = 0
            boundary = 0
        elif not self.run:
            self.run = 1
            boundary = 1
        else:
            Pe = self.aP or 1
            if self.K == 2 * Pe - 1:
                boundary = 1
            else:
                self.K += 1
                boundary = 0
        if boundary:
            self.K = 0
            self.aP = period & 0xFFFF
            self.aC = [c & 0xFFFF for c in cmp]
            self.aD = dead & 0xFF
        self.hold = 1 if (estop or (self.hold and not boundary)) else 0
        self.zero = boundary
        self.active = 1 if (self.run and not self.hold) else 0
        aD = self.aD
        for i in range(3):
            r = self.ref(i)
            if r == self.prev_r[i]:
                rl = self.runlen[i] + 1
                if rl > RUNCAP:
                    rl = RUNCAP
            else:
                rl = 1
            self.runlen[i] = rl
            self.prev_r[i] = r
            hc = (r == HI) and (self.H[i] or rl > aD)
            lc = (r == LO) and (self.L[i] or rl > aD)
            # 最后一级互锁 + 急停门控（spec 3.3）
            self.H[i] = 1 if (hc and not lc and not estop) else 0
            self.L[i] = 1 if (lc and not hc and not estop) else 0

    # ------------------------------------------------------------ 快进（只给生成器和 Top.idle 用）
    def quiet(self, en, estop):
        """在输入不变时，接下来有多少个沿保证不改变输出、不是边界、hold 不变（只有 K 和 runlen 走）。
        返回 0 表示下一个沿必须逐沿处理。要求上一个沿的输入与本次相同（调用方保证）。"""
        if not en:
            if self.run:
                return 0
            # STOP：输出全 0，K=0；hold 只在 estop=1 时置位
            if estop and not self.hold:
                return 0
            return 1 << 40
        if not self.run:
            return 0
        if estop and not self.hold:
            return 0
        Pe = self.aP or 1
        K = self.K
        q = 2 * Pe - 1 - K          # 下一个边界之前的沿数
        if q <= 0:
            return 0
        if not self.active:
            return q
        aD = self.aD
        for i in range(3):
            c = self.aC[i]
            r = self.prev_r[i]
            if 0 < c < Pe:
                lo_hi = Pe - c
                hi_lo = Pe + c
                if K < lo_hi:
                    q = min(q, lo_hi - K - 1)
                elif K < hi_lo:
                    q = min(q, hi_lo - K - 1)
            rl = self.runlen[i]
            if r == HI and not self.H[i]:
                q = min(q, aD - rl)       # 第 j = aD+1-rl 个沿打开
            elif r == LO and not self.L[i]:
                q = min(q, aD - rl)
            if q <= 0:
                return 0
        return q

    def jump(self, k):
        """快进 k 个安静的沿（quiet() >= k）。"""
        if self.run:
            self.K += k
        for i in range(3):
            rl = self.runlen[i] + k
            self.runlen[i] = RUNCAP if rl > RUNCAP else rl
        self.zero = 0


class Top:
    """顶层 pwm3_dt：主机寄存器、u_pwm、统计（spec 第 4、5 节）。"""

    def __init__(self):
        self.core = Core()
        self.reset()

    def reset(self):
        self.core.reset()
        self.ctrl = 0
        self.period = 0x3E8
        self.cmp = [0, 0, 0]
        self.dead = 0x10
        self.acc = [0] * 6        # H0 H1 H2 L0 L1 L2
        self.v = [0] * 6
        self.snap = [0] * 6
        self.mingap = [0xFFFF] * 3
        self.overlap = [0] * 3
        self.last = [None] * 3    # 'H' / 'L' / None：上一次为 1 的一边（期间一直 active）
        self.lastcyc = [0] * 3    # 那一边最后为 1 的拍
        self.pend = 0
        self.periods = 0
        self.cycle = 0            # 当前拍号（最近一个沿之后的那一拍）
        self.gaps_recorded = 0

    # -------------------------------------------------------------- 读（取沿 t 之前，第 t-1 拍的值）
    def status_value(self):
        c = self.core
        h = c.H[0] | (c.H[1] << 1) | (c.H[2] << 2)
        lo = c.L[0] | (c.L[1] << 1) | (c.L[2] << 2)
        hold = 1 if (c.run and not c.active) else 0
        return c.run | (hold << 1) | (self.pend << 2) | (h << 8) | (lo << 12)

    def read_value(self, addr):
        c = self.core
        if addr == ID:
            return ID_VALUE
        if addr == CTRL:
            return self.ctrl
        if addr == PERIOD:
            return self.period
        if CMP0 <= addr <= CMP2:
            return self.cmp[addr - CMP0]
        if addr == DEAD:
            return self.dead
        if addr == CLEAR:
            return self.pend << 1
        if HCNT0 <= addr <= HCNT0 + 5:
            return self.snap[addr - HCNT0]
        if MINGAP0 <= addr <= MINGAP0 + 2:
            return self.mingap[addr - MINGAP0]
        if OVERLAP0 <= addr <= OVERLAP0 + 2:
            return self.overlap[addr - OVERLAP0]
        if addr == STATUS:
            return self.status_value()
        if addr == PERIODS:
            return self.periods
        if addr == ACT_PD:
            return c.aP | (c.aD << 16)
        if addr == ACT_CMP:
            return c.aC[0] | (c.aC[1] << 16) | (c.aC[2] << 32)
        if is_wait(addr):
            return addr
        return 0

    # -------------------------------------------------------------- 统计处理（沿 n+1 处理第 n 拍）
    def _stats(self, clear_now, set_pend):
        c = self.core
        n = self.cycle
        zero = c.zero
        if zero and self.pend:
            clear_now = True
            self.pend = 0
        if set_pend:
            self.pend = 1
        if clear_now:
            self.mingap = [0xFFFF] * 3
            self.overlap = [0] * 3
        outs = c.H + c.L
        for j in range(6):
            x = outs[j]
            if not c.run:
                self.acc[j] = 0
                self.v[j] = 0
            elif zero:
                if self.v[j]:
                    self.snap[j] = self.acc[j]
                self.acc[j] = x
                self.v[j] = 1
            else:
                self.acc[j] += x
        for i in range(3):
            h, lo = c.H[i], c.L[i]
            if h and lo:
                if self.overlap[i] < 0xFFFFFFFF:
                    self.overlap[i] += 1
                self.last[i] = None
            elif not c.active:
                self.last[i] = None
            elif h:
                if self.last[i] == 'L':
                    g = min(n - self.lastcyc[i] - 1, 0xFFFE)
                    if g < self.mingap[i]:
                        self.mingap[i] = g
                    self.gaps_recorded += 1
                self.last[i] = 'H'
                self.lastcyc[i] = n
            elif lo:
                if self.last[i] == 'H':
                    g = min(n - self.lastcyc[i] - 1, 0xFFFE)
                    if g < self.mingap[i]:
                        self.mingap[i] = g
                    self.gaps_recorded += 1
                self.last[i] = 'L'
                self.lastcyc[i] = n
        if zero:
            self.periods = (self.periods + 1) & 0xFFFFFFFF

    # -------------------------------------------------------------- 一个上升沿
    def edge(self, read=None, write=None, rst=False):
        """read: 该沿采样到的读地址（或 None）；write: (addr, data)（或 None）。
        返回读到的值（普通读：本拍应答；WAIT：第 t+959 拍应答，值为索引）。"""
        if rst:
            self.reset()
            return None
        rdata = self.read_value(read) if read is not None else None
        clear_now = False
        set_pend = False
        if write is not None and write[0] == CLEAR:
            clear_now = bool(write[1] & 1)
            set_pend = bool(write[1] & 2)
        self._stats(clear_now, set_pend)
        self.core.step(self.ctrl & 1, self.period, self.cmp, self.dead, (self.ctrl >> 1) & 1)
        self.cycle += 1
        if write is not None:
            a, d = write
            if a == CTRL:
                self.ctrl = d & 3
            elif a == PERIOD:
                self.period = d & 0xFFFF
            elif CMP0 <= a <= CMP2:
                self.cmp[a - CMP0] = d & 0xFFFF
            elif a == DEAD:
                self.dead = d & 0xFF
        return rdata

    def idle(self, m):
        """m 个没有总线访问的沿；安静区间按事件跳跃。"""
        c = self.core
        en, estop = self.ctrl & 1, (self.ctrl >> 1) & 1
        while m > 0:
            q = 0 if c.zero else c.quiet(en, estop)
            if q >= 2 and m >= 2:
                k = min(q, m)
                self._bulk(k)
                m -= k
            else:
                self.edge()
                m -= 1

    def _bulk(self, k):
        c = self.core
        self._stats(False, False)          # 第 n 拍（非边界）
        rest = k - 1                       # 第 n+1 .. n+k-1 拍，输出与第 n 拍相同
        if rest > 0:
            outs = c.H + c.L
            for j in range(6):
                if c.run:
                    self.acc[j] += rest * outs[j]
            for i in range(3):
                if not c.active:
                    self.last[i] = None
                elif c.H[i] or c.L[i]:
                    self.lastcyc[i] = self.cycle + rest
        c.jump(k)
        self.cycle += k


# ------------------------------------------------------------------ 自检
def _selfcheck_examples():
    """spec 3.5 例 1、例 2。"""
    c = Core()
    c.reset()
    rows = []
    for n in range(13):
        c.step(1, 4, [1, 0, 4], 1, 0)
        rows.append((n, c.K, c.zero, c.active, c.H[0], c.L[0], c.H[1], c.L[1], c.H[2], c.L[2]))
    want = {0: (0, 1, 1, 0, 0, 0, 0, 0, 0), 1: (1, 0, 1, 0, 1, 0, 1, 1, 0), 2: (2, 0, 1, 0, 1, 0, 1, 1, 0),
            3: (3, 0, 1, 0, 0, 0, 1, 1, 0), 4: (4, 0, 1, 1, 0, 0, 1, 1, 0), 5: (5, 0, 1, 0, 0, 0, 1, 1, 0),
            6: (6, 0, 1, 0, 1, 0, 1, 1, 0), 7: (7, 0, 1, 0, 1, 0, 1, 1, 0), 8: (0, 1, 1, 0, 1, 0, 1, 1, 0),
            11: (3, 0, 1, 0, 0, 0, 1, 1, 0), 12: (4, 0, 1, 1, 0, 0, 1, 1, 0)}
    for n, w in want.items():
        assert rows[n][1:] == w, f"例1 第{n}拍 {rows[n][1:]} != {w}"
    # 例 2：P=100 C=30 D=5
    c.reset()
    hs, ls, per = [], [], -1
    for n in range(200 * 4):
        c.step(1, 100, [30, 0, 100], 5, 0)
        if c.zero:
            hs.append([0, 0, 0])
            ls.append([0, 0, 0])
        for i in range(3):
            hs[-1][i] += c.H[i]
            ls[-1][i] += c.L[i]
    assert hs[0] == [55, 0, 195] and ls[0] == [130, 195, 0], (hs[0], ls[0])
    assert hs[1] == [55, 0, 200] and ls[1] == [135, 200, 0], (hs[1], ls[1])
    return True


def _selfcheck_idle(n_cases=300, seed=1):
    """Top.idle（事件跳跃）与逐沿处理等价。"""
    import random
    rng = random.Random(seed)
    for case in range(n_cases):
        a, b = Top(), Top()
        for _ in range(rng.randint(3, 12)):
            P = rng.choice([0, 1, 2, 3, rng.randint(1, 20), rng.randint(1, 80)])
            wr = []
            if rng.random() < 0.3:
                wr.append((CTRL, rng.choice([0, 1, 1, 3])))
            wr.append((PERIOD, P))
            for k in range(3):
                wr.append((CMP0 + k, rng.choice([0, 1, P, P + 1, max(P - 1, 0), rng.randint(0, P + 2)])))
            wr.append((DEAD, rng.choice([0, 1, 2, rng.randint(0, 30), 255])))
            if rng.random() < 0.5:
                wr.append((CLEAR, rng.choice([1, 2, 3])))
            wr.append((CTRL, rng.choice([1, 1, 1, 3])))
            for w in wr:
                a.edge(write=w)
                b.edge(write=w)
                g = rng.choice([0, 1, 5, rng.randint(0, 300)])
                a.idle(g)
                for _ in range(g):
                    b.edge()
            g = rng.randint(0, 3000)
            a.idle(g)
            for _ in range(g):
                b.edge()
            for addr in list(RESET_VALUES) + [CLEAR]:
                assert a.read_value(addr) == b.read_value(addr), (case, hex(addr), a.read_value(addr), b.read_value(addr))
            assert a.cycle == b.cycle
            assert a.core.__dict__ == b.core.__dict__, (case, a.core.__dict__, b.core.__dict__)
    return True


if __name__ == "__main__":
    print("examples", _selfcheck_examples())
    print("idle", _selfcheck_idle())
