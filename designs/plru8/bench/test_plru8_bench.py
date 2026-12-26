# Builder 自己的 bench：按 spec 第 3 节写的小模型核对 RTL（不证明任何要求）。
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly

TOP = "plru8"


def victim(s):
    w2 = s & 1
    w1 = (s >> 2) & 1 if w2 else (s >> 1) & 1
    n = 4 + 2 * w2 + w1
    w0 = (s >> (n - 1)) & 1
    return (w2 << 2) | (w1 << 1) | w0


def touch(s, w):
    w2, w1, w0 = (w >> 2) & 1, (w >> 1) & 1, w & 1
    def setb(x, b, v):
        return (x & ~(1 << b)) | (v << b)
    s = setb(s, 0, 1 - w2)
    s = setb(s, 1 + w2, 1 - w1)
    s = setb(s, 3 + 2 * w2 + w1, 1 - w0)
    return s


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.rvalids = 0

    async def idle(self):
        self.dut.reg_read.value = 0
        self.dut.reg_write.value = 0

    async def write(self, addr, data):
        d = self.dut
        d.reg_write.value = 1
        d.reg_read.value = 0
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        await RisingEdge(d.clk)
        d.reg_write.value = 0


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)
    return Bus(dut)


async def rd(bus, addr):
    # read() 结束在 ReadOnly 段；回到可写段再继续
    d = bus.dut
    d.reg_read.value = 1
    d.reg_write.value = 0
    d.reg_addr.value = addr
    await RisingEdge(d.clk)
    d.reg_read.value = 0
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 1
    v = int(d.reg_rdata.value)
    await RisingEdge(d.clk)
    return v


@cocotb.test()
async def bench_seq8(dut):
    bus = await setup(dut)
    assert await rd(bus, 0x0) == 0x504C5238
    for s in range(64):
        got = []
        for _ in range(9):
            v = await rd(bus, 0x40 + s)
            got.append(v)
            await bus.write(0x1, (v << 8) | s)
        assert got == [0, 4, 2, 6, 1, 5, 3, 7, 0], (s, got)
    await bus.write(0x5, 0)
    for s in range(64):
        assert await rd(bus, 0x80 + s) == 0


@cocotb.test()
async def bench_random(dut):
    bus = await setup(dut)
    rnd = random.Random(1)
    st = [0] * 64
    sel = 0
    acnt = ccnt = 0
    last = 0
    for _ in range(4000):
        op = rnd.randrange(8)
        if op <= 2:
            s, w = rnd.randrange(64), rnd.randrange(8)
            await bus.write(0x1, (rnd.getrandbits(64) & ~0x73F) | (w << 8) | s)
            st[s] = touch(st[s], w)
            acnt += 1
            last = (w << 8) | s
            # 写后下一拍读
            assert await rd(bus, 0x80 + s) == st[s]
        elif op == 3:
            sel = rnd.randrange(64)
            await bus.write(0x2, rnd.getrandbits(58) << 6 | sel)
        elif op == 4:
            assert await rd(bus, 0x3) == victim(st[sel])
            assert await rd(bus, 0x4) == st[sel]
            assert await rd(bus, 0x2) == sel
        elif op == 5:
            s = rnd.randrange(64)
            assert await rd(bus, 0x40 + s) == victim(st[s])
        elif op == 6 and rnd.randrange(20) == 0:
            await bus.write(0x5, rnd.getrandbits(64))
            st = [0] * 64
            ccnt += 1
        else:
            a = rnd.choice([0x8, 0x3F, 0xC0, 0x10040, 0x3FFFF, 0x5])
            assert await rd(bus, a) == 0, hex(a)
            if a != 0x5:
                await bus.write(a, rnd.getrandbits(64))
        if rnd.randrange(50) == 0:
            assert await rd(bus, 0x6) == acnt
            assert await rd(bus, 0x7) == ccnt
            assert await rd(bus, 0x1) == last
    for s in range(64):
        assert await rd(bus, 0x80 + s) == st[s]
        assert await rd(bus, 0x40 + s) == victim(st[s])

    # 同拍读写：读返回写之前的值
    s = 7
    dut.reg_read.value = 1
    dut.reg_write.value = 1
    dut.reg_addr.value = 0x1
    dut.reg_wdata.value = (3 << 8) | s
    await RisingEdge(dut.clk)
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    await ReadOnly()
    assert int(dut.reg_rvalid.value) == 1
    assert int(dut.reg_rdata.value) == last
    await RisingEdge(dut.clk)
    st[s] = touch(st[s], 3)
    assert await rd(bus, 0x80 + s) == st[s]
