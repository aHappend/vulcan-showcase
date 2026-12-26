# Builder 的自测（bench/）：逐拍精确的参考模型，每拍一个访问（board_replay 写后紧跟访问的节奏），
# 全位核对每个读应答的值和拍数（本设计：采样沿之后第 2 拍应答；DONE 在接受沿后第 19 个沿）。
# 不证明任何要求；要求由 Verifier 的 tests/ 证明。
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

TOP = "movavg"

READ_LAT = 2      # 应答在采样沿后第 2 拍（模型：采样沿 e，应答在沿 e+1 之后的那一拍可见）
DONE_LAT = 19     # 接受沿 e 的样本在沿 e+19 进入输出缓冲

ID_VALUE = 0x4D41564700000001
A_ID, A_CTRL, A_N, A_SAMPLE, A_OUT, A_STATUS, A_DROP, A_ACC, A_POP = range(9)
M64 = (1 << 64) - 1


def to_u(v):
    try:
        return v.to_unsigned()
    except AttributeError:
        return int(v)


def ref_avg(s, n):
    a = abs(s)
    q = (2 * a + n) // (2 * n)
    return -q if s < 0 else q


class Model:
    def __init__(self):
        self.reset()

    def reset(self):
        self.n = 1
        self.hist = []        # 清空以来的样本（最近 256 个）
        self.c = 0            # 清空以来接受数
        self.ready = []       # 已算好的输出字
        self.inflight = []    # (done_edge, word)
        self.ovf = 0
        self.nerr = 0
        self.drop = 0
        self.acc = 0
        self.pop = 0

    def occ(self):
        return len(self.ready) + len(self.inflight)

    def status(self):
        r = len(self.ready)
        o = self.occ()
        return (r | (o << 16) | (min(self.c, 256) << 32) | (self.ovf << 48) | (self.nerr << 49)
                | (int(o != r) << 50))

    def read_value(self, addr):
        if addr == A_ID:
            return ID_VALUE
        if addr == A_N:
            return self.n
        if addr == A_OUT:
            return self.ready[0] if self.ready else 0
        if addr == A_STATUS:
            return self.status()
        if addr == A_DROP:
            return self.drop
        if addr == A_ACC:
            return self.acc & M64
        if addr == A_POP:
            return self.pop & M64
        return 0

    def edge(self, e, acc):
        """acc: None | ('r', addr) | ('w', addr, data). 返回读值（沿之前的状态）或 None。"""
        rv = None
        if acc is not None and acc[0] == 'r':
            rv = self.read_value(acc[1])
        done = bool(self.inflight) and self.inflight[0][0] == e
        if acc is not None and acc[0] == 'w' and acc[1] == A_CTRL:
            d = acc[2]
            if d & 1:
                self.hist = []
                self.c = 0
                self.ready = []
                self.inflight = []
                done = False
            if d & 2:
                self.ovf = self.nerr = 0
                self.drop = 0
        if done:
            r_pre = len(self.ready)
            self.ready.append(self.inflight.pop(0)[1])
        else:
            r_pre = len(self.ready)
        occ_pre = self.occ() - (0)  # inflight 已出一个、ready 进一个，occ 不变
        if acc is not None and acc[0] == 'r' and acc[1] == A_OUT and r_pre > 0:
            self.ready.pop(0)
            self.pop += 1
        if acc is not None and acc[0] == 'w':
            addr, d = acc[1], acc[2]
            if addr == A_N:
                if 1 <= d <= 256:
                    self.n = d
                else:
                    self.nerr = 1
            elif addr == A_SAMPLE:
                # occ_pre：沿之前的 OCC（DONE 不改变 OCC；同沿没有弹出）
                if occ_pre < 1024:
                    x = d & 0xFFFF
                    x = x - 0x10000 if x & 0x8000 else x
                    self.hist.append(x)
                    if len(self.hist) > 256:
                        self.hist.pop(0)
                    seq = self.c & 0xFFFF
                    self.c += 1
                    nn = min(self.n, self.c, 256)
                    s = sum(self.hist[-nn:])
                    avg = ref_avg(s, nn)
                    word = (1 << 63) | (seq << 32) | (nn << 16) | (avg & 0xFFFF)
                    self.inflight.append((e + DONE_LAT, word))
                    self.acc += 1
                else:
                    self.ovf = 1
                    self.drop = min(self.drop + 1, 0xFFFFFFFF)
        return rv


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.m = Model()
        self.e = 0
        self.expect = {}      # edge -> value：在该沿之后的那一拍 reg_rvalid 应为 1
        self.reads = 0
        self.valid_pops = 0

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        for _ in range(4):
            await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.rst_n.value = 1
        self.m.reset()

    async def cycle(self, acc):
        d = self.dut
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        d.reg_write.value = 0
        if acc is not None:
            if acc[0] == 'r':
                d.reg_read.value = 1
                d.reg_addr.value = acc[1]
            else:
                d.reg_write.value = 1
                d.reg_addr.value = acc[1]
                d.reg_wdata.value = acc[2] & M64
        await RisingEdge(d.clk)
        self.e += 1
        rv = self.m.edge(self.e, acc)
        if rv is not None:
            self.expect[self.e + READ_LAT - 1] = (rv, acc)
        await ReadOnly()
        v = to_u(d.reg_rvalid.value)
        exp = self.expect.pop(self.e, None)
        if exp is None:
            assert v == 0, f"edge {self.e}: 多余的 reg_rvalid"
        else:
            assert v == 1, f"edge {self.e}: 读 {exp[1]} 没有应答"
            got = to_u(d.reg_rdata.value)
            assert got == exp[0], f"edge {self.e}: 读 {exp[1]} 得 {got:#018x}，应为 {exp[0]:#018x}"
            self.reads += 1
            if exp[1][1] == A_OUT and (got >> 63):
                self.valid_pops += 1

    async def idle(self, k):
        for _ in range(k):
            await self.cycle(None)

    async def drain_pop(self):
        # 等流水线排空，再一拍一个弹出全部
        await self.idle(DONE_LAT + 2)
        k = len(self.m.ready)
        for _ in range(k):
            await self.cycle(('r', A_OUT))
        await self.cycle(('r', A_OUT))        # 读空
        await self.cycle(('r', A_STATUS))
        await self.idle(3)


def gen_samples(rng, kind, k):
    if kind == 'rand':
        return [rng.randint(-32768, 32767) for _ in range(k)]
    if kind == 'max':
        return [32767] * k
    if kind == 'min':
        return [-32768] * k
    if kind == 'alt':
        a = rng.choice([32767, rng.randint(1, 32767)])
        b = rng.choice([-32768, -rng.randint(1, 32768)])
        return [a if i % 2 == 0 else b for i in range(k)]
    # step
    p = rng.randint(1, k - 1)
    lo, hi = rng.choice([(-32768, 32767), (32767, -32768), (rng.randint(-32768, 32767), rng.randint(-32768, 32767))])
    return [lo] * p + [hi] * (k - p)


@cocotb.test()
async def bench_reset_and_regs(dut):
    b = Bench(dut)
    await b.start()
    for a in [A_ID, A_CTRL, A_N, A_SAMPLE, A_OUT, A_STATUS, A_DROP, A_ACC, A_POP, 9, 0x3FFFF, 0x20004]:
        await b.cycle(('r', a))
    # 无效 N
    for w in [0, 257, 511, 0x1_0000_0001, 1 << 63, 0x100 | (1 << 9)]:
        await b.cycle(('w', A_N, w))
        await b.cycle(('r', A_N))
        await b.cycle(('r', A_STATUS))
    await b.cycle(('w', A_N, 256))
    await b.cycle(('r', A_N))
    await b.cycle(('w', A_CTRL, 2))
    await b.cycle(('r', A_STATUS))
    # 写未映射/只读寄存器无效
    await b.cycle(('w', 0x20002, 5))
    await b.cycle(('w', A_STATUS, M64))
    await b.cycle(('r', A_N))
    # 复位中途：挂起的读被丢弃
    await b.cycle(('w', A_SAMPLE, 100))
    await b.cycle(('r', A_STATUS))
    await FallingEdge(dut.clk)
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.rst_n.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
        await ReadOnly()
        assert to_u(dut.reg_rvalid.value) == 0
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    b.m.reset()
    b.expect.clear()
    for a in [A_N, A_STATUS, A_ACC, A_OUT]:
        await b.cycle(('r', a))
    await b.idle(3)


@cocotb.test()
async def bench_every_n(dut):
    rng = random.Random(1)
    b = Bench(dut)
    await b.start()
    kinds = ['rand', 'max', 'min', 'alt', 'step']
    for n in range(1, 257):
        await b.cycle(('w', A_CTRL, 1))
        await b.cycle(('w', A_N, n))
        for x in gen_samples(rng, kinds[n % 5], n + 8):
            await b.cycle(('w', A_SAMPLE, x & 0xFFFF | (rng.getrandbits(48) << 16)))
        await b.drain_pop()
    dut._log.info(f"reads={b.reads} valid_pops={b.valid_pops}")


@cocotb.test()
async def bench_window_change_example(dut):
    b = Bench(dut)
    await b.start()
    await b.cycle(('w', A_CTRL, 1))
    await b.cycle(('w', A_N, 4))
    for x in [10, 20, 30, 40]:
        await b.cycle(('w', A_SAMPLE, x))
    await b.cycle(('w', A_N, 2))
    await b.cycle(('w', A_SAMPLE, 50))
    await b.cycle(('w', A_N, 4))
    await b.cycle(('w', A_SAMPLE, 60))
    await b.drain_pop()
    # (-1,-2) -> -2, (1,2) -> 2
    for pair in [(-1, -2), (1, 2)]:
        await b.cycle(('w', A_CTRL, 1))
        await b.cycle(('w', A_N, 2))
        for x in pair:
            await b.cycle(('w', A_SAMPLE, x & 0xFFFF))
        await b.drain_pop()


@cocotb.test()
async def bench_overflow(dut):
    rng = random.Random(2)
    b = Bench(dut)
    await b.start()
    await b.cycle(('w', A_CTRL, 3))
    await b.cycle(('w', A_N, 7))
    for i in range(1030):
        await b.cycle(('w', A_SAMPLE, rng.randint(0, 0xFFFF)))
        if i in (1022, 1023, 1024):
            await b.cycle(('r', A_STATUS))
    await b.cycle(('r', A_STATUS))
    await b.cycle(('r', A_DROP))
    await b.idle(25)
    await b.cycle(('r', A_STATUS))
    # 弹出一个，再写一个：恰好接受一个
    await b.cycle(('r', A_OUT))
    await b.cycle(('w', A_SAMPLE, 5))
    await b.cycle(('w', A_SAMPLE, 6))
    await b.cycle(('r', A_STATUS))
    await b.drain_pop()
    await b.cycle(('r', A_DROP))
    await b.cycle(('w', A_CTRL, 2))
    await b.cycle(('r', A_DROP))
    await b.cycle(('r', A_STATUS))


@cocotb.test()
async def bench_random_long(dut):
    """一次清空后 >65,536 个样本，每拍一个访问，穿插改 N、弹出、读状态；之后穿插清空。"""
    rng = random.Random(3)
    b = Bench(dut)
    await b.start()
    await b.cycle(('w', A_CTRL, 1))
    phase_cycles = 230000
    for i in range(phase_cycles + 60000):
        if i == phase_cycles:
            assert b.m.c > 65536 + 1024, f"c={b.m.c}"
        r = rng.random()
        allow_clear = i >= phase_cycles
        occ = b.m.occ()
        # 偶尔压满缓冲
        burst = (i // 20000) % 3 == 2
        if r < (0.55 if burst else 0.47):
            acc = ('w', A_SAMPLE, rng.choice([rng.getrandbits(64), 0x7FFF, 0x8000, 0xFFFF, 1, 0]))
        elif r < (0.60 if burst else 0.93):
            acc = ('r', A_OUT)
        elif r < 0.95:
            acc = ('r', A_STATUS)
        elif r < 0.965:
            v = rng.choice([rng.randint(1, 256), rng.randint(1, 256), 1, 256, 0, 257, rng.getrandbits(64)])
            acc = ('w', A_N, v)
        elif r < 0.975:
            acc = ('r', rng.choice([A_N, A_DROP, A_ACC, A_POP, A_ID, 9]))
        elif r < 0.98:
            acc = ('w', A_CTRL, 2)
        elif allow_clear and r < 0.9805:
            acc = ('w', A_CTRL, rng.choice([1, 3]))
        elif r < 0.99:
            acc = None
        else:
            acc = ('w', A_SAMPLE, rng.getrandbits(16))
        _ = occ
        await b.cycle(acc)
    dut._log.info(f"c={b.m.c} acc={b.m.acc} drop={b.m.drop} pops={b.valid_pops} reads={b.reads}")
    assert b.m.acc > 70000
    await b.drain_pop()
