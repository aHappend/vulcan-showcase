# Builder's bench for cam16 (proves nothing; the Verifier's tests do).
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

TOP = "cam16"

ID, KM, VAL, CMD, LK, RES, VLD, SEL, EKM, EV, WRC, INVC, LKC = range(13)
M32 = 0xFFFFFFFF
M64 = (1 << 64) - 1


class Model:
    def __init__(self):
        self.reset()

    def reset(self):
        self.km = 0
        self.val = 0
        self.lk = 0
        self.res = 0
        self.sel = 0
        self.wr = 0
        self.inv = 0
        self.lkc = 0
        self.key = [0] * 16
        self.mask = [0] * 16
        self.v = [0] * 16
        self.vld = [0] * 16

    def lookup_result(self, k):
        hits = [i for i in range(16)
                if self.vld[i] and ((k ^ self.key[i]) & self.mask[i]) == 0]
        if not hits:
            return 0, 0
        i = hits[0]
        return (self.v[i] | (i << 32) | (1 << 40) | (len(hits) << 48)), len(hits)

    def read(self, a):
        s = self.sel
        return {
            ID: 0x0000_0043_414D_3136, KM: self.km, VAL: self.val, LK: self.lk,
            RES: self.res, VLD: sum(b << i for i, b in enumerate(self.vld)),
            SEL: self.sel, EKM: (self.mask[s] << 32) | self.key[s],
            EV: self.v[s] | (self.vld[s] << 32),
            WRC: self.wr, INVC: self.inv, LKC: self.lkc,
        }.get(a, 0)

    def write(self, a, d):
        if a == KM:
            self.km = d & M64
        elif a == VAL:
            self.val = d & M32
        elif a == SEL:
            self.sel = d & 0xF
        elif a == CMD:
            i, op = d & 0xF, (d >> 8) & 3
            if op == 1:
                self.key[i], self.mask[i] = self.km & M32, self.km >> 32
                self.v[i], self.vld[i] = self.val, 1
                self.wr = (self.wr + 1) & M32
            elif op == 2:
                self.vld[i] = 0
                self.inv = (self.inv + 1) & M32
        elif a == LK:
            self.lk = d & M32
            self.res, _ = self.lookup_result(self.lk)
            self.lkc = (self.lkc + 1) & M32


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.m = Model()
        self.pending = []   # expected data of reads issued last cycle
        self.errors = 0

    async def step(self, read=0, write=0, addr=0, wdata=0, rst_n=1):
        d = self.dut
        await FallingEdge(d.clk)
        d.rst_n.value = rst_n
        d.reg_read.value = read
        d.reg_write.value = write
        d.reg_addr.value = addr
        d.reg_wdata.value = wdata
        exp = None
        if rst_n:
            if read:
                exp = self.m.read(addr)   # state before this edge
            if write:
                self.m.write(addr, wdata)
        else:
            self.m.reset()
        await RisingEdge(d.clk)
        await ReadOnly()
        rv = int(d.reg_rvalid.value)
        rd = int(d.reg_rdata.value)
        if exp is not None:
            assert rv == 1, f"no rvalid for read of {addr}"
            assert rd == exp, f"read {addr}: got {rd:#x} want {exp:#x}"
        else:
            assert rv == 0, f"stray rvalid (rst_n={rst_n})"
        return rd

    async def rd(self, a):
        return await self.step(read=1, addr=a)

    async def wr(self, a, d):
        await self.step(write=1, addr=a, wdata=d)


async def start(dut):
    Clock(dut.clk, 10, unit="ns").start()
    b = Bench(dut)
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(3):
        await b.step(rst_n=0)
    return b


@cocotb.test()
async def test_reset_and_bus(dut):
    b = await start(dut)
    # reset values, all registers incl. some undefined
    for a in list(range(13)) + [13, 100, 0x3FFFF, 0x20001]:
        await b.rd(a)
    # back-to-back reads
    for a in [0, 1, 2, 5, 6, 7, 8, 9, 10, 11, 12] * 3:
        await b.rd(a)
    # write then read next cycle
    await b.wr(KM, 0xFFFF0000_12340000)
    await b.rd(KM)
    await b.wr(VAL, 0xDEADBEEF_CAFEF00D)
    await b.rd(VAL)
    await b.wr(CMD, 0xFFFF_FFFF_FFFF_F1F3)  # op 01, idx 3, junk bits
    await b.wr(LK, 0x1234ABCD)
    await b.rd(RES)
    await b.rd(LK)
    # read and write in the same cycle: read sees old state
    await b.step(read=1, write=1, addr=SEL, wdata=3)
    await b.rd(EKM)
    await b.step(read=1, write=1, addr=LK, wdata=0x99999999)
    await b.rd(RES)
    await b.step(read=1, write=1, addr=CMD, wdata=0x203)
    await b.rd(VLD)
    # null opcodes, writes to read-only and undefined regs
    for a in [ID, RES, VLD, EKM, EV, WRC, INVC, LKC, 13, 0x20003, 0x3FFFF]:
        await b.wr(a, M64)
    await b.wr(CMD, 0x003)
    await b.wr(CMD, 0x305)
    for a in range(13):
        await b.rd(a)
    # reset edge with a read issued in the cycle before: rvalid gated
    await b.wr(CMD, 0x105)
    d = dut
    await FallingEdge(d.clk)
    d.reg_read.value = 1
    d.reg_write.value = 0
    d.reg_addr.value = ID
    await RisingEdge(d.clk)       # read sampled; rvalid_q goes 1
    await FallingEdge(d.clk)
    d.reg_read.value = 1          # read in reset: must not answer
    d.rst_n.value = 0
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 0, "rvalid not gated by rst_n"
    await RisingEdge(d.clk)
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 0, "rvalid on reset edge"
    await FallingEdge(d.clk)
    d.reg_read.value = 0
    d.rst_n.value = 1
    b.m.reset()
    await RisingEdge(d.clk)
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 0, "late rvalid after reset"
    for a in range(13):
        await b.rd(a)


@cocotb.test()
async def test_random(dut):
    b = await start(dut)
    rng = random.Random(1)
    multi = miss = 0
    for n in range(6000):
        r = rng.random()
        if r < 0.3:
            i = rng.randrange(16)
            kind = rng.random()
            if kind < 0.03:
                mask = 0
            elif kind < 0.4:
                mask = M32
            else:
                mask = rng.getrandbits(32) & rng.getrandbits(32) & 0x0000FFFF
            key = rng.getrandbits(32) & 0x000000FF if rng.random() < 0.7 else rng.getrandbits(32)
            await b.wr(KM, (mask << 32) | key)
            await b.wr(VAL, rng.getrandbits(64))
            await b.wr(SEL, i)
            await b.wr(CMD, (1 << 8) | i)
            await b.rd(EKM)
            await b.rd(EV)
            await b.rd(VLD)
        elif r < 0.45:
            i = rng.randrange(16)
            await b.wr(SEL, i)
            await b.wr(CMD, (2 << 8) | i)
            await b.rd(EV)
            await b.rd(VLD)
        else:
            k = rng.getrandbits(32) & (0xFF if rng.random() < 0.6 else M32)
            _, cnt = b.m.lookup_result(k)
            multi += cnt >= 2
            miss += cnt == 0
            await b.wr(LK, k)
            await b.rd(RES)
            await b.rd(LK)
        if n % 50 == 0:
            for a in (WRC, INVC, LKC):
                await b.rd(a)
    dut._log.info(f"multi={multi} miss={miss}")
    assert multi > 100 and miss > 100
