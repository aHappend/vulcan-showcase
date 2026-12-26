"""Builder's bench of sincos16 over the softreg bus: register map and reset values, read timing (non-RESULT k = 0,
RESULT k <= 40 and its exact worst case), every phase streamed through PHASE_REF against binary64 with the
statistics registers held to the bench's own count, deliberate reference offsets, clear timing, and the
accumulation bound. Proves nothing; tries the RTL."""

from __future__ import annotations

import random

import cocotb
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge
from sbus import Bus, Edges, ref, s16, start_clock

TOP = "sincos16"

ID, INFO, PHASE, PHASE_REF, RESULT, CONTROL = 0, 1, 2, 3, 4, 5
STATS = list(range(8, 19))      # SIN_MAXERR, SIN_CNT0..GT2, COS_MAXERR, COS_CNT0..GT2, TOTAL


def pref(p, rs, rc):
    return (p & 0xFFFF) | ((rs & 0xFFFF) << 16) | ((rc & 0xFFFF) << 32)


def dec(v):
    return s16(v), s16(v >> 16), (v >> 32) & 0xFFFF, (v >> 48) & 1, v >> 49   # sin, cos, phase, have, rest


async def setup(dut):
    await start_clock(dut)
    e = Edges(dut.clk)
    b = Bus(dut, e)
    r = await b.reset()
    return b, r


async def stats(b):
    out = []
    for a in STATS:
        v, k, _ = await b.read(a, max_k=0)
        assert k == 0
        out.append(v)
    return out


@cocotb.test()
async def test_regs(dut):
    b, r = await setup(dut)
    v, k, e = await b.read(ID, max_k=0)
    assert e == r + 4, (e, r)
    assert v == 0x53494E434F533136 and k == 0
    assert (await b.read(INFO, max_k=0))[0] == 0x1220
    assert await stats(b) == [0] * 11
    v, k, _ = await b.read(RESULT)
    assert v == 0 and k == 0, (hex(v), k)
    for a in (PHASE, PHASE_REF, CONTROL, 6, 7, 19, 0x3FFFF, 0x1FF00):
        v, k, _ = await b.read(a, max_k=0)
        assert v == 0, (a, hex(v))
    await b.write(ID, 0xFFFF)                                  # writes to read-only: no effect
    await b.write(8, 0xFFFF)
    assert (await b.read(ID, max_k=0))[0] == 0x53494E434F533136
    assert (await b.read(8, max_k=0))[0] == 0
    # PHASE is not counted
    await b.write(PHASE, 0x4000)
    v, k, _ = await b.read(RESULT)
    assert dec(v)[:4] == (32767, 0, 0x4000, 1), dec(v)
    assert await stats(b) == [0] * 11


@cocotb.test()
async def test_result_timing(dut):
    b, r = await setup(dut)
    ks = {}
    rng = random.Random(3)
    for gap in list(range(0, 45)) + [100]:
        p = rng.randrange(65536)
        we = await b.write(PHASE, p)
        if gap:
            await b.idle(gap)
            v, k, e = await b.read(RESULT)
        else:
            v, k, e = await b.read(RESULT, now=True)
        assert e - we == gap + 1, (e, we, gap)
        s, c, ph, have, rest = dec(v)
        rs, rc = ref(p)
        assert ph == p and have == 1 and rest == 0 and abs(s - rs) <= 1 and abs(c - rc) <= 1, (p, dec(v))
        ks[gap] = k
        v2, k2, _ = await b.read(RESULT)                         # repeated read: same, at once
        assert v2 == v and k2 == 0
    dut._log.info(f"RESULT k by write->read gap: {ks}")
    assert max(ks.values()) <= 40
    assert ks[0] == 34 and ks[34] == 0, ks
    # back-to-back writes, then read the last
    for p in (0x0000, 0x4000, 0x8000, 0xC000):
        await b.write(PHASE, 0x1111)
        we = await b.write(PHASE, p, now=True)
        v, k, _ = await b.read(RESULT, now=True)
        assert dec(v)[:4] == {0: (0, 32767), 0x4000: (32767, 0), 0x8000: (0, -32767), 0xC000: (-32767, 0)}[p] + (p, 1)


@cocotb.test()
async def test_stream_all(dut):
    """Every phase as PHASE_REF on consecutive clocks; the statistics against the bench's own count of the core's
    outputs (read inside the design) and binary64."""
    b, r = await setup(dut)
    await b.write(CONTROL, 1)
    got = []

    async def mon():
        while True:
            await RisingEdge(dut.clk)
            await ReadOnly()
            if int(dut.u_core.out_valid.value):
                got.append((s16(int(dut.u_core.out_sin.value)), s16(int(dut.u_core.out_cos.value))))

    cocotb.start_soon(mon())
    await FallingEdge(dut.clk)
    for p in range(65536):
        rs, rc = ref(p)
        dut.reg_write.value = 1
        dut.reg_addr.value = PHASE_REF
        dut.reg_wdata.value = pref(p, rs, rc)
        await FallingEdge(dut.clk)
    dut.reg_write.value = 0
    v, k, _ = await b.read(RESULT, now=True)
    assert dec(v)[2:4] == (0xFFFF, 1), dec(v)
    st = await stats(b)
    assert len(got) == 65536
    hs, hc, ms, mc = [0] * 4, [0] * 4, 0, 0
    for p, (s, c) in enumerate(got):
        rs, rc = ref(p)
        es, ec = abs(s - rs), abs(c - rc)
        assert es <= 2 and ec <= 2 and -32767 <= s <= 32767 and -32767 <= c <= 32767, (p, s, c)
        hs[min(es, 3)] += 1
        hc[min(ec, 3)] += 1
        ms, mc = max(ms, es), max(mc, ec)
    want = [ms] + hs + [mc] + hc + [65536]
    dut._log.info(f"stats {st}; bench {want}")
    assert st == want


@cocotb.test()
async def test_stats_offsets(dut):
    b, r = await setup(dut)
    rng = random.Random(5)
    await b.write(CONTROL, 1)
    model = {"s": [0] * 4, "c": [0] * 4, "ms": 0, "mc": 0, "t": 0}
    deltas = [0, 1, -1, 2, -2, 3, -3, 4, 100, -100, 30000]
    for i in range(60):
        p = rng.randrange(65536) if i > 4 else (0, 0x4000, 0x8000, 0xC000, 0x2000)[i]
        await b.write(PHASE, p)
        v, _, _ = await b.read(RESULT)
        s, c = dec(v)[:2]
        ds, dc = rng.choice(deltas), rng.choice(deltas)
        rs = max(-32768, min(32767, s + ds))
        rc = max(-32768, min(32767, c + dc))
        await b.write(PHASE_REF, pref(p, rs, rc))
        es, ec = abs(s - rs), abs(c - rc)
        model["s"][min(es, 3)] += 1
        model["c"][min(ec, 3)] += 1
        model["ms"] = max(model["ms"], es)
        model["mc"] = max(model["mc"], ec)
        model["t"] += 1
        await b.read(RESULT)
        want = [model["ms"]] + model["s"] + [model["mc"]] + model["c"] + [model["t"]]
        assert await stats(b) == want, (i, p, ds, dc)
    # exact 65535: sin = 32767 at 0x4000 against -32768; cos = -32767 at 0x8000 against 32767 (65534)
    await b.write(CONTROL, 1)
    await b.write(PHASE_REF, pref(0x4000, -32768, 0))
    await b.write(PHASE_REF, pref(0x8000, 0, 32767))
    await b.read(RESULT)
    st = await stats(b)
    assert st == [65535, 1, 0, 0, 1, 65534, 1, 0, 0, 1, 2], st
    # clear: written at Ec, read at Ec+1 reads 0
    ec_ = await b.write(CONTROL, 1)
    v, k, e = await b.read(18, max_k=0, now=True)
    assert e == ec_ + 1 and v == 0, (e, ec_, v)
    # CONTROL[0] = 0: no effect
    await b.write(PHASE_REF, pref(0, 5, 32767))
    await b.read(RESULT)
    await b.write(CONTROL, 0x2)
    assert (await b.read(18, max_k=0))[0] == 1
    assert (await b.read(8, max_k=0))[0] == 5
    # accumulation bound (a): find the first edge after Ew whose stats read includes the write
    first = None
    for gap in range(0, 42):
        await b.write(CONTROL, 1)
        await b.idle(50)
        we = await b.write(PHASE_REF, pref(0x1000, 0, 0))
        if gap:
            await b.idle(gap)
            v, _, e = await b.read(18, max_k=0)
        else:
            v, _, e = await b.read(18, max_k=0, now=True)
        if v == 1 and first is None:
            first = e - we
        if e - we >= 40:
            assert v == 1, (gap, e - we)
        await b.idle(50)
    dut._log.info(f"first stats read that includes a PHASE_REF: Ew + {first}")
    assert first is not None and first <= 40


@cocotb.test()
async def test_bus_all(dut):
    """Every phase through the bus: PHASE_REF, then RESULT at once (k <= 40), against binary64; stats at the end."""
    b, r = await setup(dut)
    await b.write(CONTROL, 1)
    kmax = 0
    hs, hc = [0] * 4, [0] * 4
    for p in range(65536):
        rs, rc = ref(p)
        await b.write(PHASE_REF, pref(p, rs, rc))
        v, k, _ = await b.read(RESULT, now=True)
        s, c, ph, have, rest = dec(v)
        assert ph == p and have == 1 and rest == 0, (p, dec(v))
        assert -32767 <= s <= 32767 and -32767 <= c <= 32767, (p, s, c)
        es, ec = abs(s - rs), abs(c - rc)
        assert es <= 2 and ec <= 2, (p, s, c, rs, rc)
        hs[min(es, 3)] += 1
        hc[min(ec, 3)] += 1
        kmax = max(kmax, k)
    st = await stats(b)
    dut._log.info(f"bus all: k max {kmax}; stats {st}; hist sin {hs} cos {hc}")
    assert st == [max(i for i in range(4) if hs[i])] + hs + [max(i for i in range(4) if hc[i])] + hc + [65536]
