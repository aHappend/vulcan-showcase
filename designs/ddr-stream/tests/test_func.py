"""FUNC: the three results (dot product, sum(A), elements consumed) in the DDR result block and mailbox words 0..2
equal the Python reference bit for bit, for lengths and placements of every kind (contract FUNC; spec §6-§8)."""

import cocotb

from dot_bench import (BOARDLIKE, FAST, NMAX, RANDOM, SLOW, Bench, rand_values, region, result_addr, run_case)

TOP = "ddr_dot_role"


@cocotb.test()
async def test_func__lengths(dut):
    """Lengths at and around a beat (64 elements) and a page (2048 elements), and random non-multiples, over the
    placements (same DIMM, different DIMMs, half-beat starts, page offsets, A == B)."""
    b = Bench(dut, 101)
    await b.start()
    lengths = [1, 2, 3, 63, 64, 65, 127, 129, 2047, 2048, 2049, 333, 4099, 10007, 4097, 6143]
    kinds = ["same", "diff", "half", "halfA", "offs", "eq"]
    for k, n in enumerate(lengths):
        job, info, what = await run_case(b, k, n, kinds[k % len(kinds)])
        b.check_results(job, info, what)


@cocotb.test()
async def test_func__values(dut):
    """Extremes: all -32768 (dot product past 32 bits), all 32767, mixes of -32768/32767/-1/0/1, A == B squares."""
    b = Bench(dut, 103)
    await b.start()
    cases = [(2048, "same", "min"), (4096, "diff", "min"), (3000, "half", "max"), (2049, "offs", "ext"),
             (1, "same", "min"), (5000, "eq", "min"), (777, "eq", "ext"), (65, "halfA", "ext")]
    for k, (n, kind, vk) in enumerate(cases):
        job, info, what = await run_case(b, k, n, kind, vk)
        b.check_results(job, info, what)


@cocotb.test()
async def test_func__half_beat(dut):
    """Half-beat starts (A, B or both at 64 mod 128), lengths around the half and the whole beat."""
    b = Bench(dut, 107, RANDOM, SLOW)
    await b.start()
    for k, n in enumerate([1, 31, 32, 33, 64, 96, 97, 2049, 2080]):
        job, info, what = await run_case(b, k, n, ("half", "halfA")[k % 2])
        b.check_results(job, info, what)


@cocotb.test()
async def test_func__top_of_ddr(dut):
    """A vector that ends exactly at 2^32 (A = 0xFFFFFFC0, N = 32; and a longer one), B elsewhere."""
    b = Bench(dut, 109)
    await b.start()
    for k, (a, n) in enumerate([(0xFFFF_FFC0, 32), (0x1_0000_0000 - 2 * 1184, 1184)]):
        bb = region(k) + 4096 + 64
        r = result_addr(b.rng, k)
        va, vb = rand_values(b.rng, n), rand_values(b.rng, n)
        what = f"top of DDR: A={a:#x} N={n} B={bb:#x}"
        job, info = await b.run_job(a, bb, n, r, va, vb, what)
        b.check_results(job, info, what)


@cocotb.test()
async def test_func__back_to_back(dut):
    """Jobs one right after another on board-like DIMMs, a new job started right after the done of the last."""
    b = Bench(dut, 113, BOARDLIKE, BOARDLIKE)
    await b.start()
    for k, n in enumerate([5000, 1, 129, 20000, 2048]):
        job, info, what = await run_case(b, k, n, ("same", "diff", "eq", "half", "offs")[k])
        b.check_results(job, info, what)


@cocotb.test()
async def test_func__max_n(dut):
    """N = 8,388,608 (the largest), A and B from DIMM A page starts, fast DIMMs."""
    b = Bench(dut, 127, FAST, FAST)
    await b.start()
    job, info, what = await run_case(b, 0, NMAX, "same")
    b.check_results(job, info, what)
