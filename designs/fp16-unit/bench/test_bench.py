# Builder's bench for fp16_unit (proves nothing): register-bus timing per
# spec/architecture.md sections 2-4, and the 16 directed cases of section 5.
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

TOP = "fp16_unit"

ID = 0x0000_0001_4650_3136
R_ID, R_OPS, R_CTL, R_RES, R_STAT, R_CNT = range(6)

DIRECTED = [
    (3, 0x3DA8, 0x02D4, 0x0400, 0x1),
    (3, 0x3BFF, 0x0400, 0x0400, 0x3),
    (3, 0x0001, 0x3C00, 0x0001, 0x0),
    (3, 0x7BFF, 0x4000, 0x7C00, 0x5),
    (1, 0x7BFF, 0x7BFF, 0x7C00, 0x5),
    (3, 0x0001, 0x3800, 0x0000, 0x3),
    (3, 0x0001, 0x3E00, 0x0002, 0x3),
    (1, 0x03FF, 0x0001, 0x0400, 0x0),
    (2, 0x3C00, 0x3C00, 0x0000, 0x0),
    (1, 0x3C00, 0xBC00, 0x0000, 0x0),
    (1, 0x8000, 0x8000, 0x8000, 0x0),
    (2, 0x3C01, 0x3C00, 0x1400, 0x0),
    (2, 0x7C00, 0x7C00, 0x7E00, 0x8),
    (3, 0x0000, 0x7C00, 0x7E00, 0x8),
    (1, 0x7C01, 0x3C00, 0x7E00, 0x8),
    (3, 0xFE01, 0x3C00, 0x7E00, 0x0),
]


def result_word(op, a, b, r, flags):
    # flags bits: NV OF UF NX = 3..0
    return (b << 48) | (a << 32) | (op << 24) | (flags << 16) | r


class Bus:
    def __init__(self, dut):
        self.dut = dut

    async def step(self, rd=None, wr=None):
        """One cycle: drive at the falling edge, sample the response after
        the rising edge. Returns (rvalid, rdata) of this cycle's access."""
        d = self.dut
        d.reg_read.value = 1 if rd is not None else 0
        d.reg_write.value = 1 if wr is not None else 0
        if wr is not None:
            d.reg_addr.value = wr[0]
            d.reg_wdata.value = wr[1]
            if rd is not None:
                assert rd == wr[0]
        else:
            d.reg_addr.value = rd if rd is not None else 0
            d.reg_wdata.value = 0
        await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        d.reg_write.value = 0
        rv = int(d.reg_rvalid.value)
        rdata = int(d.reg_rdata.value)
        if rd is not None:
            assert rv == 1, "rvalid missing one cycle after the read"
        else:
            assert rv == 0, "rvalid without a read"
        return rdata

    async def read(self, addr):
        return await self.step(rd=addr)

    async def write(self, addr, val):
        await self.step(wr=(addr, val))

    async def idle(self, n=1):
        for _ in range(n):
            await self.step()


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    await FallingEdge(dut.clk)
    for _ in range(3):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    return Bus(dut)


async def run_op(bus, op, a, b):
    await bus.write(R_OPS, (b << 16) | a)
    await bus.write(R_CTL, op)
    for _ in range(4):
        assert (await bus.read(R_STAT)) == 0x1
    assert (await bus.read(R_STAT)) == 0x2
    return await bus.read(R_RES)


@cocotb.test()
async def test_reset_and_map(dut):
    bus = await setup(dut)
    assert await bus.read(R_ID) == ID
    for r in (R_OPS, R_CTL, R_RES, R_STAT, R_CNT):
        assert await bus.read(r) == 0, f"reg {r} not 0 after reset"
    for addr in (6, 7, 0x100, 0x3FFFF, 0x20001):
        assert await bus.read(addr) == 0
    # writes to read-only / unmapped registers do nothing
    await bus.write(R_ID, 0xFFFF)
    await bus.write(R_RES, 0xFFFF)
    await bus.write(R_STAT, 0x7)
    await bus.write(R_CNT, 5)
    await bus.write(0x10002, 1)              # CONTROL's low bits, upper bit set: no start
    await bus.write(0x20002, 1)
    assert await bus.read(R_ID) == ID
    assert await bus.read(R_STAT) == 0
    assert await bus.read(R_CNT) == 0
    # operands: undefined bits read 0
    await bus.write(R_OPS, 0xFFFF_FFFF_1234_5678)
    assert await bus.read(R_OPS) == 0x1234_5678
    # read and write on the same edge: read returns the old value
    assert await bus.step(rd=R_OPS, wr=(R_OPS, 0xAAAA_5555)) == 0x1234_5678
    assert await bus.read(R_OPS) == 0xAAAA_5555
    # idle cycles: no rvalid
    await bus.idle(3)


@cocotb.test()
async def test_timing(dut):
    bus = await setup(dut)
    a, b = 0x3C00, 0x4000           # 1 + 2 = 3 = 0x4200
    await bus.write(R_OPS, (b << 16) | a)
    await bus.write(R_CTL, 0xF9)     # [2:0] = 1, upper bits ignored
    # edge t was the write's edge; reads sampled at t+1 .. t+4
    for k in range(4):
        assert await bus.read(R_RES) == 0, f"RESULT changed early at t+{k+1}"
    assert await bus.read(R_RES) == result_word(1, a, b, 0x4200, 0)
    assert await bus.read(R_CTL) == 1
    assert await bus.read(R_STAT) == 0x2
    assert await bus.read(R_CNT) == 1

    # STATUS timing on a second op; busy writes ignored, OPERANDS write at t+4
    await bus.write(R_OPS, (0x4000 << 16) | 0x4000)
    await bus.write(R_CTL, 3)                          # edge t, MUL 2*2
    assert await bus.read(R_STAT) == 0x1               # t+1
    await bus.write(R_CTL, 1)                          # t+2: ignored
    await bus.write(R_CTL, 5)                          # t+3: ignored (no ERR)
    await bus.write(R_OPS, 0x3C00_3C00)                # t+4: takes, op unaffected
    assert await bus.read(R_STAT) == 0x2               # t+5
    assert await bus.read(R_RES) == result_word(3, 0x4000, 0x4000, 0x4400, 0)
    assert await bus.read(R_CTL) == 3
    assert await bus.read(R_CNT) == 2
    assert await bus.read(R_OPS) == 0x3C00_3C00

    # a write at t+4 is ignored: next start accepted at t+5 at the earliest
    await bus.write(R_CTL, 2)                          # t: 1 - 1 = 0
    await bus.idle(2)                                  # t+1, t+2
    await bus.write(R_OPS, 0x3800_3C00)                # t+3: A=1, B=0.5
    await bus.write(R_CTL, 1)                          # t+4: ignored
    await bus.write(R_CTL, 1)                          # t+5: accepted, 1 + 0.5
    assert await bus.read(R_RES) == result_word(2, 0x3C00, 0x3C00, 0x0000, 0)  # t'+1
    assert await bus.read(R_STAT) == 0x1
    await bus.idle(2)                                  # t'+3, t'+4
    assert await bus.read(R_STAT) == 0x2               # t'+5
    assert await bus.read(R_RES) == result_word(1, 0x3C00, 0x3800, 0x3E00, 0)
    assert await bus.read(R_CNT) == 4


@cocotb.test()
async def test_reject(dut):
    bus = await setup(dut)
    # reject before any op: DONE stays 0
    await bus.write(R_CTL, 0)
    assert await bus.read(R_STAT) == 0x4
    assert await bus.read(R_CTL) == 0
    w = await run_op(bus, 3, 0x3C00, 0x3C00)
    assert w == result_word(3, 0x3C00, 0x3C00, 0x3C00, 0)
    for bad in (4, 5, 6, 7, 0, 0xC):
        await bus.write(R_OPS, 0x1111_2222)
        await bus.write(R_CTL, bad)
        assert await bus.read(R_STAT) == 0x6           # DONE kept, ERR set
        assert await bus.read(R_CTL) == (bad & 7)
        assert await bus.read(R_RES) == w
        assert await bus.read(R_CNT) == 1
    # accepted start clears ERR
    await bus.write(R_OPS, 0x3C00_3C00)
    await bus.write(R_CTL, 2)
    assert await bus.read(R_STAT) == 0x1
    await bus.idle(3)
    assert await bus.read(R_STAT) == 0x2


@cocotb.test()
async def test_directed(dut):
    bus = await setup(dut)
    n = 0
    for op, a, b, r, f in DIRECTED:
        got = await run_op(bus, op, a, b)
        want = result_word(op, a, b, r, f)
        assert got == want, f"op{op} {a:04x} {b:04x}: got {got:016x} want {want:016x}"
        n += 1
    assert await bus.read(R_CNT) == n


@cocotb.test()
async def test_back_to_back(dut):
    bus = await setup(dut)
    # starts every 5 cycles with no reads in between, checked afterwards
    rng = random.Random(7)
    for _ in range(50):
        a = rng.choice([0x3C00, 0x4000, 0x3800, 0xC000])
        b = rng.choice([0x3C00, 0x4000, 0x3800, 0xC000])
        await bus.write(R_OPS, (b << 16) | a)
        await bus.write(R_CTL, 3)        # edge t
        await bus.idle(3)                # t+1..t+3
        # t+4 must still be busy: a write of OPERANDS is fine
        assert await bus.read(R_STAT) == 0x1   # sampled at t+4
        # product of powers of two and -2: exact
        res = await bus.read(R_RES)            # t+5
        assert (res >> 24) & 7 == 3 and (res >> 32) & 0xFFFF == a and res >> 48 == b
        assert (res >> 16) & 0xF == 0
    assert await bus.read(R_CNT) == 50
