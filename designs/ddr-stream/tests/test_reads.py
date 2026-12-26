"""READS: each job reads only the beats of A[0..N-1] and B[0..N-1], each beat once per vector, one burst per 4 KiB page
with the page's beat count (spec §6), increasing addresses per vector and DIMM, writes only the 24 result bytes,
after its last read beat; DDR_A_BEATS / DDR_B_BEATS equal the read beats each DIMM returned in the job; reads in
flight on both DIMMs at once (fair models, >= 64 beats per DIMM); a long job with one slow and one fast DIMM fills
the fast DIMM's FIFOs to their 512 credits (a lower bound of what they hold, from the ports alone); and no
(vector, DIMM) ever has more than its 512 credits outstanding (spec §7; an upper bound from the ports, every job
whose A and B differ)."""

import cocotb

from dot_bench import (BOARDLIKE, FAST, RANDOM, SLOW, Bench, rand_values, region, result_addr, run_case)

TOP = "ddr_dot_role"
METRICS = {}


@cocotb.test()
async def test_reads__placements(dut):
    """Every kind of placement and length, the page criterion exact."""
    b = Bench(dut, 201)
    await b.start()
    lengths = [1, 2, 3, 63, 64, 65, 127, 129, 2047, 2048, 2049, 4096, 9001, 33, 6000, 4160]
    kinds = ["same", "diff", "half", "halfA", "offs", "eq"]
    for k, n in enumerate(lengths):
        job, info, what = await run_case(b, k, n, kinds[k % len(kinds)])
        b.check_reads(job, info, what)


@cocotb.test()
async def test_reads__page_edges(dut):
    """Vectors that start on the last beat of a page, end on the first beat of a page, or fill pages exactly."""
    b = Bench(dut, 203, FAST, RANDOM)
    await b.start()
    cases = [(4096 - 128, 128), (4096 - 128, 64), (4096 - 64, 32), (4096 - 64, 33), (0, 2048), (0, 2049),
             (4096 - 128, 2048 + 64), (64, 2048), (8192 - 128, 4096 + 64)]
    for k, (off, n) in enumerate(cases):
        a = region(k) + off
        bb = region(k) + 0x0100_0000 + ((off + 4096 * (k % 2)) if k % 3 else 128 * k)
        r = result_addr(b.rng, k)
        what = f"page edge case {k}: A={a:#x} B={bb:#x} N={n}"
        job, info = await b.run_job(a, bb, n, r, rand_values(b.rng, n), rand_values(b.rng, n), what)
        b.check_reads(job, info, what)


@cocotb.test()
async def test_reads__board_like(dut):
    """Board-like DIMMs (latency 100..200, 0.667 beats a cycle): the large-case placement and others."""
    b = Bench(dut, 205, BOARDLIKE, BOARDLIKE)
    await b.start()
    for k, (n, kind) in enumerate([(40000, "same"), (40000, "diff"), (12345, "eq"), (5555, "half")]):
        job, info, what = await run_case(b, k, n, kind)
        b.check_reads(job, info, what)


@cocotb.test()
async def test_reads__fifo_fill(dut):
    """N = 131,072 (1024 beats of each vector on each DIMM): one DIMM fast, the other at 0.1 beats a cycle. The
    buffer of each vector on the fast DIMM must reach 512 beats (wrapping its pointers): a lower bound from the ports
    (returned beats of the vector on that DIMM less those the datapath can have taken, at most the beats of the
    element pairs both vectors have returned in order)."""
    fills = []
    b = Bench(dut, 207, FAST, SLOW)
    await b.start()
    for case, (ca, cb, fast) in enumerate([(FAST, SLOW, 0), (SLOW, FAST, 1)]):
        b.set_models(ca, cb)
        for k, kind in enumerate(("same", "diff")):
            job, info, what = await run_case(b, 2 * case + k, 131072, kind, what=f"fifo fill (fast DIMM "
                                             f"{'AB'[fast]}) {kind}")
            b.check_reads(job, info, what)
            b.check_results(job, info, what)
            got = [job.fifo_bound[v][fast] for v in (0, 1)]
            fills += got
            assert min(got) >= 512, \
                f"{what}: the buffers of A and B on the fast DIMM {'AB'[fast]} held at least {got} beats at most; " \
                f"the stimulus must fill each to its 512 credits (spec §7)"
    METRICS["fifo_fill_beats"] = min(fills)


@cocotb.test()
async def test_reads__credit_limit(dut):
    """spec §7: each (vector, DIMM) FIFO has 512 credits. A vector that starts on the last beat of a page of DIMM d
    and then holds 16 full pages and a last page of one beat on d (N = 67,649..67,712, 1,058 beats); the other
    DIMM accepts its reads but returns nothing for 6,000 cycles, so the datapath stops after the vector's first
    beat. Throughout, the beats of the vector's accepted reads on d, less those the datapath can have taken (its
    beats on d inside its returned prefix), must stay <= 512 (checked at every accepted command, in check_reads)."""
    hold = {"p_ready": 1.0, "max_low": 0, "lat": (6000, 6000), "p_data": 1.0, "max_gap": 0}
    b = Bench(dut, 213, FAST, FAST)
    await b.start()
    peak = 0
    cases = [(0, 0, 0, 67680), (1, 1, 1, 67649), (2, 0, 1, 67712)]   # (k, DIMM of A's first beat, of B's, N)
    for k, da, db, n in cases:
        d_fast = da
        b.set_models(FAST if d_fast == 0 else hold, hold if d_fast == 0 else FAST)
        a = region(k) + 4096 * da + 0xF80
        bb = region(k) + 0x0100_0000 + 4096 * db + 0xF80
        r = result_addr(b.rng, k)
        what = f"credit limit case {k}: A={a:#x} B={bb:#x} N={n}, DIMM {'AB'[d_fast]} fast, the other returning " \
               f"after 6000 cycles"
        job, info = await b.run_job(a, bb, n, r, rand_values(b.rng, n), rand_values(b.rng, n), what)
        b.check_reads(job, info, what, fair=False)
        b.check_results(job, info, what)
        peak = max(peak, max(job.credit_max[v][d_fast] for v in (0, 1)))
    METRICS["credit_outstanding_max"] = peak


@cocotb.test()
async def test_reads__stall_one_dimm(dut):
    """An extreme model: DIMM B holds amm_b_ready low for the first 6000 cycles of each job (the in-flight rule is
    not checked here, the others are)."""
    b = Bench(dut, 211, FAST, RANDOM)
    await b.start()
    for k, (n, kind) in enumerate([(20000, "same"), (3000, "diff")]):
        b.dimms[1].hold_off_until = b.comp_cyc + 6000
        job, info, what = await run_case(b, k, n, kind, what=f"DIMM B stalled: N={n} {kind}")
        b.check_reads(job, info, what, fair=False)
        b.check_results(job, info, what)
