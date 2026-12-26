# Builder's bench for secded64 (proves nothing; the Verifier's tests do).
import random
import itertools
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, Timer

TOP = "secded64"

# ---- reference model from spec/architecture.md sections 2, 3
DPOS = []
p = 1
while len(DPOS) < 64:
    if p & (p - 1):
        DPOS.append(p)
    p += 1
assert DPOS[0] == 3 and DPOS[63] == 71
POS2IDX = {pos: i for i, pos in enumerate(DPOS)}


def ham(d):
    c = 0
    for j in range(7):
        b = 0
        for i in range(64):
            if (DPOS[i] >> j) & 1:
                b ^= (d >> i) & 1
        c |= b << j
    return c


def enc(d):
    c = ham(d)
    c7 = bin(d).count("1") & 1 ^ bin(c).count("1") & 1
    return c | (c7 << 7)


def dec(rd, rc):
    s = (rc & 0x7F) ^ ham(rd)
    par = (bin(rd).count("1") + bin(rc).count("1")) & 1
    if par == 0:
        return (rd, 0x7F, 0 if s == 0 else 2)
    if s == 0:
        return (rd, 71, 1)
    if s & (s - 1) == 0:
        return (rd, 64 + s.bit_length() - 1, 1)
    if s in POS2IDX:
        i = POS2IDX[s]
        return (rd ^ (1 << i), i, 1)
    return (rd, 0x7F, 2)


assert enc(1) == 0x83 and enc(0) == 0 and enc((1 << 64) - 1) == 0xFF

M64 = (1 << 64) - 1


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.lat = None

    async def write(self, addr, data):
        d = self.dut
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        d.reg_write.value = 1
        await RisingEdge(d.clk)
        d.reg_write.value = 0
        for _ in range(4):
            await RisingEdge(d.clk)

    async def read(self, addr):
        d = self.dut
        d.reg_addr.value = addr
        d.reg_read.value = 1
        await RisingEdge(d.clk)
        d.reg_read.value = 0
        n = 0
        while True:
            await ReadOnly()
            if int(d.reg_rvalid.value):
                v = int(d.reg_rdata.value)
                break
            await RisingEdge(d.clk)
            n += 1
            assert n < 10, "no rvalid"
        lat = n + 1
        if self.lat is None:
            self.lat = lat
        assert lat == self.lat, f"latency {lat} != {self.lat}"
        await RisingEdge(d.clk)
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 0, "rvalid longer than one cycle"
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
    # a read and a write during reset must be dropped
    dut.reg_read.value = 1
    dut.reg_write.value = 1
    dut.reg_addr.value = 4
    dut.reg_wdata.value = 0x1234
    await RisingEdge(dut.clk)
    await ReadOnly()
    assert int(dut.reg_rvalid.value) == 0
    await RisingEdge(dut.clk)
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    await ReadOnly()
    assert int(dut.reg_rvalid.value) == 0
    await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)
    await ReadOnly()
    assert int(dut.reg_rvalid.value) == 0
    await RisingEdge(dut.clk)
    return Bus(dut)


async def check_slot(bus, k, rd, rc):
    await bus.write(8 + 4 * k, rd)
    await bus.write(9 + 4 * k, rc | (0xABCDEF << 8))
    q, pos, st = dec(rd, rc)
    got_q = await bus.read(10 + 4 * k)
    got_i = await bus.read(11 + 4 * k)
    assert got_q == q, f"slot {k} r={rc:02x}_{rd:016x}: out {got_q:016x} != {q:016x}"
    assert got_i == (st << 8) | pos, f"slot {k} r={rc:02x}_{rd:016x}: info {got_i:x} != {(st << 8) | pos:x}"
    return st


@cocotb.test()
async def test_regmap_reset(dut):
    bus = await setup(dut)
    want = {0: 0x5345434445443634, 1: 0, 2: 0, 3: 0, 4: 0, 5: 0, 6: 0, 7: 0}
    for k in range(3):
        want.update({8 + 4 * k: 0, 9 + 4 * k: 0, 10 + 4 * k: 0, 11 + 4 * k: 0x7F})
    for a, v in want.items():
        assert await bus.read(a) == v, f"reset reg {a}"
    for a in (20, 21, 0x3FFFF, 0x100, 0x10004):
        assert await bus.read(a) == 0
    dut._log.info(f"read latency = {bus.lat}")
    # writes: every index counts, RO ignored, aliases absent
    await bus.write(0, 1)
    await bus.write(5, 0xFF)
    await bus.write(0x10004, 0xDEAD)   # alias of 4 in low bits: must be ignored
    await bus.write(4, 1)
    await bus.write(9, 0xFFFF_FF83)
    assert await bus.read(0) == 0x5345434445443634
    assert await bus.read(1) == 5
    assert await bus.read(4) == 1
    assert await bus.read(5) == 0x83
    assert await bus.read(9) == 0x83
    # read twice same value
    assert await bus.read(1) == 5


@cocotb.test()
async def test_enc_bench(dut):
    bus = await setup(dut)
    rng = random.Random(1)
    vals = [0, 1, M64] + [1 << i for i in range(64)] + [rng.getrandbits(64) for _ in range(100)]
    for v in vals:
        await bus.write(4, v)
        got = await bus.read(5)
        assert got == enc(v), f"enc {v:016x}: {got:02x} != {enc(v):02x}"


@cocotb.test()
async def test_dec_bench(dut):
    bus = await setup(dut)
    rng = random.Random(2)
    words = [0, 1, M64, rng.getrandbits(64)]
    for wi, d in enumerate(words):
        cw = d | (enc(d) << 64)
        k = wi % 3
        assert await check_slot(bus, k, d, enc(d)) == 0
        for b in range(72):
            e = cw ^ (1 << b)
            assert await check_slot(bus, (k + b) % 3, e & M64, e >> 64) == 1
        if wi < 2:
            for a, b in itertools.combinations(range(72), 2):
                e = cw ^ (1 << a) ^ (1 << b)
                assert await check_slot(bus, (a + b) % 3, e & M64, e >> 64) == 2
    # SUMMARY
    await check_slot(bus, 0, 1, 0x83)
    await check_slot(bus, 1, 1, 0x82)
    await check_slot(bus, 2, 7, 0x83)
    assert await bus.read(2) == (2 << 4) | (1 << 2) | 0
    # random >=3 error patterns are deterministic per spec table
    for _ in range(300):
        await check_slot(bus, rng.randrange(3), rng.getrandbits(64), rng.getrandbits(8))
