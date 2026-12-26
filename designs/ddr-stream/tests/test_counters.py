"""COUNTERS: after each job JOB_CYCLES holds the comp_clk cycles from the accepted start to done, no fewer than M - 16
(M: comp_clk edges from the shell edge sampling the start write to the one sampling the first STATUS read with done,
STATUS read every shell_clk cycle; spec section 7), its ends the start edge and the result write's acceptance at the
DIMM port (spec sections 4, 7); DDR_A_BEATS and DDR_B_BEATS exactly the beats of both vectors on each DIMM (flat
address bit 12), together 2 x ceil(N/64); all held from done until the next accepted start (and through the next
job until its done, spec section 6). Through the ports of dotprod_role (tests/dotprod_bench.py)."""

from __future__ import annotations

import cocotb

from dotprod_bench import (CONTROL, CTL_CLEAR, CTL_START, DIAGS, HEAVY_DDR, JOB_CYCLES, REG_NAMES, ST_BUSY,
                           ST_REJECT, STAGE_ADDR, STAGE_DATA, STATUS, Bench, make_job)

TOP = "dotprod_role"
METRICS: dict = {}


def held_view(c: dict) -> dict:
    return {k: v for k, v in c.items() if k not in ("m", "s_lat", "done_lat")}


async def expect_held(b: Bench, want: dict, what: str) -> None:
    got = await b.counters()
    for k, v in want.items():
        name = REG_NAMES.get(k, k) if isinstance(k, int) else f"mailbox word {k[1:]}"
        assert got[k] == v, f"{what}: {name} reads {got[k]:#x}, held value {v:#x}"


@cocotb.test()
async def test_counters__ends(dut):
    """JOB_CYCLES against M and the done edge, and exact beat counts, for N = 1, 64, 65 across a page, 2049 on
    the same DIMM, 5000 on opposite DIMMs."""
    b = Bench(dut, 2101)
    await b.start()
    r = b.rng
    jobs = [
        make_job(r, "n1", 0x0100_0000, 0x0200_0000, 1, 0x0300_0000),
        make_job(r, "n64_opp", 0x0400_0000, 0x0500_1000, 64, 0x0600_1000),
        make_job(r, "n65_cross", 0x0700_0F80, 0x0800_1F80, 65, 0x0900_0000),
        make_job(r, "n2049_same", 0x0A00_0000, 0x0B00_0000, 2049, 0x0C00_0000),
        make_job(r, "n5000_opp", 0x0D00_1000, 0x0E00_0000, 5000, 0x0F00_1000),
    ]
    gaps = []
    for job in jobs:
        run = await b.run_job(job)
        c = await b.check_counters(run)
        gaps.append(c["m"] - c[JOB_CYCLES])
    METRICS["m_minus_job_cycles_max"] = max(gaps)


@cocotb.test()
async def test_counters__backpressure(dut):
    """Heavy back-pressure (ready 30%, data 40%, latency 50..300, stalls): the ends and the beats still exact; the
    diagnostics (registers 24..29) each <= JOB_CYCLES and not all 0."""
    b = Bench(dut, 2202, ddr_cfg=HEAVY_DDR)
    await b.start()
    r = b.rng
    jobs = [
        make_job(r, "bp_n1", 0x1000_0000, 0x1100_1000, 1, 0x1200_0000),
        make_job(r, "bp_n3000_same", 0x1300_0000, 0x1400_0000, 3000, 0x1500_0000),
        make_job(r, "bp_n4500_opp", 0x1600_1000, 0x1700_0000, 4500, 0x1800_0000),
    ]
    for job in jobs:
        run = await b.run_job(job, limit=20000 + 300 * (job.N // 64 + 1))
        c = await b.check_counters(run)
        if job.N >= 3000:
            assert sum(c[i] for i in DIAGS) > 0, f"{job}: every diagnostic register (24..29) reads 0 on a job " \
                                                 f"under heavy back-pressure"


@cocotb.test()
async def test_counters__held(dut):
    """The counters (and mailbox words 4..6, the diagnostics) hold from done: over time, through a refused start,
    CONTROL.clear, mailbox writes and a host DMA; through the next accepted job while it is busy; then that job's."""
    b = Bench(dut, 2303)
    await b.start()
    r = b.rng
    run = await b.run_job(make_job(r, "first", 0x2000_0F80, 0x2100_0000, 2049, 0x2200_0000))
    c1 = held_view(await b.check_counters(run))
    await b.shell_cycles(300)
    await expect_held(b, c1, "300 cycles after done")
    await b.set_mailbox(0x2300_0000, 0x2400_0000, 0, 0x2500_0000)
    b.bus.submit("w", CONTROL, CTL_START)
    p = await b.bus.poll(STATUS, lambda v: v & ST_REJECT, 40)
    assert p.hit is not None, "a start with N = 0 was not refused within 40 cycles"
    await expect_held(b, c1, "after a refused start")
    await b.write(CONTROL, CTL_CLEAR)
    await expect_held(b, c1, "after CONTROL.clear")
    await b.write(STAGE_ADDR, 0)
    for _ in range(4):
        await b.write(STAGE_DATA, r.getrandbits(64))
    await expect_held(b, c1, "after mailbox writes")
    await b.dma(0x10_0000, 0x2600_0000, 16 * 1024)
    await expect_held(b, c1, "after a 16 KiB host DMA")
    await b.shell_cycles(2000)
    await expect_held(b, c1, "2300 cycles after done")

    second = make_job(r, "second", 0x2700_0000, 0x2800_1000, 30000, 0x2900_0000)
    start = await b.begin_job(second)
    p = await b.bus.poll(STATUS, lambda v: v & ST_BUSY, 4)
    assert p.hit is not None, "STATUS.busy not read 1 after an accepted start"
    await expect_held(b, c1, "while the next job is busy (spec section 6: held until its done)")
    st = await b.read(STATUS)
    assert st & ST_BUSY, f"STATUS {st:#x}: the second job ended before its counters were read (bench too short)"
    run2 = await b.finish_job(second, start)
    c2 = held_view(await b.check_counters(run2, check_m=False))   # its poll began late: M is not the contract's
    await b.shell_cycles(500)
    await expect_held(b, c2, "500 cycles after the second job's done")
    run3 = await b.run_job(make_job(r, "third", 0x2A00_1000, 0x2B00_1000, 1, 0x2C00_0000), control=CTL_START)
    await b.check_counters(run3)
