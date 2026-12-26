# Builder 自己的 bench：freq_meter 逐拍模型对拍（不证明任何需求）。
# 每个时钟下降沿：比较 reg_rvalid / reg_rdata 与按 spec 第 4、5 节写的逐拍模型，
# 测量进行中比较 u_src.sig、u_gate.gate 与合同 Conventions 的波形。
# 结果寄存器的期望值由合同 Conventions 的参考算法（解析 + 小配置时穷举）给出。
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

TOP = "freq_meter"

ID_VALUE = 0x4652_4551_4D54_5231
A_ID, A_N, A_H, A_H2, A_P, A_G = 0x0, 0x20, 0x21, 0x22, 0x23, 0x24
A_START, A_STATUS, A_COUNT, A_MAXW, A_MINW = 0x28, 0x29, 0x2A, 0x2B, 0x2C
A_NACC, A_NREJ, A_NDONE = 0x30, 0x31, 0x32
CFG = [A_N, A_H, A_H2, A_P, A_G]
C_CONST = 2  # E = W + P + G + C
M64 = (1 << 64) - 1


def is_wait(a):
    return 0x08000 <= a <= 0x0FFFF


def legal(c):
    n, h, h2, p, g = (c[a] for a in CFG)
    return (2 <= n <= (1 << 20) and 1 <= h <= n - 1 and 1 <= h2 <= n - 1
            and 0 <= p <= n - 1 and 1 <= g <= (1 << 24))


def conv_sig(N, H, H2, t):
    k, ph = divmod(t, N)
    return 1 if ph < (H if k % 2 == 0 else H2) else 0


def ref_analytic(N, H, H2, P, G):
    lo, hi = P, P + G - 1
    kmin = -(-lo // N)
    kmax = hi // N
    if kmax < kmin:
        return 0, 0, 0, 1
    cnt = kmax - kmin + 1
    hk = lambda k: H if k % 2 == 0 else H2
    last = kmax if kmax * N + hk(kmax) <= hi else kmax - 1
    if last < kmin:
        return cnt, 0, 0, 1
    ws = {hk(kmin)}
    if last > kmin:
        ws.add(hk(kmin + 1))
    return cnt, max(ws), min(ws), 0


def ref_brute(N, H, H2, P, G):
    lo, hi = P, P + G - 1
    prev = 0
    cnt = 0
    ws = []
    rise_t = None
    for t in range(0, hi + 2):
        s = conv_sig(N, H, H2, t)
        if s and not prev:
            rise_t = t
            if lo <= t <= hi:
                cnt += 1
        if not s and prev:
            if rise_t is not None and lo <= rise_t <= hi and lo <= t <= hi:
                ws.append(t - rise_t)
        prev = s
    if ws:
        return cnt, max(ws), min(ws), 0
    return cnt, 0, 0, 1


def ref(N, H, H2, P, G):
    r = ref_analytic(N, H, H2, P, G)
    if P + G < 4000:
        b = ref_brute(N, H, H2, P, G)
        assert r == b, f"ref mismatch {N,H,H2,P,G}: {r} vs {b}"
    return r


class Model:
    def __init__(self):
        self.tot = {"acc": 0, "rej": 0, "done": 0, "acc_busy_start": 0}
        self.reset()

    def reset(self):
        self.cfg = {a: 0 for a in CFG}
        self.busy = self.done = self.err = self.nop = 0
        self.count = self.maxw = self.minw = 0
        self.nacc = self.nrej = self.ndone = 0
        self.E = None
        self.W = None
        self.lat = None
        self.res = None
        self.pend = 0
        self.wc = 0
        self.rvalid = 0
        self.rdata = 0
        self.e = 0

    def status(self):
        return self.busy | (self.done << 1) | (self.err << 2) | (self.nop << 3)

    def mux(self, a):
        if a == A_ID:
            return ID_VALUE
        if a in self.cfg:
            return self.cfg[a]
        return {A_STATUS: self.status(), A_COUNT: self.count, A_MAXW: self.maxw,
                A_MINW: self.minw, A_NACC: self.nacc, A_NREJ: self.nrej,
                A_NDONE: self.ndone}.get(a, 0)

    def step(self, rd, wr, addr, wd):
        self.e += 1
        e = self.e
        old_mux = self.mux(addr) if rd else 0
        fin = self.busy and e == self.E
        start = wr and addr == A_START and (wd & 1)
        accept = start and not self.busy and legal(self.cfg)
        reject = start and not self.busy and not legal(self.cfg)
        if start and self.busy:
            self.tot["acc_busy_start"] += 1
        self.tot["acc"] += int(bool(accept))
        self.tot["rej"] += int(bool(reject))
        self.tot["done"] += int(bool(fin))
        if accept:
            self.lat = tuple(self.cfg[a] for a in CFG)
            N, H, H2, P, G = self.lat
            self.W = e
            self.E = e + P + G + C_CONST
            self.res = ref(N, H, H2, P, G)
            self.busy, self.done, self.err, self.nop = 1, 0, 0, 0
            self.count = self.maxw = self.minw = 0
            self.nacc = (self.nacc + 1) & 0xFFFFFFFF
        elif reject:
            self.err = 1
            self.nrej = (self.nrej + 1) & 0xFFFFFFFF
        elif fin:
            self.busy, self.done = 0, 1
            self.count, self.maxw, self.minw, self.nop = self.res
            self.ndone = (self.ndone + 1) & 0xFFFFFFFF
        if wr and addr in self.cfg:
            self.cfg[addr] = wd & M64
        # read path (L = 1)
        self.rvalid = 0
        if self.pend:
            if not self.busy or self.wc == 999:
                self.rvalid, self.rdata, self.pend = 1, 0, 0
            else:
                self.wc += 1
        elif rd:
            if is_wait(addr):
                if not self.busy:
                    self.rvalid, self.rdata = 1, 0
                else:
                    self.pend, self.wc = 1, 1
            else:
                self.rvalid, self.rdata = 1, old_mux

    def fast_forward(self, n):
        assert not self.pend
        if self.busy and self.e < self.E <= self.e + n:
            self.busy, self.done = 0, 1
            self.count, self.maxw, self.minw, self.nop = self.res
            self.ndone = (self.ndone + 1) & 0xFFFFFFFF
        self.e += n


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.m = Model()
        self.checks = 0
        self.responses = 0
        self.sig_checks = 0

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        await self.reset()

    async def reset(self):
        d = self.dut
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        for _ in range(3):
            await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.rst_n.value = 1
        self.m.reset()
        # 复位后的值
        self.check()

    def check(self):
        d = self.dut
        m = self.m
        rv = int(d.reg_rvalid.value)
        assert rv == m.rvalid, f"edge {m.e}: rvalid {rv} != model {m.rvalid}"
        if rv:
            rdv = int(d.reg_rdata.value)
            assert rdv == m.rdata, f"edge {m.e}: rdata {rdv:#x} != model {m.rdata:#x}"
            self.responses += 1
        self.checks += 1
        if m.W is not None and m.e >= m.W + 1:
            N, H, H2, P, G = m.lat
            t = m.e - (m.W + 1)
            s = int(d.u_src.sig.value)
            assert s == conv_sig(N, H, H2, t), f"edge {m.e}: sig {s} tick {t} cfg {m.lat}"
            gt = 1 if P <= t <= P + G - 1 else 0
            assert int(d.u_gate.gate.value) == gt, f"edge {m.e}: gate tick {t}"
            self.sig_checks += 1

    async def cyc(self, rd=0, wr=0, addr=0, wd=0):
        d = self.dut
        d.reg_read.value = rd
        d.reg_write.value = wr
        d.reg_addr.value = addr
        d.reg_wdata.value = wd & M64
        await FallingEdge(d.clk)
        self.m.step(rd, wr, addr, wd & M64)
        self.check()

    async def idle(self, n):
        for _ in range(n):
            await self.cyc()

    async def skip(self, n):
        """跳过 n 拍（不逐拍比较），只在没有挂起读时用。"""
        d = self.dut
        d.reg_read.value = 0
        d.reg_write.value = 0
        await Timer(10 * n - 2, "ns")   # 落在第 n 个上升沿之后 3 ns
        await FallingEdge(d.clk)
        self.m.fast_forward(n)
        self.check()

    async def write(self, a, v):
        await self.cyc(wr=1, addr=a, wd=v)

    async def read(self, a):
        await self.cyc(rd=1, addr=a)

    async def drain(self, limit=1100):
        for _ in range(limit):
            if not self.m.pend:
                break
            await self.cyc()

    async def read_all(self):
        for a in [A_ID] + CFG + [A_START, A_STATUS, A_COUNT, A_MAXW, A_MINW,
                                  A_NACC, A_NREJ, A_NDONE, 0x1, 0x3FFFF, 0x2D, 0x7FFF, 0x10000]:
            await self.read(a)

    async def measure(self, cfg, long_ok=True):
        for a, v in zip(CFG, cfg):
            await self.write(a, v)
        await self.write(A_START, 1)
        m = self.m
        if m.busy and m.E - m.e > 50 and long_ok:
            await self.skip(m.E - m.e - 6)
        while m.busy:
            await self.read(A_STATUS)
        await self.idle(1)
        for a in [A_STATUS, A_COUNT, A_MAXW, A_MINW]:
            await self.read(a)


def rand_cfg(rng, nmax=40, gmax=150):
    n = rng.randint(2, nmax)
    return [n, rng.randint(1, n - 1), rng.randint(1, n - 1), rng.randint(0, n - 1),
            rng.randint(1, gmax)]


def bad_value(rng, a, c):
    n = c[0]
    choices = {
        A_N: [0, 1, (1 << 20) + 1, 1 << 63, (1 << 32) + 5, M64],
        A_H: [0, n, n + 1, 1 << 40 | 1],
        A_H2: [0, n, 1 << 63 | 1],
        A_P: [n, n + 7, 1 << 33],
        A_G: [0, (1 << 24) + 1, 1 << 63 | 5, (1 << 25) | 1],
    }
    return rng.choice(choices[a])


@cocotb.test()
async def test_reset_and_endpoints(dut):
    b = Bench(dut)
    await b.start()
    await b.read_all()
    # 例 1、例 2
    await b.measure([10, 3, 5, 0, 22])
    assert b.m.count == 3 and b.m.maxw == 5 and b.m.minw == 3 and b.m.nop == 0
    await b.measure([10, 3, 5, 0, 3])
    assert b.m.count == 1 and b.m.nop == 1
    await b.measure([10, 3, 5, 0, 4])
    assert b.m.maxw == 3 and b.m.minw == 3
    N20, G24 = 1 << 20, 1 << 24
    cases = [
        [2, 1, 1, 0, 1], [2, 1, 1, 1, 1], [2, 1, 1, 0, G24], [2, 1, 1, 1, G24],
        [N20, N20 - 1, 1, N20 - 1, G24], [N20, 1, N20 - 1, 0, G24],
        [N20, N20 - 1, N20 - 1, 0, 3 * N20], [N20, 1, 1, 0, N20 + 1],
        [N20, N20 - 1, 1, 0, N20 - 1], [N20, N20 - 1, 1, 0, N20],
        [7, 6, 6, 0, 100], [7, 6, 1, 6, 1], [7, 1, 6, 6, 9],
        [10, 3, 5, 0, 23], [10, 3, 5, 0, 24], [10, 3, 5, 0, 14], [10, 3, 5, 0, 15],
        [10, 3, 5, 0, 16], [10, 3, 5, 1, 13], [10, 9, 9, 9, 1], [10, 9, 9, 9, 2],
        [3, 2, 2, 2, 2], [3, 1, 2, 0, 10],
    ]
    for c in cases:
        await b.measure(c)
    await b.read_all()
    dut._log.info(f"checks {b.checks} responses {b.responses} sig {b.sig_checks}")


@cocotb.test()
async def test_wait_window(dut):
    b = Bench(dut)
    await b.start()
    # 空闲时 WAIT
    await b.read(0x08000)
    await b.read(0x0FFFF)
    await b.idle(2)
    # 长测量：挂满 1000 拍
    for a, v in zip(CFG, [1000, 3, 7, 5, 5000]):
        await b.write(a, v)
    await b.write(A_START, 1)
    for j in range(7):
        await b.read(0x08000 + j)
        await b.idle(1003 if j % 2 else 999)   # 挂起中的读（下面混入）被忽略
    # 挂起中再读、写
    await b.read(0x08100)
    await b.read(A_STATUS)
    await b.write(A_N, 5)
    await b.write(A_START, 1)
    await b.drain()
    await b.idle(3)
    # 测量在挂起中结束：提前应答
    for a, v in zip(CFG, [1000, 3, 7, 5, 1500]):
        await b.write(a, v)
    await b.write(A_START, 1)
    await b.read(0x09000)
    await b.drain()
    await b.read(0x09001)
    await b.drain()
    await b.read(A_COUNT)
    # 零间隔：START 后紧跟 WAIT / 普通读
    for g in range(1, 6):
        for a, v in zip(CFG, [4, 1, 3, 0, g]):
            await b.write(a, v)
        await b.write(A_START, 1)
        await b.read(0x0ABCD)
        await b.drain()
        await b.read(A_STATUS)
        await b.read(A_MAXW)
    dut._log.info(f"checks {b.checks} responses {b.responses}")


@cocotb.test()
async def test_random(dut):
    rng = random.Random(12345)
    b = Bench(dut)
    await b.start()
    c = rand_cfg(rng)
    for i in range(60000):
        r = rng.random()
        if r < 0.03:
            # 整组写入一个新的合法配置（可能在测量进行中）
            c = rand_cfg(rng)
            for a, v in zip(CFG, c):
                await b.write(a, v)
        elif r < 0.10:
            a = rng.choice(CFG)
            if rng.random() < 0.85:
                if rng.random() < 0.3:
                    c = rand_cfg(rng)
                    v = c[CFG.index(a)]
                else:
                    v = c[CFG.index(a)]
            else:
                v = bad_value(rng, a, c)
            await b.write(a, v)
        elif r < 0.17:
            await b.write(A_START, rng.choice([1, 1, 1, 0, 2, M64, 1 | (1 << 40)]))
        elif r < 0.19:
            await b.write(rng.choice([A_STATUS, A_COUNT, A_ID, A_NACC, 0x08000, 0x2F]), rng.getrandbits(64))
        elif r < 0.55:
            a = rng.choice([A_ID] + CFG + [A_START, A_STATUS, A_STATUS, A_COUNT, A_MAXW,
                                            A_MINW, A_NACC, A_NREJ, A_NDONE, rng.getrandbits(18)])
            await b.read(a)
        elif r < 0.58:
            await b.read(rng.randint(0x08000, 0x0FFFF))
        elif r < 0.582:
            # 复位穿插
            await b.reset()
        else:
            await b.cyc()
        if i % 5000 == 0 and not b.m.busy:
            # 偶尔做一次稍长的测量
            await b.drain()
            c = rand_cfg(rng, nmax=3000, gmax=20000)
            await b.measure(c)
    t = b.m.tot
    dut._log.info(f"checks {b.checks} responses {b.responses} sig {b.sig_checks} totals {t}")
    assert t["acc"] > 100 and t["rej"] > 50 and t["done"] > 100 and t["acc_busy_start"] > 50
