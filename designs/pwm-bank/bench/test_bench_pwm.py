"""Builder 的 bench：pwm_bank 逐拍随机模型对比（spec/architecture.md §3 R1-R8、§4、§5）。

每拍：下降沿驱动输入，上升沿后 ReadOnly 比较 reg_rvalid / reg_rdata 与 Python 逐拍模型。
不证明任何需求（bench/ 的运行只供 Builder 自查）。
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer

TOP = "pwm_bank"
M32 = 0xFFFFFFFF
NCH = 8


def u(v):
    try:
        return v.to_unsigned()
    except AttributeError:
        return int(v)


class Model:
    def __init__(self):
        self.reset()

    def reset(self):
        self.period = [0] * NCH
        self.pm1 = [M32] * NCH
        self.duty = [0] * NCH
        self.count = [0] * NCH
        self.high = [0] * NCH
        self.wraps = [0] * NCH
        self.enable = 0
        self.rem = 0
        self.rvalid = 0
        self.rdata = 0

    @property
    def busy(self):
        return 1 if self.rem else 0

    def read_val(self, a):
        if a == 0:
            return self.rem
        if a == 1:
            return self.busy
        if a == 3:
            return self.enable
        if 0x100 <= a <= 0x13F:
            ch, f = (a >> 3) & 7, a & 7
            return [self.period, self.duty, self.count, self.high, self.wraps, None, None, None][f][ch] \
                if f <= 4 else 0
        return 0

    def advance(self):
        for i in range(NCH):
            if (self.enable >> i) & 1:
                c = self.count[i]
                if c < self.duty[i]:
                    self.high[i] = (self.high[i] + 1) & M32
                if c >= self.pm1[i]:
                    self.count[i] = 0
                    self.wraps[i] = (self.wraps[i] + 1) & M32
                else:
                    self.count[i] = c + 1
        self.rem -= 1

    def write(self, a, wd64):
        wd = wd64 & M32
        if a == 0:
            if wd:
                self.rem = wd
        elif a == 2:
            for i in range(NCH):
                self.count[i] = self.high[i] = self.wraps[i] = 0
        elif a == 3:
            self.enable = wd
        elif 0x100 <= a <= 0x13F:
            ch, f = (a >> 3) & 7, a & 7
            if f == 0:
                self.period[ch] = wd
                self.pm1[ch] = (wd - 1) & M32
            elif f == 1:
                self.duty[ch] = wd

    def edge(self, rst_n, rd, wr, a, wd):
        if not rst_n:
            self.reset()
            return
        rv = self.read_val(a) if rd else 0
        if self.busy:
            self.advance()          # 运行拍；写被忽略（R5）
        elif wr:
            self.write(a, wd)
        self.rvalid = 1 if rd else 0
        self.rdata = rv


UNMAPPED = [0x004, 0x0FF, 0x105, 0x106, 0x107, 0x13D, 0x140, 0x141, 0x1FF, 0x200,
            0x10000, 0x10001, 0x10003, 0x10100, 0x10102, 0x20100, 0x30100, 0x3FFFF,
            0x2000, 0x8100, 0x4100]


def rand_addr(rng):
    r = rng.random()
    if r < 0.30:
        return rng.choice([0, 0, 1, 1, 2, 3, 3])
    if r < 0.90:
        return 0x100 + 8 * rng.randrange(NCH) + rng.randrange(5)
    if r < 0.95:
        return rng.choice(UNMAPPED)
    return rng.randrange(1 << 18)


def rand_wdata(rng, a, m):
    hi = rng.getrandbits(32) << 32 if rng.random() < 0.5 else 0
    if a == 0:
        r = rng.random()
        if r < 0.10:
            n = 0
        elif r < 0.35:
            n = rng.choice([1, 2])
        elif r < 0.93:
            n = rng.randint(3, 40)
        else:
            n = rng.randint(100, 400)
        return hi | n
    if a == 3:
        return hi | (rng.getrandbits(32) if rng.random() < 0.3 else rng.getrandbits(8))
    if 0x100 <= a <= 0x13F and (a & 7) == 0:      # PERIOD
        v = rng.choice([0, 1, 1, 2, 3, rng.randint(1, 20), rng.randint(1, 20),
                        rng.randint(1, 200), rng.getrandbits(32), M32])
        return hi | v
    if 0x100 <= a <= 0x13F and (a & 7) == 1:      # DUTY
        p = m.period[(a >> 3) & 7]
        v = rng.choice([0, 0, p, (p + 1) & M32, rng.randint(0, 20), rng.randint(0, 200),
                        M32, rng.getrandbits(32), max(p - 1, 0)])
        return hi | v
    return rng.getrandbits(64)


async def drive(dut, rst_n, rd, wr, a, wd):
    dut.rst_n.value = rst_n
    dut.reg_read.value = rd
    dut.reg_write.value = wr
    dut.reg_addr.value = a
    dut.reg_wdata.value = wd


async def cycle(dut, m, rst_n, rd, wr, a, wd, where=""):
    """调用时位于下降沿之后：驱动，等上升沿，比较。返回后位于 ReadOnly。"""
    await drive(dut, rst_n, rd, wr, a, wd)
    await RisingEdge(dut.clk)
    m.edge(rst_n, rd, wr, a, wd)
    await ReadOnly()
    got_v = u(dut.reg_rvalid.value)
    got_d = u(dut.reg_rdata.value)
    assert got_v == m.rvalid, f"{where} rvalid {got_v} != {m.rvalid} (rd={rd} wr={wr} a={a:#x})"
    assert got_d == m.rdata, f"{where} rdata {got_d:#x} != {m.rdata:#x} (rd={rd} a={a:#x})"


async def start(dut, m):
    Clock(dut.clk, 10, unit="ns").start()
    await drive(dut, 0, 0, 0, 0, 0)
    await FallingEdge(dut.clk)
    for _ in range(3):
        await cycle(dut, m, 0, 0, 0, 0, 0, "reset")
        await FallingEdge(dut.clk)


async def scan_all(dut, m, where):
    """读出全部映射寄存器（背靠背读），逐一与模型比较。"""
    addrs = [0, 1, 3] + [0x100 + 8 * i + f for i in range(NCH) for f in range(5)]
    for a in addrs:
        await cycle(dut, m, 1, 1, 0, a, 0, where)
        await FallingEdge(dut.clk)


@cocotb.test()
async def test_random_cycles(dut):
    """逐拍随机：读写、零间隔、运行中写、复位、未映射与别名索引。"""
    rng = random.Random(12345)
    m = Model()
    await start(dut, m)
    # 复位值（R1）
    await scan_all(dut, m, "after reset")
    n_cycles = 200_000
    stats = dict(reads=0, writes=0, ign=0, runs=0, resets=0)
    i = 0
    while i < n_cycles:
        r = rng.random()
        if r < 0.0015:
            for _ in range(rng.randint(1, 3)):
                rd = rng.random() < 0.5
                wr = rng.random() < 0.5
                a = rand_addr(rng)
                await cycle(dut, m, 0, rd, wr, a, rand_wdata(rng, a, m), f"cyc{i} rst")
                await FallingEdge(dut.clk)
                i += 1
            stats["resets"] += 1
            continue
        op = rng.random()
        a = rand_addr(rng)
        rd = wr = 0
        if op < 0.45:
            rd = 1
        elif op < 0.75:
            wr = 1
        elif op < 0.77:
            rd = wr = 1                      # 同拍读写（R3），shell 不会这样做
        wd = rand_wdata(rng, a, m) if wr else rng.getrandbits(64)
        if wr:
            stats["writes"] += 1
            if m.busy:
                stats["ign"] += 1
            elif a == 0 and (wd & M32):
                stats["runs"] += 1
        stats["reads"] += rd
        await cycle(dut, m, 1, rd, wr, a, wd, f"cyc{i}")
        await FallingEdge(dut.clk)
        i += 1
    await scan_all(dut, m, "end")
    dut._log.info(f"stats {stats}")


@cocotb.test()
async def test_long_runs(dut):
    """大 N：配置 8 通道（含 PERIOD=0/1、DUTY=0/≥PERIOD、未使能），RUN=N≥300,000，
    运行中按 Timer 跳过，最后几拍逐拍比较 BUSY/RUN 读出，再读出全部寄存器；不 CLEAR 续跑。"""
    rng = random.Random(777)
    m = Model()
    await start(dut, m)
    cfgs = [
        [(0, 5), (1, 0), (1, 1), (7, 0), (7, 7), (7, 9), (1000, 300), (65536, M32)],
        [(3, 1), (0, 0), (2, 5), (100000, 50000), (1, 1), (12345, 12346), (5, 2), (0, M32)],
    ]
    for rep, cfg in enumerate(cfgs + cfgs):
        for ch, (p, d) in enumerate(cfg):
            await cycle(dut, m, 1, 0, 1, 0x100 + 8 * ch, p | (rng.getrandbits(32) << 32), "cfg")
            await FallingEdge(dut.clk)
            await cycle(dut, m, 1, 0, 1, 0x101 + 8 * ch, d, "cfg")
            await FallingEdge(dut.clk)
        en = 0xFF if rep % 2 == 0 else 0x5F
        await cycle(dut, m, 1, 0, 1, 3, en, "en")
        await FallingEdge(dut.clk)
        n = 300_000 + rng.randint(0, 200_000)
        await cycle(dut, m, 1, 0, 1, 0, n, "run")       # 沿 W
        await FallingEdge(dut.clk)
        # 零间隔读 BUSY，再读 RUN
        await cycle(dut, m, 1, 1, 0, 1, 0, "busy0")
        await FallingEdge(dut.clk)
        await cycle(dut, m, 1, 1, 0, 0, 0, "rem0")
        await FallingEdge(dut.clk)
        skip = n - 10
        await drive(dut, 1, 0, 0, 0, 0)
        await Timer(skip * 10, unit="ns")
        for _ in range(skip):
            m.edge(1, 0, 0, 0, 0)
        for k in range(20):
            await cycle(dut, m, 1, 1, 0, k % 2, 0, f"tail{k}")
            await FallingEdge(dut.clk)
        await scan_all(dut, m, f"long{rep}")
        dut._log.info(f"long run {rep}: N={n} count={m.count} wraps={m.wraps} high={m.high}")


@cocotb.test()
async def test_directed_edges(dut):
    """N=1、N=2：沿 W+N 上的写被忽略、沿 W+N+1 上的写生效，零间隔 CLEAR 被忽略。"""
    m = Model()
    await start(dut, m)
    await cycle(dut, m, 1, 0, 1, 0x100, 1, "")      # PERIOD0=1
    await FallingEdge(dut.clk)
    await cycle(dut, m, 1, 0, 1, 0x101, 1, "")      # DUTY0=1
    await FallingEdge(dut.clk)
    await cycle(dut, m, 1, 0, 1, 3, 1, "")
    await FallingEdge(dut.clk)
    for n in (1, 2, 3):
        for gap_ops in range(n + 2):
            await cycle(dut, m, 1, 0, 1, 0, n, f"run{n}")
            await FallingEdge(dut.clk)
            for k in range(gap_ops):
                await cycle(dut, m, 1, 1, 0, k % 2, 0, f"r{n}.{k}")
                await FallingEdge(dut.clk)
            # 这一拍的写：k=gap_ops 处，落在窗口内或刚过窗口
            await cycle(dut, m, 1, 0, 1, 2, 0, f"clr{n}")
            await FallingEdge(dut.clk)
            await scan_all(dut, m, f"d{n}.{gap_ops}")
