# Builder's bench for gcd32 (proves nothing; the Verifier's tests do).
# Drives the softreg bus, compares RESULT with math.gcd and CYCLES with the
# spec 4.4 model, counts the cycles from start to done independently by
# polling STATUS every cycle, and checks a few same-edge rules of spec 5.3.
import math
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, Timer

TOP = "gcd32"

ID, A, B, CTRL, STATUS, RESULT, CYCLES = range(7)


def gcd32_model(A, B):
    a, b, k, n = A, B, 0, 0
    while True:
        n += 1
        if a == 0 or b == 0:
            g = b if a == 0 else a
            break
        if a % 2 == 0 and b % 2 == 0:
            a >>= 1; b >>= 1; k += 1
        elif a % 2 == 0:
            a >>= 1
        elif b % 2 == 0:
            b >>= 1
        elif a > b:
            a = (a - b) >> 1
        else:
            b = (b - a) >> 1
    return g << k, n + k


class Bus:
    def __init__(self, dut):
        self.dut = dut
        dut.reg_read.value = 0
        dut.reg_write.value = 0
        dut.reg_addr.value = 0
        dut.reg_wdata.value = 0

    async def write(self, addr, data):
        d = self.dut
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        await RisingEdge(d.clk)
        d.reg_write.value = 0

    async def read_now(self, addr):
        d = self.dut
        d.reg_read.value = 1
        d.reg_addr.value = addr
        await RisingEdge(d.clk)          # Er samples the read
        d.reg_read.value = 0
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 1, "rvalid not high after Er"
        v = int(d.reg_rdata.value)
        await RisingEdge(d.clk)
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 0, "rvalid high for more than one cycle"
        await Timer(1, unit="ps")        # leave ReadOnly before driving again
        return v


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    bus = Bus(dut)
    dut.rst_n.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    return bus


async def run_op(dut, bus, x, y):
    """Write A, B, start; then read STATUS every cycle (back to back) and
    count edges from the accepting edge E0 to the done edge."""
    await bus.write(A, x)
    await bus.write(B, y)
    # start write sampled at edge E0
    dut.reg_write.value = 1
    dut.reg_addr.value = CTRL
    dut.reg_wdata.value = 1
    await RisingEdge(dut.clk)            # E0
    dut.reg_write.value = 0
    # back-to-back reads of STATUS: read j sampled at edge E0+j
    dut.reg_read.value = 1
    dut.reg_addr.value = STATUS
    # The read sampled at edge E0+j+1 answers right after that edge with the
    # state after edge E0+j: so iteration j sees the state after E0+j.
    n = None
    for j in range(200):
        await RisingEdge(dut.clk)        # E0+j+1
        await ReadOnly()
        assert int(dut.reg_rvalid.value) == 1
        st = int(dut.reg_rdata.value)
        assert st in (1, 2), f"STATUS {st:#x} at read {j}"
        if j == 0:
            assert st == 1, "read right after start must see busy, not done"
        if st == 2:
            n = j                        # done set at edge E0+j
            break
    assert n is not None, "no done within 200 cycles"
    await RisingEdge(dut.clk)
    dut.reg_read.value = 0
    r = await bus.read_now(RESULT)
    c = await bus.read_now(CYCLES)
    return r, c, n


@cocotb.test()
async def test_regs_basic(dut):
    bus = await setup(dut)
    assert await bus.read_now(ID) == 0x0000_0047_4344_3332
    for i in (A, B, CTRL, STATUS, RESULT, CYCLES, 7, 0x3FFFF, 0x20000):
        assert await bus.read_now(i) == 0, f"reset value of {i}"
    await bus.write(A, 0xFFFF_FFFF_1234_5678)
    await bus.write(B, 0xDEAD_BEEF_8765_4321)
    assert await bus.read_now(A) == 0x1234_5678
    assert await bus.read_now(B) == 0x8765_4321
    await bus.write(0x10001, 0x55)  # alias of A in 16 bits: must be ignored
    await bus.write(0x20001, 0x55)  # alias of A in 17 bits: must be ignored
    assert await bus.read_now(A) == 0x1234_5678
    await bus.write(CTRL, 0)  # no start
    assert await bus.read_now(STATUS) == 0
    # start then ignored start / operand change while busy
    await bus.write(A, 2**31)
    await bus.write(B, 2**31)
    await bus.write(CTRL, 1)
    assert await bus.read_now(STATUS) == 1
    await bus.write(A, 3)
    await bus.write(CTRL, 1)
    for _ in range(80):
        await RisingEdge(dut.clk)
    assert await bus.read_now(STATUS) == 2
    assert await bus.read_now(RESULT) == 2**31
    assert await bus.read_now(CYCLES) == 64
    assert await bus.read_now(A) == 3


@cocotb.test()
async def test_ops(dut):
    bus = await setup(dut)
    rng = random.Random(1)
    cases = [(0, 0), (0, 5), (7, 0), (0xFFFFFFFF, 0xFFFFFFFF), (1, 0xFFFFFFFF),
             (2**31, 2**31), (0xFFFFFFFF, 2**31), (2**31, 0xFFFFFFFF),
             (2**31, 2**30), (1, 1), (0, 0xFFFFFFFF), (0xFFFFFFFF, 0)]
    cases += [((1 << m) - 1, 2**31) for m in range(1, 33)]
    cases += [(1 << i, 1 << j) for i in range(0, 32, 3) for j in range(0, 32, 5)]
    for _ in range(3000):
        s = rng.random()
        if s < 0.6:
            x, y = rng.getrandbits(32), rng.getrandbits(32)
        else:
            g = rng.getrandbits(rng.randint(1, 16)) or 1
            x = (rng.getrandbits(16) * g) & 0xFFFFFFFF
            y = (rng.getrandbits(16) * g) & 0xFFFFFFFF
        cases.append((x, y))
    maxn = 0
    for x, y in cases:
        r, c, n = await run_op(dut, bus, x, y)
        er, en = gcd32_model(x, y)
        assert r == math.gcd(x, y) == er, f"gcd({x:#x},{y:#x}) = {r:#x}"
        assert c == en == n, f"cycles({x:#x},{y:#x}): CYCLES {c} counted {n} model {en}"
        maxn = max(maxn, n)
    dut._log.info(f"{len(cases)} ops, max cycles {maxn}")
    assert maxn == 64
