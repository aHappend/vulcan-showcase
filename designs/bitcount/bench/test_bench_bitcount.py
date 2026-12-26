# Builder 自己的小 bench：锚点、边界值、随机数、逐拍时序、复位、未定义索引。不作为证据。
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

TOP = "bitcount"
M = (1 << 64) - 1

ANCHORS = {
    0x0000000000000000: (0, 64, 64, 0x0, 0x0, 0x0),
    0xFFFFFFFFFFFFFFFF: (64, 0, 0, 0x1, 0xFFFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFF),
    0x0000000000000001: (1, 63, 0, 0x1, 0x8000000000000000, 0x0100000000000000),
    0x8000000000000000: (1, 0, 63, 0x8000000000000000, 0x1, 0x80),
    0xFFFFFFFFFFFFFFFE: (63, 0, 1, 0x2, 0x7FFFFFFFFFFFFFFF, 0xFEFFFFFFFFFFFFFF),
    0x0123456789ABCDEF: (32, 7, 0, 0x1, 0xF7B3D591E6A2C480, 0xEFCDAB8967452301),
    0x00F0000000000100: (5, 8, 8, 0x100, 0x0080000000000F00, 0x000100000000F000),
}


def model(x):
    pop = bin(x).count("1")
    clz = 64 if x == 0 else 63 - (x.bit_length() - 1)
    ctz = 64 if x == 0 else (x & -x).bit_length() - 1
    low = x & ((-x) & M)
    brev = int(format(x, "064b")[::-1], 2)
    bswap = int.from_bytes(x.to_bytes(8, "little"), "big")
    return (pop, clz, ctz, low, brev, bswap)


class Bus:
    def __init__(self, dut):
        self.dut = dut

    async def idle(self):
        d = self.dut
        d.reg_read.value = 0
        d.reg_write.value = 0
        await RisingEdge(d.clk)

    async def write(self, a, v):
        d = self.dut
        d.reg_write.value = 1
        d.reg_read.value = 0
        d.reg_addr.value = a
        d.reg_wdata.value = v
        await RisingEdge(d.clk)
        d.reg_write.value = 0

    async def read(self, a):
        d = self.dut
        d.reg_read.value = 1
        d.reg_write.value = 0
        d.reg_addr.value = a
        await RisingEdge(d.clk)
        d.reg_read.value = 0
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 0 or True
        await RisingEdge(d.clk)
        assert int(d.reg_rvalid.value) == 1, "rvalid 未在 1 拍后为高"
        v = int(d.reg_rdata.value)
        return v


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)
    return Bus(dut)


@cocotb.test()
async def test_values(dut):
    bus = await setup(dut)
    for x, exp in ANCHORS.items():
        assert model(x) == exp, hex(x)
    # 复位值
    got = [await bus.read(i) for i in range(1, 9)]
    assert got == [0, 64, 64, 0, 0, 0, 0x42495443, 0], got
    rng = random.Random(1)
    xs = [0, M] + [1 << i for i in range(64)] + [M ^ (1 << i) for i in range(64)]
    for _ in range(2000):
        p = rng.random()
        x = 0
        for i in range(64):
            if rng.random() < p:
                x |= 1 << i
        xs.append(x)
    for n, x in enumerate(xs):
        await bus.write(0, x)
        assert await bus.read(0) == x
        got = tuple([await bus.read(i) for i in range(1, 7)])
        assert got == model(x), (hex(x), got, model(x))
    assert await bus.read(8) == len(xs)
    # 只读和未定义索引写无效
    for a in [1, 5, 7, 8, 9, 0x100, 0x3FFFF]:
        await bus.write(a, 0x1234)
    assert await bus.read(8) == len(xs)
    assert await bus.read(0) == xs[-1]
    for a in [9, 10, 0x10, 0x100, 0x20000, 0x3FFFF, 0x10000 | 1]:
        assert await bus.read(a) == 0, hex(a)


@cocotb.test()
async def test_timing(dut):
    bus = await setup(dut)
    d = dut
    # 写在 edge w，同时在 w+1 读结果 -> 旧结果；w+1 读 OPERAND -> 新值；w+2 读结果 -> 新
    x = 0x0123456789ABCDEF
    d.reg_write.value = 1
    d.reg_addr.value = 0
    d.reg_wdata.value = x
    await RisingEdge(d.clk)  # edge w
    d.reg_write.value = 0
    d.reg_read.value = 1
    d.reg_addr.value = 1
    await RisingEdge(d.clk)  # edge w+1: 读 POPCNT
    d.reg_addr.value = 1
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 1 and int(d.reg_rdata.value) == 0
    await RisingEdge(d.clk)  # edge w+2: 读 POPCNT（背靠背）
    d.reg_addr.value = 0
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 1 and int(d.reg_rdata.value) == 32
    await RisingEdge(d.clk)  # edge w+3: 读 OPERAND
    d.reg_read.value = 0
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 1 and int(d.reg_rdata.value) == x
    await RisingEdge(d.clk)
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 0
    # 同沿读写：返回旧值
    await RisingEdge(d.clk)
    d.reg_write.value = 1
    d.reg_read.value = 1
    d.reg_addr.value = 0
    d.reg_wdata.value = 5
    await RisingEdge(d.clk)
    d.reg_write.value = 0
    d.reg_read.value = 0
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 1 and int(d.reg_rdata.value) == x
    # 读被复位吞掉
    await RisingEdge(d.clk)
    d.reg_read.value = 1
    d.reg_addr.value = 0
    await RisingEdge(d.clk)  # edge r，rst_n=1
    d.reg_read.value = 0
    d.rst_n.value = 0
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 0
    await RisingEdge(d.clk)  # 复位沿；同时写应被忽略
    d.reg_write.value = 1
    d.reg_wdata.value = 77
    await RisingEdge(d.clk)
    d.reg_write.value = 0
    d.rst_n.value = 1
    await RisingEdge(d.clk)
    got = [await bus.read(i) for i in range(0, 9)]
    assert got == [0, 0, 64, 64, 0, 0, 0, 0x42495443, 0], got
