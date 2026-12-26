# Builder 自己的 bench：粗测 gray_conv（不证明任何要求）。
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, FallingEdge

TOP = "gray_conv"
M64 = (1 << 64) - 1
M32 = (1 << 32) - 1


def gray(b):
    return b ^ (b >> 1)


def binv(g):
    b = 0
    while g:
        b ^= g
        g >>= 1
    return b


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)


async def wr(dut, a, d):
    # 在下降沿驱动，下一个上升沿采样
    dut.reg_write.value = 1
    dut.reg_read.value = 0
    dut.reg_addr.value = a
    dut.reg_wdata.value = d & M64
    await FallingEdge(dut.clk)
    dut.reg_write.value = 0


async def rd(dut, a):
    dut.reg_read.value = 1
    dut.reg_write.value = 0
    dut.reg_addr.value = a
    await RisingEdge(dut.clk)        # 沿 t 采样读
    await FallingEdge(dut.clk)
    dut.reg_read.value = 0
    await ReadOnly()
    assert int(dut.reg_rvalid.value) == 1, "rvalid 应在读后一拍为 1"
    v = int(dut.reg_rdata.value)
    await FallingEdge(dut.clk)
    assert int(dut.reg_rvalid.value) == 0
    assert int(dut.reg_rdata.value) == 0
    return v


@cocotb.test()
async def bench_basic(dut):
    await setup(dut)
    assert await rd(dut, 0x20) == 0x4752415943_4E5631
    for a in (0x30, 0x31, 0x32, 0x33, 0x40, 0x41, 0x42, 0x43, 0x0, 0x21, 0x3FFFF, 0x10030):
        assert await rd(dut, a) == 0, hex(a)
    rng = random.Random(1)
    vals = [0, M64, *[1 << i for i in range(64)], *[rng.getrandbits(64) for _ in range(300)]]
    for v in vals:
        await wr(dut, 0x30, v)
        assert await rd(dut, 0x31) == gray(v)
        await wr(dut, 0x32, v)
        assert await rd(dut, 0x33) == binv(v)
        assert await rd(dut, 0x30) == v
    # 别名：0x10030 写无效
    await wr(dut, 0x10030, 0x1234)
    assert await rd(dut, 0x30) == vals[-1]
    # 只读写无效
    await wr(dut, 0x31, 0x55)
    await wr(dut, 0x20, 0x55)
    assert await rd(dut, 0x30) == vals[-1]
    assert await rd(dut, 0x20) == 0x47524159434E5631


@cocotb.test()
async def bench_cnt(dut):
    await setup(dut)
    await wr(dut, 0x42, 5 | (0xDEAD << 32))
    assert await rd(dut, 0x40) == 5
    await wr(dut, 0x41, M64)
    assert await rd(dut, 0x40) == 0
    b = 0
    prev = 0
    for _ in range(100):
        await wr(dut, 0x43, 0)
        b = (b + 1) & M32
        g = await rd(dut, 0x40)
        assert g == gray(b)
        assert bin(g ^ prev).count("1") == 1
        prev = g
    await wr(dut, 0x42, gray(M32 - 20))
    b = M32 - 20
    prev = gray(b)
    for _ in range(50):
        await wr(dut, 0x43, 123)
        b = (b + 1) & M32
        g = await rd(dut, 0x40)
        assert g == gray(b), (hex(g), hex(gray(b)))
        assert bin(g ^ prev).count("1") == 1
        prev = g


@cocotb.test()
async def bench_b2b_and_reset(dut):
    await setup(dut)
    # 写后 0 拍读：沿 t 写，沿 t+1 读
    dut.reg_write.value = 1
    dut.reg_addr.value = 0x32
    dut.reg_wdata.value = M64
    await FallingEdge(dut.clk)
    dut.reg_write.value = 0
    dut.reg_read.value = 1
    dut.reg_addr.value = 0x33
    await FallingEdge(dut.clk)
    dut.reg_addr.value = 0x40   # 背靠背第二个读
    await ReadOnly()
    assert int(dut.reg_rvalid.value) == 1
    assert int(dut.reg_rdata.value) == 0xAAAAAAAAAAAAAAAA
    await FallingEdge(dut.clk)
    dut.reg_read.value = 0
    await ReadOnly()
    assert int(dut.reg_rvalid.value) == 1
    assert int(dut.reg_rdata.value) == 0
    await FallingEdge(dut.clk)
    # 写 STEP 下一拍读 CNT_VALUE
    dut.reg_write.value = 1
    dut.reg_addr.value = 0x43
    await FallingEdge(dut.clk)
    dut.reg_write.value = 0
    dut.reg_read.value = 1
    dut.reg_addr.value = 0x40
    await FallingEdge(dut.clk)
    dut.reg_read.value = 0
    await ReadOnly()
    assert int(dut.reg_rvalid.value) == 1 and int(dut.reg_rdata.value) == 1
    await FallingEdge(dut.clk)
    # 复位门控：发读，然后立即拉低 rst_n
    dut.reg_read.value = 1
    dut.reg_addr.value = 0x32
    await FallingEdge(dut.clk)
    dut.reg_read.value = 0
    dut.rst_n.value = 0
    await ReadOnly()
    assert int(dut.reg_rvalid.value) == 0 and int(dut.reg_rdata.value) == 0
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)
    assert await rd(dut, 0x32) == 0
    assert await rd(dut, 0x40) == 0
    assert await rd(dut, 0x33) == 0
