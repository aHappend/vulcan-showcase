# Builder's bench for prbs_gen (proves nothing; tries the RTL against spec/architecture.md)
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, Timer

TOP = "prbs_gen"
POLY = {0: (7, 6, 0), 1: (15, 14, 1), 2: (23, 18, 1), 3: (31, 28, 1)}
ANCHOR = {0: 0x70be57344f143040, 1: 0xf0ffebffcfffbfff, 2: 0xf83fc00fff83ffff, 3: 0xc0ffffff8fffffff}


def gen_word(p, st):
    n, m, inv = POLY[p]
    x = [(st >> k) & 1 for k in range(n)]
    for j in range(64):
        x.append(x[j + n - m] ^ x[j])
    w = sum(b << j for j, b in enumerate(x[n:]))
    nst = sum(b << k for k, b in enumerate(x[64:]))
    return w ^ ((1 << 64) - 1 if inv else 0), nst


class Bus:
    def __init__(self, dut):
        self.dut = dut

    async def write(self, a, v):
        d = self.dut
        d.reg_write.value = 1
        d.reg_addr.value = a
        d.reg_wdata.value = v
        await RisingEdge(d.clk)
        d.reg_write.value = 0

    async def read(self, a):
        d = self.dut
        d.reg_read.value = 1
        d.reg_addr.value = a
        await RisingEdge(d.clk)
        d.reg_read.value = 0
        await RisingEdge(d.clk)
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 0
        await RisingEdge(d.clk)
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 1
        v = int(d.reg_rdata.value)
        await RisingEdge(d.clk)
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
    await Timer(1, "ns")
    assert int(dut.reg_rvalid.value) == 0
    await RisingEdge(dut.clk)
    return Bus(dut)


async def walk(bus, n):
    await bus.write(4, n)
    for _ in range(n + 40):
        if (await bus.read(6)) & 3 == 2:
            return
    assert False, "walk did not finish"


@cocotb.test()
async def test_reset_and_anchors(dut):
    bus = await setup(dut)
    assert await bus.read(0) == 0x5052425300000002
    assert await bus.read(2) == 0x7FFFFFFF
    assert await bus.read(3) == 0x7F
    assert await bus.read(6) == 0
    assert await bus.read(0x10200) == 0
    for p in range(4):
        await bus.write(1, p)
        await walk(bus, 3)
        assert await bus.read(0x200) == ANCHOR[p], hex(await bus.read(0x200))
        st = (1 << POLY[p][0]) - 1
        for i in range(3):
            w, st = gen_word(p, st)
            assert await bus.read(0x200 + i) == w
            assert await bus.read(0x400 + i) == w
        assert await bus.read(3) == st
        assert await bus.read(0xC) == 3
        assert await bus.read(0x203) == 0


@cocotb.test()
async def test_timing(dut):
    """GEN_WORDS exact per cycle, completion edge."""
    bus = await setup(dut)
    d = dut
    n = 20
    d.reg_write.value = 1
    d.reg_addr.value = 4
    d.reg_wdata.value = n
    await RisingEdge(d.clk)  # edge t
    d.reg_write.value = 0
    d.reg_read.value = 1
    d.reg_addr.value = 5
    st = []
    for e in range(n + 10):
        d.reg_addr.value = 5 if e % 2 == 0 else 6
        await RisingEdge(d.clk)  # edge t+1+e samples this read: S(t+1+e)
        await ReadOnly()
        if int(d.reg_rvalid.value):
            st.append(int(d.reg_rdata.value))
        await Timer(1, "ns")
    d.reg_read.value = 0
    assert len(st) == n + 8, len(st)
    # the k-th answer is the read sampled at edge t+1+k
    for k, v in enumerate(st):
        e = 1 + k
        if k % 2 == 0:
            assert v == min(n, e), (k, v)
        else:
            want = 0b001 if e < n + 3 else 0b010
            assert v & 3 == want, (e, v)
    await RisingEdge(d.clk)


@cocotb.test()
async def test_checker(dut):
    bus = await setup(dut)
    rng = random.Random(1)
    for p in range(4):
        n = POLY[p][0]
        seed = rng.randrange(1, 1 << n)
        await bus.write(1, p)
        await bus.write(2, seed)
        await bus.write(9, p)
        await bus.write(7, 0b1010)  # CLR_CNT, INJ_CLEAR
        # injection
        tot = 0
        ks = rng.sample(range(4, 60), 10)
        for e, k in enumerate(ks):
            bits = rng.randint(1, 16)
            mask = 0
            for b in rng.sample(range(64), bits):
                mask |= 1 << b
            tot += bits
            await bus.write(0x100 + e, (1 << 32) | k)
            await bus.write(0x140 + e, mask)
        await walk(bus, 64)
        assert await bus.read(0xA) == tot
        assert await bus.read(0xB) == 62
        assert (await bus.read(6)) & 8
        # other polys: never lock
        for q in range(4):
            if q == p:
                continue
            await bus.write(9, q)
            await walk(bus, 30)
            assert not ((await bus.read(6)) & 8), (p, q)
        # loss: 4 bad words in a row at k=10..13
        await bus.write(9, p)
        await bus.write(7, 0b1010)
        for e in range(4):
            await bus.write(0x100 + e, (1 << 32) | (10 + e))
            await bus.write(0x140 + e, 0x3FFFF)  # 18 bits
        await walk(bus, 13)
        assert (await bus.read(6)) & 8
        await bus.write(7, 0b1011)
        for e in range(4):
            await bus.write(0x100 + e, (1 << 32) | (10 + e))
            await bus.write(0x140 + e, 0x3FFFF)
        await walk(bus, 14)
        assert not ((await bus.read(6)) & 8)
        assert await bus.read(0xA) == 4 * 18
        assert await bus.read(0xB) == 12
        await walk(bus, 2)
        assert (await bus.read(6)) & 8
    # constant data
    await bus.write(2, 0)
    for p in range(4):
        await bus.write(1, p)
        await bus.write(9, p)
        await bus.write(7, 0b1000)
        await walk(bus, 20)
        assert not ((await bus.read(6)) & 8)
        assert await bus.read(0x200) == (0 if p == 0 else (1 << 64) - 1)


@cocotb.test()
async def test_busy_writes_and_abort(dut):
    bus = await setup(dut)
    await bus.write(4, 100)
    await bus.write(2, 5)
    await bus.write(8, 1)
    for _ in range(20):
        if (await bus.read(6)) & 3 == 2:
            break
    s = await bus.read(6)
    assert s & 0x14 == 0x14, hex(s)
    assert await bus.read(2) == 0x7FFFFFFF
    assert await bus.read(5) == 2
    assert await bus.read(0xC) == 2
    await bus.write(7, 4)
    assert (await bus.read(6)) & 4 == 0
    # saturation
    for pre, bits, want in ((0xFFFFFFF0, 15, 0xFFFFFFFF), (0xFFFFFFF0, 16, 0xFFFFFFFF),
                            (0xFFFFFFF0, 14, 0xFFFFFFFE), (0xFFFFFFFF, 1, 0xFFFFFFFF)):
        await bus.write(9, 0)
        await bus.write(7, 0b1000)
        await bus.write(0x100, (1 << 32) | 5)
        await bus.write(0x140, (1 << bits) - 1)
        await bus.write(0xA, pre)
        assert await bus.read(0xA) == pre
        await walk(bus, 8)
        assert await bus.read(0xA) == want, (pre, bits)
        assert await bus.read(0x405) == (await bus.read(0x205)) ^ ((1 << bits) - 1)
