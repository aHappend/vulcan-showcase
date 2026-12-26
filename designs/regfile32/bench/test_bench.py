# Builder 的自测 bench（不证明任何需求）：随机读写 + 复位，每拍在下降沿与 Python 模型比较。
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, FallingEdge, Timer

TOP = "regfile32"


class Model:
    def __init__(self):
        self.r = [None] * 32  # 第一次复位前未知
        self.r[0] = 0

    def read(self, ra, we, wa, wd, rst_n):
        if ra == 0:
            return 0
        if we and rst_n and wa != 0 and wa == ra:
            return wd
        return self.r[ra]

    def clock(self, we, wa, wd, rst_n):
        if not rst_n:
            for i in range(1, 32):
                self.r[i] = 0
        elif we and wa != 0:
            self.r[wa] = wd


def addr(rng):
    x = rng.random()
    if x < 0.1:
        return 0
    if x < 0.3:
        return rng.randint(1, 3)
    return rng.randint(0, 31)


async def drive_and_check(dut, m, we, wa, wd, ra1, ra2, rst_n, cyc):
    dut.we.value = we
    dut.waddr.value = wa
    dut.wdata.value = wd
    dut.raddr1.value = ra1
    dut.raddr2.value = ra2
    dut.rst_n.value = rst_n
    await FallingEdge(dut.clk)
    e1 = m.read(ra1, we, wa, wd, rst_n)
    e2 = m.read(ra2, we, wa, wd, rst_n)
    g1 = int(dut.rdata1.value)
    g2 = int(dut.rdata2.value)
    if e1 is not None:
        assert g1 == e1, f"cyc {cyc}: rdata1 {g1:#x} != {e1:#x} (ra1={ra1} we={we} wa={wa} wd={wd:#x} rst_n={rst_n})"
    if e2 is not None:
        assert g2 == e2, f"cyc {cyc}: rdata2 {g2:#x} != {e2:#x} (ra2={ra2} we={we} wa={wa} wd={wd:#x} rst_n={rst_n})"
    await RisingEdge(dut.clk)
    m.clock(we, wa, wd, rst_n)


@cocotb.test()
async def bench_random(dut):
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    rng = random.Random(1234)
    m = Model()
    await RisingEdge(dut.clk)
    await Timer(1, "ns")
    await drive_and_check(dut, m, 0, 0, 0, 0, 0, 0, -1)
    nz = 0
    for cyc in range(20000):
        await Timer(1, "ns")
        rst_n = 0 if rng.random() < 0.005 else 1
        we = 1 if rng.random() < 0.6 else 0
        wa = addr(rng)
        wd = rng.getrandbits(32)
        ra1 = wa if rng.random() < 0.2 else addr(rng)
        ra2 = wa if rng.random() < 0.2 else addr(rng)
        await drive_and_check(dut, m, we, wa, wd, ra1, ra2, rst_n, cyc)
        if int(dut.rdata1.value) != 0:
            nz += 1
    assert nz > 1000


@cocotb.test()
async def bench_edges(dut):
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    m = Model()
    await RisingEdge(dut.clk)
    await Timer(1, "ns")
    await drive_and_check(dut, m, 1, 5, 0x1234, 5, 5, 0, -1)  # 复位沿上的写被忽略
    cyc = 0
    # 写满 x1..x31，每拍读刚写（上一拍）与本拍写的
    for i in range(1, 32):
        await Timer(1, "ns")
        await drive_and_check(dut, m, 1, i, 0xA5000000 | i, i, max(i - 1, 0), 1, cyc)
        cyc += 1
    # 写 x0 同拍读 x0
    await Timer(1, "ns")
    await drive_and_check(dut, m, 1, 0, 0xFFFFFFFF, 0, 0, 1, cyc)
    # rst_n=0 同址不旁路
    await Timer(1, "ns")
    await drive_and_check(dut, m, 1, 7, 0xDEADBEEF, 7, 7, 0, cyc)
    for i in range(1, 32):
        await Timer(1, "ns")
        await drive_and_check(dut, m, 0, 0, 0, i, 32 - i, 1, cyc)
        assert m.r[i] == 0
