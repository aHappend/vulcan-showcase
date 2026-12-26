"""Builder's smoke bench for sort8 (proves nothing; the Verifier's tests/ do).

Inputs are driven at the falling edge and sampled by the design at the next rising edge; rvalid/rdata are looked at
at the following falling edge (the cycle after the sampling edge, R-1).
"""

from __future__ import annotations

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

TOP = "sort8"
ROLE_ID = 0x534F525438000001
ID, STATUS, CTRL, MODE, IN0, IN1, COUNT, OUT0, OUT1, POS = 0, 1, 2, 3, 4, 5, 6, 8, 9, 10


def ref(xs, signed, desc):
    def key(i):
        v = xs[i]
        if signed and v & 0x8000:
            v -= 0x10000
        return -v if desc else v
    p = sorted(range(8), key=lambda i: (key(i), i))
    return [xs[i] for i in p], p


def pack16(vals):
    w = 0
    for j, v in enumerate(vals):
        w |= (v & 0xFFFF) << (16 * j)
    return w


def pack_pos(p):
    w = 0
    for j, v in enumerate(p):
        w |= v << (4 * j)
    return w


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.prev_read = False
        self.cycle = 0

    async def step(self, op=None):
        """One clock cycle: op = None (idle), ('r', addr) or ('w', addr, data). Returns the read data answered in
        the cycle after the edge (for the read issued the cycle before), or None; checks rvalid each cycle."""
        d = self.dut
        d.reg_read.value = 0
        d.reg_write.value = 0
        if op is not None:
            d.reg_addr.value = op[1]
            if op[0] == "r":
                d.reg_read.value = 1
            else:
                d.reg_write.value = 1
                d.reg_wdata.value = op[2]
        else:
            d.reg_addr.value = random.getrandbits(18)
            d.reg_wdata.value = random.getrandbits(64)
        await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        self.cycle += 1
        rv = int(d.reg_rvalid.value)
        is_read = op is not None and op[0] == "r"
        assert rv == int(is_read), f"rvalid {rv} after op {op} at cycle {self.cycle}"
        return int(d.reg_rdata.value) if is_read else None

    async def read(self, a):
        return await self.step(("r", a))

    async def write(self, a, v):
        await self.step(("w", a, v))


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    await FallingEdge(dut.clk)
    # a read during reset is not answered, rvalid low throughout
    dut.reg_read.value = 1
    for _ in range(3):
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
        assert int(dut.reg_rvalid.value) == 0
    dut.reg_read.value = 0
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    assert int(dut.reg_rvalid.value) == 0
    return Bus(dut)


def gen(rng, kind):
    if kind == "random":
        return [rng.getrandbits(16) for _ in range(8)]
    if kind == "same":
        v = rng.getrandbits(16)
        return [v] * 8
    if kind == "sorted":
        return sorted(rng.getrandbits(16) for _ in range(8))
    if kind == "reverse":
        return sorted((rng.getrandbits(16) for _ in range(8)), reverse=True)
    if kind == "dups":
        few = [rng.getrandbits(16) for _ in range(rng.randint(2, 3))]
        return [rng.choice(few) for _ in range(8)]
    return [rng.choice([0, 0x7FFF, 0x8000, 0xFFFF, 1, 0x7FFE, 0x8001]) for _ in range(8)]


@cocotb.test()
async def test_smoke(dut):
    bus = await setup(dut)
    assert await bus.read(ID) == ROLE_ID
    assert await bus.read(STATUS) == 0
    assert await bus.read(COUNT) == 0
    for a in (OUT0, OUT1, POS, MODE, IN0, IN1, CTRL, 7, 11, 0x3FFFF, 0x10004):
        assert await bus.read(a) == 0, a
    # contract example: [5,3,5,1,...]
    xs = [5, 3, 5, 1, 9, 9, 9, 9]
    await bus.write(IN0, pack16(xs[:4]))
    await bus.write(IN1, pack16(xs[4:]))
    await bus.write(MODE, 0)
    await bus.write(CTRL, 1)          # accepted at edge t
    # reads every cycle: read k is sampled at edge t+k
    st = []
    for k in range(1, 14):
        st.append(await bus.read(STATUS))
    assert st[:10] == [1] * 10 and st[10:] == [2] * 3, st
    want, p = ref(xs, False, False)
    assert await bus.read(OUT0) == pack16(want[:4])
    assert await bus.read(OUT1) == pack16(want[4:])
    assert await bus.read(POS) == pack_pos(p)
    assert await bus.read(COUNT) == 1

    # result registers: old values exactly up to edge t+10, new from t+11
    xs2 = [0xFFFF, 1, 0x8000, 0x7FFF, 0, 2, 3, 4]
    await bus.write(IN0, pack16(xs2[:4]))
    await bus.write(IN1, pack16(xs2[4:]))
    await bus.write(MODE, 3)
    await bus.write(CTRL, 1)
    old = pack16(want[:4])
    got = [await bus.read(OUT0) for _ in range(12)]
    want2, p2 = ref(xs2, True, True)
    assert got[:10] == [old] * 10 and got[10:] == [pack16(want2[:4])] * 2, [hex(g) for g in got]

    # start while busy ignored; input write while busy doesn't affect the sort in flight
    xs3 = [rng_v for rng_v in (7, 6, 5, 4, 3, 2, 1, 0)]
    await bus.write(IN0, pack16(xs3[:4]))
    await bus.write(IN1, pack16(xs3[4:]))
    await bus.write(MODE, 0)
    await bus.write(CTRL, 1)          # t
    await bus.write(IN0, 0)           # t+1
    for _ in range(8):                # t+2 .. t+9: starts ignored
        await bus.write(CTRL, 1)
    await bus.write(CTRL, 1)          # t+10: completion edge, still ignored
    assert await bus.read(STATUS) == 2  # t+11
    want3, p3 = ref(xs3, False, False)
    assert await bus.read(OUT0) == pack16(want3[:4])
    assert await bus.read(POS) == pack_pos(p3)
    assert await bus.read(COUNT) == 3
    assert await bus.read(IN0) == 0
    await bus.write(CTRL, 0)          # wdata[0]=0: no start
    assert await bus.read(STATUS) == 2


@cocotb.test()
async def test_random(dut):
    bus = await setup(dut)
    rng = random.Random(1234)
    kinds = ["random", "same", "sorted", "reverse", "dups", "extremes"]
    n = 0
    for it in range(3000):
        xs = gen(rng, kinds[it % len(kinds)])
        signed, desc = (it // 6) % 2, (it // 12) % 2
        await bus.write(IN0, pack16(xs[:4]))
        await bus.write(IN1, pack16(xs[4:]))
        await bus.write(MODE, signed | (desc << 1) | (rng.getrandbits(62) << 2))
        await bus.write(CTRL, 1 | (rng.getrandbits(63) << 1))
        for _ in range(10):
            await bus.step()
        want, p = ref(xs, signed, desc)
        assert await bus.read(STATUS) == 2
        o0 = await bus.read(OUT0)
        o1 = await bus.read(OUT1)
        ps = await bus.read(POS)
        assert (o0, o1, ps) == (pack16(want[:4]), pack16(want[4:]), pack_pos(p)), (xs, signed, desc)
        n += 1
    assert await bus.read(COUNT) == n
    dut._log.info(f"sorts checked: {n}")


@cocotb.test()
async def test_reset_midsort(dut):
    bus = await setup(dut)
    await bus.write(IN0, 0x0004000300020001)
    await bus.write(CTRL, 1)
    for _ in range(5):
        await bus.step()
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    for _ in range(12):
        await bus.step()
    assert await bus.read(STATUS) == 0
    assert await bus.read(COUNT) == 0
    assert await bus.read(OUT0) == 0
    assert await bus.read(IN0) == 0
    # a start at the very first edge after a reset release
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    dut.reg_write.value = 1
    dut.reg_addr.value = CTRL
    dut.reg_wdata.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.reg_write.value = 0
    st = [await bus.read(STATUS) for _ in range(11)]
    assert st == [1] * 10 + [2], str(st)   # reads sampled at t+1 .. t+11
    await bus.write(IN0, 0x0001000200030004)
    await bus.write(CTRL, 1)
    for _ in range(10):
        await bus.step()
    assert await bus.read(STATUS) == 2
    assert await bus.read(OUT0) == 0
    assert await bus.read(OUT1) == 0x0004000300020001
    assert await bus.read(POS) == 0x01237654  # lanes 4..7 (zeros) first, then 3,2,1,0 -> nibbles j=0..7
