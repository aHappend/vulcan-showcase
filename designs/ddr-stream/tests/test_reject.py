"""REJECT: a start with bad parameters (N = 0 or > 8,388,608, an address not a multiple of 64, a vector or the result
block past 4 GiB), while busy, while an upload runs, or with the DDR offline is refused: STATUS.host_reject, the
cause bits of spec §4 in REJECT_CAUSE, STARTS_REJECTED + 1, no DDR command; a job running meanwhile completes exactly.
The DDR model fails the test on any command no accepted job explains."""

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge

from dot_bench import (CONTROL, FAST, FLAT, JOBS_DONE, NMAX, RANDOM, REJECT_CAUSE, SLOW, STARTS_REJECTED,
                       ST_BUSY, ST_DONE, ST_DMA_BUSY, ST_HREJ, ST_ONLINE, STATUS, Bench, rand_values, reject_cause,
                       region, result_addr, run_case)

TOP = "ddr_dot_role"

GOOD = (0x1000_0000, 0x1100_1000, 1000, 0x1200_0040)


async def refused(b: Bench, a: int, bb: int, n: int, r: int, what: str, busy=False, dma_busy=False, online=True,
                  control: int = 1, status_before: int | None = None) -> None:
    want = reject_cause(a, bb, n, r, busy, dma_busy, online)
    assert want, f"{what}: the bench's case is not a refused one"
    sr0 = await b.reg_read(STARTS_REJECTED)
    jd0 = await b.reg_read(JOBS_DONE)
    await b.write_params(a, bb, n, r)
    await b.reg_write(CONTROL, control)
    st = await b.reg_read(STATUS)
    assert st & ST_HREJ, f"{what}: STATUS {st:#x} right after the start: host_reject not set (cause {want:#x})"
    if not busy:
        assert st & ST_BUSY == 0, f"{what}: STATUS {st:#x}: busy after a refused start"
    if status_before is not None:
        assert st & ST_DONE == status_before & ST_DONE, \
            f"{what}: STATUS {st:#x}: done changed by a refused start (was {status_before:#x})"
    cause = await b.reg_read(REJECT_CAUSE)
    assert cause == want, f"{what}: REJECT_CAUSE {cause:#x}, expected {want:#x} (spec §4) for A={a:#x} B={bb:#x} " \
                          f"N={n:#x} R={r:#x}"
    sr1 = await b.reg_read(STARTS_REJECTED)
    assert sr1 == sr0 + 1, f"{what}: STARTS_REJECTED {sr0} -> {sr1}, expected + 1"
    if not busy:
        await b.comp_cycles(400)            # the DDR model fails the test on any command meanwhile
        st = await b.reg_read(STATUS)
        assert st & (ST_BUSY | ST_HREJ) == ST_HREJ, f"{what}: STATUS {st:#x} 400 comp cycles after the refused start"
        jd1 = await b.reg_read(JOBS_DONE)
        assert jd1 == jd0, f"{what}: JOBS_DONE {jd0} -> {jd1} after a refused start"


@cocotb.test()
async def test_reject__params(dut):
    """Every parameter rule of spec §4 alone, at its boundary, and several at once; each refused start leaves no DDR
    access; the accepted boundaries (A + 2N = 2^32, R = 2^32 - 64, N = 8,388,608 checked as legal) are accepted."""
    b = Bench(dut, 501)
    await b.start()
    a0, b0, n0, r0 = GOOD
    cases = [
        (a0, b0, 0, r0, "N = 0"),
        (a0, b0, NMAX + 1, r0, "N = 8,388,609"),
        (a0, b0, 1 << 63, r0, "N = 2^63"),
        (a0, b0, (1 << 24) + 5, r0, "N = 2^24 + 5 (low 24 bits legal)"),
        (a0 + 32, b0, n0, r0, "A mod 64 = 32"),
        (a0 + 2, b0, n0, r0, "A mod 64 = 2"),
        (a0, b0 + 0x10, n0, r0, "B mod 64 = 16"),
        (a0, b0, n0, r0 + 8, "R mod 64 = 8"),
        (0xFFFF_FFC0, b0, 33, r0, "A + 2N = 2^32 + 2"),
        (FLAT + 0x40, b0, 1, r0, "A = 2^32 + 0x40 (low 32 bits legal)"),
        (a0, FLAT - 2 * 1000 + 64, 1000, r0, "B + 2N = 2^32 + 64"),
        (a0, (1 << 40) | b0, n0, r0, "B >= 2^32"),
        (a0, b0, n0, FLAT, "R = 2^32"),
        (a0, b0, n0, (1 << 33) | r0, "R >= 2^32 (low 32 bits legal)"),
        (a0, b0, 0, FLAT, "N = 0 and R = 2^32"),
        (FLAT + 2, b0 + 1, 0, r0 + 4, "N = 0, A, B, R misaligned, A >= 2^32"),
        (FLAT - 64, FLAT - 64, NMAX + 1, r0, "N too big: A, B near the top (range bits not judged)"),
        (0xFFFF_0000, 0x0, NMAX, r0, "N = max, A + 2N past 2^32"),
    ]
    for k, (a, bb, n, r, what) in enumerate(cases):
        await refused(b, a, bb, n, r, f"refused case {k} ({what})")
        if k % 3 == 2:
            await b.reg_write(CONTROL, 2)
            st = await b.reg_read(STATUS)
            assert st & (ST_HREJ | ST_DONE | ST_BUSY) == 0, f"STATUS {st:#x} after CONTROL.clear"
    # clear + start in one write, refused: host_reject set again after the clear
    await refused(b, a0, b0, 0, r0, "clear+start with N = 0", control=3)
    # accepted boundaries, exact results
    for k, (a, bb, n, r) in enumerate([(0xFFFF_FFC0, 0x1300_0040, 32, 0xFFFF_FF00 - 0x100),
                                       (0x1400_0000, 0x1500_0040, 2048, FLAT - 64)]):
        va, vb = rand_values(b.rng, n), rand_values(b.rng, n)
        what = f"accepted boundary {k}: A={a:#x} B={bb:#x} N={n} R={r:#x}"
        job, info = await b.run_job(a, bb, n, r, va, vb, what)
        b.check_results(job, info, what)
        st = info["status"]
        assert st & ST_HREJ == 0, f"{what}: STATUS {st:#x}: host_reject after an accepted start"
        cause = await b.reg_read(REJECT_CAUSE)
        assert cause == 0, f"{what}: REJECT_CAUSE {cause:#x} after an accepted start, expected 0"
    await refused(b, a0, b0, n0, r0 + 0x20, "refused after done", status_before=ST_DONE)


@cocotb.test()
async def test_reject__busy(dut):
    """A start while a job runs (other, legal parameters) is refused with BUSY; the job completes exactly with its own
    parameters; done and host_reject then both read 1."""
    b = Bench(dut, 503, RANDOM, SLOW)
    await b.start()
    n = 20000
    a, bb, r = region(0), region(0) + 0x0100_1000, result_addr(b.rng, 0)
    va, vb = rand_values(b.rng, n), rand_values(b.rng, n)
    job = b.prepare(a, bb, n, r, va, vb)
    await b.write_params(a, bb, n, r)
    t_s = await b.start_job(job)
    st = await b.reg_read(STATUS)
    assert st & ST_BUSY, f"STATUS {st:#x} after an accepted start"
    # other legal parameters, then a start
    await refused(b, region(1), region(1) + 64, 999, result_addr(b.rng, 1), "start while busy", busy=True)
    st = await b.reg_read(STATUS)
    assert st & (ST_BUSY | ST_HREJ) == ST_BUSY | ST_HREJ, f"STATUS {st:#x}: expected busy and host_reject"
    info = await b.finish_job(job, t_s, "the job a busy start did not disturb")
    b.check_results(job, info, "the job a busy start did not disturb")
    assert job.n_outside == 0, f"{job.n_outside} beats read outside the running job's vectors after a refused " \
                               f"busy start (first rule violation: {job.violations[:1]})"
    assert info["status"] & (ST_DONE | ST_HREJ) == ST_DONE | ST_HREJ, \
        f"STATUS {info['status']:#x} at done: expected done and host_reject both set"


@cocotb.test()
async def test_reject__start_barrage(dut):
    """CONTROL.start written every shell cycle from a job's start through its done: each start whose edge saw busy
    (the role_status port's value before the edge, spec §1/§4) is refused, the done edge itself included; the first
    after done is accepted and runs the next job (parameters written while the first ran) exactly."""
    b = Bench(dut, 505, FAST, FAST)
    await b.start()
    dut = b.dut
    n1 = 20000
    a1, b1, r1 = region(0) + 64, region(0) + 0x0100_0000, result_addr(b.rng, 0)
    job1 = b.prepare(a1, b1, n1, r1, rand_values(b.rng, n1), rand_values(b.rng, n1))
    n2 = 3001
    a2, b2, r2 = region(1), region(1) + 0x0100_1040, result_addr(b.rng, 1)
    job2 = b.prepare(a2, b2, n2, r2, rand_values(b.rng, n2), rand_values(b.rng, n2))
    await b.write_params(a1, b1, n1, r1)
    sr0 = await b.reg_read(STARTS_REJECTED)
    t_s1 = await b.start_job(job1)
    await b.write_params(a2, b2, n2, r2)       # the snapshot of job 1 was taken at its start
    b.jobs.append(job2)
    job2.res_before = bytes(b.mem[(job2.res_dimm, job2.res_addr)])
    # the barrage: drive start every cycle; sample role_status before each edge
    pre_busy = []
    dut.reg_write.value = 1
    dut.reg_addr.value = CONTROL
    dut.reg_wdata.value = 1
    accepted_at = None
    t_s2 = None
    for cyc in range(20000):
        await ReadOnly()
        busy_before = int(dut.role_status.value) & ST_BUSY
        await RisingEdge(dut.shell_clk)
        if not busy_before:
            accepted_at = cyc
            t_s2 = b.comp_cyc
            break
        pre_busy.append(cyc)
    dut.reg_write.value = 0
    b._t_edge = -1
    assert accepted_at is not None, "busy never fell within 20000 shell cycles of start writes"
    assert job1.write_cyc is not None, "busy fell before job 1's result write"
    sr1 = await b.reg_read(STARTS_REJECTED)
    assert sr1 - sr0 == len(pre_busy), \
        f"STARTS_REJECTED rose by {sr1 - sr0} over {len(pre_busy) + 1} start writes, {len(pre_busy)} of them on " \
        f"edges where busy was 1 (refused), the last one after done (accepted)"
    st = await b.reg_read(STATUS)
    assert st & (ST_BUSY | ST_HREJ | ST_DONE) == ST_BUSY or job2.write_cyc is not None, \
        f"STATUS {st:#x} right after the accepted start of job 2: expected busy, no done, no host_reject"
    info2 = await b.finish_job(job2, t_s2, "job 2 (accepted after the barrage)")
    b.check_results(job2, info2, "job 2 (accepted after the barrage)")
    # job 1's result block is in DDR too (its mailbox was overwritten by job 2)
    blk = b.mem_read_flat(r1, 24)
    got = [int.from_bytes(blk[8 * k:8 * k + 8], "little") for k in range(3)]
    assert got == list(job1.want), f"job 1's result block {got}, expected {list(job1.want)}"


@cocotb.test()
async def test_reject__dma_busy_and_offline(dut):
    """A start while an upload runs is refused (bit 9) and reads nothing; a start with the DDR offline (comp_reset
    held, no job) is refused (bit 10); after each, a job runs exactly."""
    b = Bench(dut, 507)
    await b.start()
    data = bytes(b.rng.randint(1, 255) for _ in range(32768))
    host, ddr = 0x20_0000, 0x5000_0000
    b.host_load(host, data)
    await b.upload_start(host, ddr, len(data))
    a0, b0, n0, r0 = GOOD
    st = await b.reg_read(STATUS)
    assert st & ST_DMA_BUSY, f"STATUS {st:#x} right after an upload's start: dma_busy not set"
    await b.write_params(a0, b0, n0, r0)
    sr0 = await b.reg_read(STARTS_REJECTED)
    await b.reg_write(CONTROL, 1)
    st = await b.reg_read(STATUS)
    cause = await b.reg_read(REJECT_CAUSE)
    sr1 = await b.reg_read(STARTS_REJECTED)
    assert st & ST_DMA_BUSY, f"STATUS {st:#x}: the upload had ended before the test's start; enlarge it"
    assert st & (ST_HREJ | ST_BUSY) == ST_HREJ, f"STATUS {st:#x} after a start during an upload: expected " \
                                                f"host_reject, not busy"
    assert cause == 1 << 9, f"REJECT_CAUSE {cause:#x} for a start during an upload, expected {1 << 9:#x}"
    assert sr1 == sr0 + 1, f"STARTS_REJECTED {sr0} -> {sr1}"
    await b.upload_finish(ddr, data, "the upload a refused start did not disturb")
    job, info, what = await run_case(b, 3, 4100, "diff", what="after the upload")
    b.check_results(job, info, what)
    # DDR offline
    await b.reg_write(CONTROL, 2)
    await b.comp_cycles(4)
    dut.comp_reset.value = 1
    await b.wait_status(ST_ONLINE, 0, 300, "ddr_online falling with comp_reset held")
    await refused(b, a0, b0, n0, r0, "start with the DDR offline", online=False)
    dut.comp_reset.value = 0
    await b.wait_status(ST_ONLINE, ST_ONLINE, 300, "ddr_online after comp_reset released")
    job, info, what = await run_case(b, 4, 2049, "half", what="after the DDR came back")
    b.check_results(job, info, what)
