# Builder 自己的 bench（不作证据）：参考模型逐拍比对 mac_bank。
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

TOP = "mac_bank"

M64 = (1 << 64) - 1
ID_VALUE = 0x4D414342414E4B01
INT32_MIN = -(1 << 31)
INT32_MAX = (1 << 31) - 1


def s32(x):
    x &= 0xFFFFFFFF
    return x - (1 << 32) if x & 0x80000000 else x


class Model:
    def __init__(self):
        self.reset()

    def reset(self):
        self.acc = [0] * 8
        self.cnt = [0] * 8
        self.gops = 0

    def write(self, addr, v):
        if 0x10 <= addr <= 0x17:
            i = addr - 0x10
            self.acc[i] = (self.acc[i] + v) & M64
            self.cnt[i] = (self.cnt[i] + 1) & M64
            self.gops = (self.gops + 1) & M64
        elif 0x18 <= addr <= 0x1F:
            i = addr - 0x18
            p = s32(v >> 32) * s32(v)
            self.acc[i] = (self.acc[i] + p) & M64
            self.cnt[i] = (self.cnt[i] + 1) & M64
            self.gops = (self.gops + 1) & M64
        elif addr == 0x02:
            for i in range(8):
                if (v >> i) & 1:
                    self.acc[i] = 0
                    self.cnt[i] = 0

    def read(self, addr):
        if addr == 0:
            return ID_VALUE
        if addr == 1:
            return self.gops
        if 0x20 <= addr <= 0x27:
            return self.acc[addr - 0x20]
        if 0x28 <= addr <= 0x2F:
            return self.cnt[addr - 0x28]
        return 0


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.model = Model()
        self.expect = []      # (issue_cycle, addr, value)
        self.cycle = 0
        self.errors = 0
        self.reads_checked = 0
        self.latencies = set()

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        cocotb.start_soon(self.monitor())
        for _ in range(12):
            await RisingEdge(d.clk)
        d.rst_n.value = 1

    async def monitor(self):
        d = self.dut
        while True:
            await RisingEdge(d.clk)
            await ReadOnly()
            self.cycle += 1
            if int(d.reg_rvalid.value):
                got = int(d.reg_rdata.value)
                if not self.expect:
                    self.errors += 1
                    d._log.error("stray rvalid at cycle %d", self.cycle)
                    continue
                ic, addr, want = self.expect.pop(0)
                self.latencies.add(self.cycle - ic)
                self.reads_checked += 1
                if got != want:
                    self.errors += 1
                    if self.errors < 20:
                        d._log.error("read 0x%05x issued cyc %d: got 0x%016x want 0x%016x",
                                     addr, ic, got, want)

    async def step(self, wr=False, rd=False, addr=0, wdata=0):
        """Drive one cycle: inputs are sampled at the next rising edge."""
        d = self.dut
        d.reg_write.value = int(wr)
        d.reg_read.value = int(rd)
        d.reg_addr.value = addr
        d.reg_wdata.value = wdata & M64
        await RisingEdge(d.clk)
        # accepted at this edge: model write first, then the read's snapshot
        if wr:
            self.model.write(addr, wdata & M64)
        if rd:
            self.expect.append((self.cycle + 1, addr, self.model.read(addr)))
        d.reg_write.value = 0
        d.reg_read.value = 0

    async def drain(self, n=40):
        for _ in range(n):
            await self.step()
        assert not self.expect, f"{len(self.expect)} reads never answered"


def mac_word(a, b):
    return ((a & 0xFFFFFFFF) << 32) | (b & 0xFFFFFFFF)


BOUND = [INT32_MIN, INT32_MAX, -1, 0, 1, INT32_MIN + 1, 0x7FFF, -0x8000]


def rand_addr(rng):
    r = rng.random()
    if r < 0.85:
        return rng.choice([0, 1, 2] + list(range(0x10, 0x30)))
    if r < 0.92:
        return rng.choice([0x03, 0x0F, 0x30, 0x3F, 0x40, 0x3FFFF])
    # high-bit aliases of defined registers
    return (rng.randrange(1, 1 << 12) << 6) | rng.randrange(0, 0x30)


def rand_wdata(rng, addr):
    a = addr & 0x3F if addr < 0x40 else addr
    if 0x18 <= a <= 0x1F and rng.random() < 0.4:
        return mac_word(rng.choice(BOUND), rng.choice(BOUND))
    if addr == 2:
        return (rng.getrandbits(56) << 8) | rng.choice([0xFF, 0x00, rng.getrandbits(8)]) if rng.random() < 0.2 else rng.getrandbits(64)
    return rng.choice([rng.getrandbits(64), M64, 1 << 63, (1 << 63) - 1, rng.getrandbits(8)])


@cocotb.test()
async def test_zero_gap(dut):
    b = Bench(dut)
    await b.start()
    # MAC INT32_MIN*INT32_MIN on ch3, read ACC3/CNT3/GOPS back to back right after
    await b.step(wr=True, addr=0x1B, wdata=mac_word(INT32_MIN, INT32_MIN))
    await b.step(rd=True, addr=0x23)
    await b.step(rd=True, addr=0x2B)
    await b.step(rd=True, addr=0x01)
    # read then write next cycle: old value
    await b.step(rd=True, addr=0x23)
    await b.step(wr=True, addr=0x13, wdata=5)
    await b.step(rd=True, addr=0x23)
    # same-cycle read+write
    await b.step(wr=True, rd=True, addr=0x1B, wdata=mac_word(-1, -1))   # write-only: reads 0
    await b.step(wr=True, rd=True, addr=0x23, wdata=123)                # read-only: no effect
    await b.step(wr=True, rd=True, addr=0x2B, wdata=123)
    # back-to-back writes to the same channel followed by reads
    for k in range(10):
        await b.step(wr=True, addr=0x1B, wdata=mac_word(INT32_MIN + k, INT32_MAX - k))
    await b.step(rd=True, addr=0x23)
    await b.step(wr=True, addr=0x02, wdata=0xFFFFFFFFFFFFFF08)   # clear ch3 only
    await b.step(rd=True, addr=0x23)
    await b.step(rd=True, addr=0x2B)
    await b.step(rd=True, addr=0x01)
    await b.step(rd=True, addr=0x00)
    await b.drain()
    dut._log.info("reads %d, latencies %s", b.reads_checked, sorted(b.latencies))
    assert b.errors == 0


@cocotb.test()
async def test_random_mixed(dut):
    b = Bench(dut)
    await b.start()
    rng = random.Random(12345)
    for _ in range(20000):
        r = rng.random()
        addr = rand_addr(rng)
        if r < 0.10:
            await b.step()
        elif r < 0.55:
            await b.step(wr=True, addr=addr, wdata=rand_wdata(rng, addr))
        elif r < 0.95:
            await b.step(rd=True, addr=addr)
        else:
            await b.step(wr=True, rd=True, addr=addr, wdata=rand_wdata(rng, addr))
    # final readout of everything
    for a in [0, 1] + list(range(0x20, 0x30)):
        await b.step(rd=True, addr=a)
    await b.drain()
    dut._log.info("reads %d, latencies %s, gops %d", b.reads_checked, sorted(b.latencies), b.model.gops)
    assert b.errors == 0
    assert b.latencies and len(b.latencies) == 1


@cocotb.test()
async def test_wrap_and_reset(dut):
    b = Bench(dut)
    await b.start()
    # ACC wrap
    await b.step(wr=True, addr=0x10, wdata=M64)
    await b.step(wr=True, addr=0x10, wdata=2)
    await b.step(rd=True, addr=0x20)
    await b.step(wr=True, addr=0x17, wdata=1 << 63)
    await b.step(wr=True, addr=0x17, wdata=1 << 63)
    await b.step(rd=True, addr=0x27)
    await b.step(rd=True, addr=0x2F)
    await b.drain()
    # traffic in flight, then reset: in-flight reads are dropped, state zero
    for k in range(5):
        await b.step(wr=True, addr=0x11, wdata=7)
        await b.step(rd=True, addr=0x21)
    dut.rst_n.value = 0
    b.expect.clear()
    b.model.reset()
    for _ in range(12):
        await b.step(wr=True, rd=True, addr=0x11, wdata=9)  # ignored during reset
        b.expect.clear()
        b.model.reset()
    dut.rst_n.value = 1
    for a in [0, 1] + list(range(0x20, 0x30)):
        await b.step(rd=True, addr=a)
    await b.step(wr=True, addr=0x12, wdata=3)   # first cycle after release accepted
    await b.step(rd=True, addr=0x22)
    await b.drain()
    assert b.errors == 0
