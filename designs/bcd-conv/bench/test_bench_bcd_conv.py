# Builder's bench for bcd_conv (proves nothing; the Verifier's tests/ do).
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

TOP = "bcd_conv"

ID, BIN_IN, BCD_IN, STATUS, RESULT, START_CNT, DONE_CNT, ERR_CNT, LAST_IN = range(9)
L = 40


def to_bcd(x):
    v = 0
    for i in range(10):
        v |= (x % 10) << (4 * i)
        x //= 10
    return v


def from_bcd(d):
    """returns (err, result)"""
    s = 0
    for i in range(10):
        di = (d >> (4 * i)) & 0xF
        if di > 9:
            return 1, 0
        s += di * 10 ** i
    if s > 0xFFFFFFFF:
        return 1, 0
    return 0, s


class Bus:
    def __init__(self, dut):
        self.dut = dut

    async def cycle(self, op=None):
        """op: None (idle), ('r', addr) or ('w', addr, data). Returns (rvalid, rdata) seen after it."""
        d = self.dut
        d.reg_read.value = 0
        d.reg_write.value = 0
        if op is not None:
            if op[0] == "r":
                d.reg_read.value = 1
                d.reg_addr.value = op[1]
            else:
                d.reg_write.value = 1
                d.reg_addr.value = op[1]
                d.reg_wdata.value = op[2]
        await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        d.reg_write.value = 0
        return int(d.reg_rvalid.value), int(d.reg_rdata.value)

    async def read(self, addr):
        rv, data = await self.cycle(("r", addr))
        assert rv == 1, f"no rvalid for read of {addr}"
        rv2, _ = await self.cycle()
        assert rv2 == 0, "rvalid held more than one cycle"
        return data

    async def write(self, addr, data):
        rv, _ = await self.cycle(("w", addr, data))
        assert rv == 0


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    await FallingEdge(dut.clk)
    for _ in range(3):
        await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    return Bus(dut)


async def convert(bus, addr, data):
    await bus.write(addr, data)
    for _ in range(L + 2):
        await bus.cycle()
    st = await bus.read(STATUS)
    res = await bus.read(RESULT)
    return st, res


@cocotb.test()
async def test_reset_and_map(dut):
    bus = await setup(dut)
    # first access in the cycle right after reset release
    assert await bus.read(ID) == 0x4243445F434F4E56
    for a in (BIN_IN, BCD_IN, STATUS, RESULT, START_CNT, DONE_CNT, ERR_CNT, LAST_IN, 9, 100, 0x3FFFF):
        assert await bus.read(a) == 0, a
    # writes to read-only / undefined do nothing
    for a in (0, 3, 4, 5, 6, 7, 8, 9, 0x3FFFF):
        await bus.write(a, 0xFFFFFFFFFFFFFFFF)
    for _ in range(50):
        await bus.cycle()
    for a in (STATUS, RESULT, START_CNT, DONE_CNT, LAST_IN, 0x3FFFF):
        assert await bus.read(a) == 0, a
    assert await bus.read(ID) == 0x4243445F434F4E56
    # high bits ignored
    await bus.write(BIN_IN, 0xDEADBEEF_12345678)
    assert await bus.read(BIN_IN) == 0x12345678
    await bus.write(BCD_IN, 0xFFFFFF12_34567890)
    assert await bus.read(BCD_IN) == 0x1234567890
    assert await bus.read(BIN_IN) == 0x12345678  # other input kept
    assert await bus.read(LAST_IN) == 0x1234567890


@cocotb.test()
async def test_timing(dut):
    bus = await setup(dut)
    for (addr, data, dirb) in [(BIN_IN, 4294967295, 0), (BCD_IN, to_bcd(123456789), 1),
                               (BCD_IN, 0xA, 1), (BIN_IN, 0, 0)]:
        if addr == BIN_IN:
            exp_err, exp_res = 0, to_bcd(data)
        else:
            exp_err, exp_res = from_bcd(data)
        s0 = await bus.read(START_CNT)
        d0 = await bus.read(DONE_CNT)
        # start at edge t, then a read every cycle: the read at op k is sampled at edge t+k
        await bus.cycle(("w", addr, data))
        for k in range(1, 46):
            reg = STATUS if k % 2 else RESULT
            if k in (40, 41):
                # check both registers at 40 and 41 by reading STATUS; RESULT checked at 42..45
                reg = STATUS
            rv, v = await bus.cycle(("r", reg))
            assert rv == 1
            if reg == STATUS:
                if k <= L:
                    assert v == (0b0010 | (dirb << 3)), f"k={k} status={v:#x}"
                else:
                    assert v == (0b0001 | (exp_err << 2) | (dirb << 3)), f"k={k} status={v:#x}"
            else:
                if k <= L:
                    assert v == 0, f"k={k} result={v:#x}"
                else:
                    assert v == exp_res, f"k={k} result={v:#x} exp {exp_res:#x}"
        await bus.cycle()
        assert await bus.read(START_CNT) == s0 + 1
        assert await bus.read(DONE_CNT) == d0 + 1
    # RESULT read at k = 41 exactly
    await bus.cycle(("w", BIN_IN, 99999))
    for k in range(1, 41):
        await bus.cycle()
    rv, v = await bus.cycle(("r", RESULT))
    assert v == to_bcd(99999), f"{v:#x}"


@cocotb.test()
async def test_restart(dut):
    bus = await setup(dut)
    # start BCD error conversion, restart with BIN at k=20, restart again at k=39
    await bus.cycle(("w", BCD_IN, 0xFFFFFFFFFF))
    for _ in range(19):
        await bus.cycle()
    await bus.cycle(("w", BIN_IN, 12345))   # t'
    for _ in range(38):
        await bus.cycle()
    await bus.cycle(("w", BIN_IN, 777))     # t'' = t' + 39
    for k in range(1, 41):
        rv, v = await bus.cycle(("r", STATUS))
        assert v == 0b0010, f"k={k} {v:#x}"
    rv, v = await bus.cycle(("r", STATUS))
    assert v == 0b0001
    rv, v = await bus.cycle(("r", RESULT))
    assert v == to_bcd(777)
    await bus.cycle()
    assert await bus.read(START_CNT) == 3
    assert await bus.read(DONE_CNT) == 1
    assert await bus.read(ERR_CNT) == 0
    assert await bus.read(BCD_IN) == 0xFFFFFFFFFF
    # done holds
    for _ in range(200):
        await bus.cycle()
    assert await bus.read(STATUS) == 0b0001
    assert await bus.read(DONE_CNT) == 1


@cocotb.test()
async def test_values(dut):
    bus = await setup(dut)
    rng = random.Random(1234)
    vals = [0, 1, 9, 10, 99, 100, 99999, 999999999, 1000000000, 4294967295]
    vals += [2 ** k for k in range(32)] + [2 ** k - 1 for k in range(33)]
    vals += [rng.randrange(1 << 32) for _ in range(300)]
    nerr = 0
    for x in vals:
        st, res = await convert(bus, BIN_IN, x | (rng.randrange(1 << 32) << 32))
        assert st == 0b0001 and res == to_bcd(x), f"bin {x}: st={st:#x} res={res:#x}"
        st, res = await convert(bus, BCD_IN, to_bcd(x) | (rng.randrange(1 << 24) << 40))
        assert st == 0b1001 and res == x, f"bcd {x}: st={st:#x} res={res:#x}"
    errs = []
    for pos in range(10):
        for v in range(10, 16):
            errs.append(v << (4 * pos))
            errs.append((to_bcd(9999999999) & ~(0xF << (4 * pos))) | (v << (4 * pos)))
    errs += [to_bcd(x) for x in (4294967296, 4294967297, 4294967300, 4294968295,
                                 4300000000, 5000000000, 9999999999)]
    errs += [rng.randrange(1 << 40) for _ in range(200)]
    for d in errs:
        e, r = from_bcd(d)
        st, res = await convert(bus, BCD_IN, d)
        assert st == (0b1001 | (e << 2)) and res == r, f"bcd {d:#x}: st={st:#x} res={res:#x}"
        nerr += e
        st, res = await convert(bus, BIN_IN, 5)
        assert st == 0b0001 and res == 5
    assert await bus.read(ERR_CNT) == nerr
    assert await bus.read(DONE_CNT) == 2 * len(vals) + 2 * len(errs)
