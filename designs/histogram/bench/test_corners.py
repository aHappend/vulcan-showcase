# Builder's bench (proves nothing): corners of R-6, R-7, R-10 and the register map.
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, Timer

TOP = "histogram"
LAT = 24
SAMPLE, CLEAR, TOTAL, MAXB, SW, SC, SL = 1, 2, 3, 4, 5, 6, 7


class Bus:
    """Inputs are driven just after a rising edge, so they are sampled at the next one.
    self.edge counts rising edges; an access set up after edge e is sampled at edge e+1."""

    def __init__(self, dut):
        self.dut = dut
        self.edge = 0
        self.rv = []          # edges at which reg_rvalid was sampled 1, with data

    async def tick(self):
        await RisingEdge(self.dut.clk)
        self.edge += 1
        if int(self.dut.reg_rvalid.value):
            self.rv.append((self.edge, int(self.dut.reg_rdata.value)))
        await Timer(1, "ns")

    def idle(self):
        d = self.dut
        d.reg_read.value = 0
        d.reg_write.value = 0

    async def write(self, a, v):
        d = self.dut
        d.reg_write.value = 1
        d.reg_read.value = 0
        d.reg_addr.value = a
        d.reg_wdata.value = v
        await self.tick()          # sampled at this edge
        self.idle()
        return self.edge

    async def read_start(self, a):
        d = self.dut
        d.reg_read.value = 1
        d.reg_write.value = 0
        d.reg_addr.value = a
        await self.tick()
        self.idle()
        return self.edge

    async def wait_edges(self, n):
        for _ in range(n):
            await self.tick()

    async def read(self, a):
        k = await self.read_start(a)
        n0 = len(self.rv)
        await self.wait_edges(LAT)
        got = [x for x in self.rv[n0:]]
        assert got and got[0][0] == k + LAT and len(got) == 1, f"read {a:#x} at {k}: rvalid {got}"
        return got[0][1]


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    b = Bus(dut)
    dut.rst_n.value = 0
    b.idle()
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    await b.wait_edges(3)
    dut.rst_n.value = 1
    return b


@cocotb.test()
async def test_corners(dut):
    b = await setup(dut)
    cw = int(dut.COUNT_W.value) if hasattr(dut, "COUNT_W") else 32
    idv = await b.read(0)
    assert idv >> 16 == 0x4849_5354_0001, hex(idv)
    cw = idv & 0xFFFF

    # write at the first edge after release is counted
    dut.rst_n.value = 0
    await b.tick()
    dut.rst_n.value = 1
    await b.write(SAMPLE, 0x0101010101010101)
    assert await b.read(TOTAL) == 8
    assert await b.read(0x101) == 8

    # R-7: read at k, then a write exactly at k+24 counted but not seen by read k,
    # and a read exactly at k+24 answered at k+48
    k = await b.read_start(TOTAL)
    await b.wait_edges(LAT - 1)
    dut.reg_write.value = 1; dut.reg_addr.value = SAMPLE; dut.reg_wdata.value = 0x0202020202020202
    await b.tick()                     # edge k+24: rvalid sampled, write sampled
    b.idle()
    assert b.rv[-1] == (k + LAT, 8), b.rv[-3:]
    dut.reg_read.value = 1; dut.reg_addr.value = 0x102
    await b.tick()                     # edge k+25: read of bin 2
    b.idle()
    k2 = b.edge
    await b.wait_edges(LAT)
    assert b.rv[-1] == (k2 + LAT, 8), b.rv[-3:]
    # read exactly at k+24 after a read at k
    k = await b.read_start(TOTAL)
    await b.wait_edges(LAT - 1)
    dut.reg_read.value = 1; dut.reg_addr.value = 0x101
    await b.tick()
    b.idle()
    k2 = b.edge
    await b.wait_edges(LAT)
    assert [x for x in b.rv if x[0] >= k] == [(k + LAT, 16), (k2 + LAT, 8)], b.rv[-3:]

    # aliases and read-only writes
    await b.write(TOTAL, 0x1234)
    await b.write(0x10101, 0x0303030303030303)
    await b.write(0x00008, 0)
    for a in (0x10100, 0x00200, 0x00008, SAMPLE, CLEAR, 0x3FFFF):
        assert await b.read(a) == 0, hex(a)
    assert await b.read(TOTAL) == 16
    assert await b.read(0x103) == 0
    assert await b.read(SW) == 2 and await b.read(SL) == 0x0202020202020202

    # R-10: reset during a read drops it
    for at in (1, 10, 23):
        k = await b.read_start(0)
        await b.wait_edges(at - 1)
        dut.rst_n.value = 0
        await b.tick()                  # edge k+at sampled 0
        dut.rst_n.value = 1
        n0 = len(b.rv)
        await b.wait_edges(LAT + 4)
        assert len(b.rv) == n0, f"reset at k+{at}: {b.rv[n0:]}"
    # reset sampled at k+24: rvalid masked in that cycle
    k = await b.read_start(0)
    await b.wait_edges(LAT - 1)        # after edge k+23
    dut.rst_n.value = 0
    await ReadOnly()
    assert int(dut.reg_rvalid.value) == 0
    await b.tick()
    dut.rst_n.value = 1
    assert not [x for x in b.rv if x[0] > k], b.rv[-2:]
    # everything cleared by the resets
    assert await b.read(TOTAL) == 0 and await b.read(SW) == 0 and await b.read(SL) == 0

    # accesses held on the port during reset are not taken after release
    dut.rst_n.value = 0
    dut.reg_write.value = 1; dut.reg_addr.value = SAMPLE; dut.reg_wdata.value = 0x0404040404040404
    await b.wait_edges(3)
    dut.rst_n.value = 1
    b.idle()
    n0 = len(b.rv)
    assert await b.read(TOTAL) == 0
    dut.rst_n.value = 0
    dut.reg_read.value = 1; dut.reg_addr.value = 0
    await b.wait_edges(2)
    dut.rst_n.value = 1
    b.idle()
    await b.wait_edges(LAT + 4)
    assert len(b.rv) == n0 + 1

    # clear after back-to-back writes, write right after
    for i in range(300):
        dut.reg_write.value = 1; dut.reg_addr.value = SAMPLE; dut.reg_wdata.value = 0xFFFFFFFFFFFFFFFF
        await b.tick()
    dut.reg_addr.value = CLEAR
    await b.tick()
    dut.reg_addr.value = SAMPLE; dut.reg_wdata.value = 0x0706050403020100
    await b.tick()
    b.idle()
    assert await b.read(TOTAL) == 8
    assert await b.read(0x1FF) == 0
    assert await b.read(MAXB) == 0
    assert await b.read(SC) == 1

    # saturation and max ties
    await b.write(CLEAR, 0)
    full = (1 << cw) - 1
    n = (full // 8) + 2 if cw <= 12 else 40
    for i in range(n):
        dut.reg_write.value = 1; dut.reg_addr.value = SAMPLE; dut.reg_wdata.value = 0x0909090909090909
        await b.tick()
        dut.reg_wdata.value = 0x0505050505050505
        await b.tick()
    b.idle()
    exp = min(8 * n, full)
    assert await b.read(0x109) == exp
    assert await b.read(0x105) == exp
    assert await b.read(MAXB) == 5
    assert await b.read(TOTAL) == 16 * n
    await b.write(SAMPLE, 0x0909090909090909)
    want = 9 if cw > 12 else 5
    assert await b.read(MAXB) == want
