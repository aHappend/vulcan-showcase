"""Builder's bench of sincos16_core: the CORDIC's own latency, L = 32, every phase back to back against binary64,
the quadrant points, the output range, and reset dropping what is in flight. Proves nothing; tries the RTL."""

from __future__ import annotations

import random

import cocotb
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge
from sbus import ref, s16, start_clock

TOP = "sincos16_core"


async def run(dut, sched):
    """sched: per edge (rst_n, in_valid, phase), driven before that edge. Returns per edge what is seen after it:
    (out_valid, sin, cos, cordic m_valid)."""
    seen = []
    for rst_n, v, p in sched:
        await FallingEdge(dut.clk)
        dut.rst_n.value = rst_n
        dut.in_valid.value = v
        dut.in_phase.value = p
        await RisingEdge(dut.clk)
        await ReadOnly()
        seen.append((int(dut.out_valid.value), s16(int(dut.out_sin.value)), s16(int(dut.out_cos.value)),
                     int(dut.u_cordic.m_valid.value)))
    return seen


def check_latency(sched, seen, L=32):
    """Every out_valid edge i matches an accepted input at i - L; returns the outputs per input edge."""
    outs = {}
    for i, (ov, s, c, _) in enumerate(seen):
        j = i - L
        if ov:
            assert j >= 0 and sched[j][1] == 1, f"out_valid after edge {i} with no input at edge {j}"
            outs[j] = (s, c)
    return outs


@cocotb.test()
async def test_latency(dut):
    await start_clock(dut)
    sched = [(0, 0, 0)] * 4 + [(1, 0, 0)] * 3 + [(1, 1, 0x1234)] + [(1, 0, 0)] * 40
    seen = await run(dut, sched)
    e0 = 7
    cordic = [i - e0 for i, x in enumerate(seen) if x[3]]
    core = [i - e0 for i, x in enumerate(seen) if x[0]]
    dut._log.info(f"CORDIC m_valid after E0 + {cordic}; core out_valid after E0 + {core}")
    assert cordic == [25], cordic
    assert core == [32], core


@cocotb.test()
async def test_all_phases(dut):
    await start_clock(dut)
    rng = random.Random(1)
    phases = list(range(65536))
    sched = [(0, 0, 0)] * 4 + [(1, 0, 0)]                     # edge 4 is R; R+1 on accepted
    for p in phases:
        sched.append((1, 1, p))
        if rng.random() < 0.02:                               # a few gaps too
            sched.append((1, 0, rng.randrange(65536)))
    sched += [(1, 0, 0)] * 40
    seen = await run(dut, sched)
    outs = check_latency(sched, seen)
    ins = [(i, s[2]) for i, s in enumerate(sched) if s[1] and s[0] and i >= 5]
    assert len(outs) == len(ins) == 65536, (len(outs), len(ins))
    hs = [0, 0, 0, 0]
    hc = [0, 0, 0, 0]
    ms = mc = 0
    for i, p in ins:
        s, c = outs[i]
        rs, rc = ref(p)
        es, ec = abs(s - rs), abs(c - rc)
        assert -32767 <= s <= 32767 and -32767 <= c <= 32767, (p, s, c)
        assert es <= 2 and ec <= 2, (p, s, c, rs, rc)
        hs[min(es, 3)] += 1
        hc[min(ec, 3)] += 1
        ms, mc = max(ms, es), max(mc, ec)
        if p in (0, 0x4000, 0x8000, 0xC000):
            assert (s, c) == {0: (0, 32767), 0x4000: (32767, 0), 0x8000: (0, -32767), 0xC000: (-32767, 0)}[p], (p, s, c)
    dut._log.info(f"sin hist {hs} max {ms}; cos hist {hc} max {mc}")


@cocotb.test()
async def test_reset_flush(dut):
    await start_clock(dut)
    sched = [(0, 0, 0)] * 3 + [(1, 0, 0)] + [(1, 1, k) for k in range(20)]   # in flight
    sched += [(0, 1, 7)] * 3                                  # reset mid-flight, in_valid held 1
    sched += [(1, 1, 0x4000)]                                 # edge R: dropped
    sched += [(1, 1, 0x8000)]                                 # R+1: accepted
    sched += [(1, 0, 0)] * 40
    seen = await run(dut, sched)
    r = 3 + 1 + 20 + 3
    ov = [i for i, x in enumerate(seen) if x[0] and i >= 24]
    assert ov == [r + 1 + 32], (ov, r)
    assert seen[r + 33][1:3] == (0, -32767), seen[r + 33]
