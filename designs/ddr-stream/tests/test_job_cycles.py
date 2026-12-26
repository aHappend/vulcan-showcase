"""JOB_CYCLES: at least the comp_clk cycles from the job's first read command accepted to its result write accepted,
at most the comp_clk edges after the shell edge that sampled the CONTROL.start write up to the shell edge that sampled
the first STATUS read showing done (spec §5; STATUS polled back to back). Each DIAG_* counter of the job is at most
its JOB_CYCLES (spec §2)."""

import cocotb

from dot_bench import BOARDLIKE, DIAG, FAST, RANDOM, SLOW, Bench, run_case

TOP = "ddr_dot_role"
METRICS = {}

MARGINS = []


async def jobs(b: Bench, cases, base: int = 0) -> None:
    for k, (n, kind) in enumerate(cases):
        job, info, what = await run_case(b, base + k, n, kind)
        b.check_job_cycles(job, info, what)
        jc = info["job_cycles"]
        for idx in DIAG:
            v = await b.reg_read(idx)
            assert v <= jc, f"{what}: DIAG register {idx} reads {v} > JOB_CYCLES {jc} of the same job"
        MARGINS.append(info["M"] - jc)
        b.dut._log.info(f"{what}: JOB_CYCLES {jc}, lower bound {info['lower']}, upper bound {info['M']}")


@cocotb.test()
async def test_job_cycles__short(dut):
    """Short jobs (1 element up to a few pages) on random DIMMs."""
    b = Bench(dut, 301)
    await b.start()
    await jobs(b, [(1, "same"), (2, "eq"), (65, "half"), (2049, "diff"), (777, "offs")])


@cocotb.test()
async def test_job_cycles__models(dut):
    """Fast, board-like and slow DIMMs, medium jobs."""
    b = Bench(dut, 303, FAST, FAST)
    await b.start()
    for i, (ca, cb) in enumerate([(FAST, FAST), (BOARDLIKE, BOARDLIKE), (SLOW, RANDOM)]):
        b.set_models(ca, cb)
        await jobs(b, [(30000, "same"), (4100, "halfA")], base=2 * i)


@cocotb.test()
async def test_job_cycles__long(dut):
    """A long job with one slow DIMM (N = 131,072)."""
    b = Bench(dut, 311, FAST, SLOW)
    await b.start()
    await jobs(b, [(131072, "diff")])
    METRICS["start_done_margin_min"] = min(MARGINS)
    METRICS["start_done_margin_max"] = max(MARGINS)
