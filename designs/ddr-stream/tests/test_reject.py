"""REJECT: a start is refused (STATUS.host_reject, no DDR read or write, no result, the last job's counters
unchanged) for N = 0 or > 8 Mi, an A, B or R not a multiple of 128, a vector or the result past the 4 GiB flat DDR,
while a host DMA runs or while a job is busy. REJECT_CAUSE is held to spec/architecture.md section 3's formula.
Through the ports of dotprod_role (tests/dotprod_bench.py)."""

from __future__ import annotations

import cocotb

from dotprod_bench import (BEAT, CONTROL, CTL_CLEAR, CTL_START, DIAGS, DDR_A_BEATS, DDR_B_BEATS, FLAT, JOB_CYCLES,
                           JOBS_DONE, JOBS_STARTED, M64, MAXN, REG_NAMES, REJECT_CAUSE, STARTS_REFUSED, STATUS,
                           ST_BUSY, ST_DMA_BUSY, ST_DONE, ST_ONLINE, ST_REJECT, Bench, make_job, nbeats,
                           reject_cause)

TOP = "dotprod_role"
METRICS: dict = {}

HELD = (JOB_CYCLES, DDR_A_BEATS, DDR_B_BEATS, JOBS_STARTED, JOBS_DONE) + DIAGS


async def snapshot(b: Bench) -> dict:
    s = {i: await b.read(i) for i in HELD}
    w = await b.read_words(4, 3)
    s.update({"mailbox word 4": w[0], "mailbox word 5": w[1], "mailbox word 6": w[2]})
    return s


async def refuse(b: Bench, A: int, B: int, N: int, R: int, what: str, *, busy: bool = False,
                 dma_busy: bool = False, quiet: int = 100) -> None:
    """One start the role must refuse: STATUS, REJECT_CAUSE, STARTS_REFUSED, everything else unchanged, no DDR
    read (the DDR model fails at once on a read, and on any write the test does not allow)."""
    want_cause = reject_cause(A, B, N, R, busy=busy, dma_busy=dma_busy)
    assert want_cause, f"bench: {what} is no refusal case"
    case = f"{what} (A {A:#x}, B {B:#x}, N {N:#x}, R {R:#x})"
    before = await snapshot(b)
    refused0 = await b.read(STARTS_REFUSED)
    await b.set_mailbox(A, B, N, R)
    status0 = await b.read(STATUS)
    assert bool(status0 & ST_BUSY) == busy and bool(status0 & ST_DMA_BUSY) == dma_busy, \
        f"{case}: STATUS {status0:#x} before the start (bench expected busy {busy}, dma_busy {dma_busy})"
    want_status = status0 | ST_REJECT
    b.ddr.mark()
    b.bus.submit("w", CONTROL, CTL_START)
    p = await b.bus.poll(STATUS, lambda v: v & ST_REJECT, 40)
    last = hex(p.responses[-1].value) if p.responses else None
    assert p.hit is not None, f"{case}: STATUS.host_reject not set within 40 cycles of the start (last STATUS " \
                              f"{last}, before the start {status0:#x})"
    for op in p.responses:
        assert op.value == (want_status if op is p.hit else status0), \
            f"{case}: STATUS {op.value:#x} after the refused start, expected {want_status:#x} (host_reject set, " \
            f"busy, done and dma_busy as they were: {status0:#x})"
    cause = await b.read(REJECT_CAUSE)
    assert cause == want_cause, f"{case}: REJECT_CAUSE {cause:#x}, expected {want_cause:#x} (spec section 3)"
    refused = await b.read(STARTS_REFUSED)
    assert refused == (refused0 + 1) & M64, f"{case}: STARTS_REFUSED {refused}, expected {refused0 + 1}"
    words = await b.read_words(0, 4)
    assert words == [A & M64, B & M64, N & M64, R & M64], \
        f"{case}: mailbox words 0..3 read {[hex(w) for w in words]} after the refusal, not as written"
    after = await snapshot(b)
    for k in before:
        name = REG_NAMES.get(k, k) if isinstance(k, int) else k
        assert after[k] == before[k], f"{case}: {name} changed by a refused start: {before[k]:#x} -> {after[k]:#x}"
    if quiet:
        await b.expect_quiet(quiet, f"{case}: after the refused start")
        if not busy and not dma_busy:
            st = await b.read(STATUS)
            assert st == want_status, f"{case}: STATUS {st:#x} {quiet} cycles after the refusal, expected " \
                                      f"{want_status:#x}"


@cocotb.test()
async def test_reject__params(dut):
    """Every parameter rule: N = 0 and > 8 Mi (bits above the 24 the command carries), A, B, R misaligned, a vector
    or the result past the 4 GiB top (one beat past included), addresses >= 2^32, combinations; refusals with done
    set and clear; then the accepted boundaries and the clearing of host_reject."""
    b = Bench(dut, 1101)
    await b.start()
    r = b.rng
    A0, B0, N0, R0 = 0x0010_0000, 0x0020_1000, 1000, 0x0030_0000
    top1 = FLAT - BEAT * nbeats(N0) + BEAT
    cases = [
        ("N = 0", A0, B0, 0, R0),
        ("N = 8 Mi + 1", A0, B0, MAXN + 1, R0),
        ("N = 2^24", A0, B0, 1 << 24, R0),
        ("N = 2^32 + 1", A0, B0, (1 << 32) + 1, R0),
        ("N = 2^63", A0, B0, 1 << 63, R0),
        ("N = all ones", A0, B0, M64, R0),
        ("A + 1", A0 + 1, B0, N0, R0),
        ("A + 8", A0 + 8, B0, N0, R0),
        ("A + 64", A0 + 64, B0, N0, R0),
        ("B + 64", A0, B0 + 64, N0, R0),
        ("B + 2", A0, B0 + 2, N0, R0),
        ("R + 8", A0, B0, N0, R0 + 8),
        ("R + 64", A0, B0, N0, R0 + 64),
        ("R + 1", A0, B0, N0, R0 + 1),
        ("A one beat past the 4 GiB top", top1, B0, N0, R0),
        ("B one beat past the 4 GiB top", A0, top1, N0, R0),
        ("A in the top beat, N = 65 (two beats)", FLAT - BEAT, B0, 65, R0),
        ("A = 0xFFFFFFC0, N = 1 (misaligned at the top)", 0xFFFF_FFC0, B0, 1, R0),
        ("N = 8 Mi, A one beat past the top", FLAT - BEAT * nbeats(MAXN) + BEAT, B0, MAXN, R0),
        ("N = 8 Mi, R = 2^32", A0, B0, MAXN, FLAT),
        ("R = 0xFFFFFFC0", A0, B0, N0, 0xFFFF_FFC0),
        ("A = 2^32 + 0x1000", (1 << 32) + 0x1000, B0, N0, R0),
        ("B = 2^40 + 0x2000", A0, (1 << 40) + 0x2000, N0, R0),
        ("R with bit 63", A0, B0, N0, (1 << 63) | 0x4000),
        ("N = 0, A = 2^32 (length bits gated on a valid N)", FLAT, B0, 0, R0),
        ("N = 0, A in the top beat", FLAT - BEAT, B0, 0, R0),
        ("N = 8 Mi + 5, A and B in the top beat", FLAT - BEAT, FLAT - BEAT, MAXN + 5, R0),
        ("N = 0, A, B, R misaligned", A0 + 1, B0 + 2, 0, R0 + 3),
        ("everything wrong", M64, (1 << 33) | 0x40, MAXN + 1, M64 - 7),
        ("random words", r.getrandbits(64), r.getrandbits(64), r.getrandbits(64), r.getrandbits(64)),
    ]
    njob = 0
    for i, (what, A, B, N, R) in enumerate(cases):
        if i % 5 == 0:
            n = r.choice([1, 37, 64, 200, 1500])
            job = make_job(r, f"before_{i}", 0x0100_0000 + njob * 0x0010_0000, 0x0180_0000 + njob * 0x0010_1000,
                           n, 0x01F0_0000 + njob * 0x1000)
            njob += 1
            await b.run_job(job)                       # done set, the counters this job's
        else:
            await b.write(CONTROL, CTL_CLEAR)
            st = await b.read(STATUS)
            assert st == ST_ONLINE, f"STATUS {st:#x} after CONTROL.clear, expected {ST_ONLINE:#x} (done and " \
                                    f"host_reject cleared)"
        await refuse(b, A, B, N, R, what)
    n = 2500
    job = make_job(r, "b_ends_at_top", 0x0500_0F80, FLAT - BEAT * nbeats(n), n, 0xFFFF_0000)
    await b.run_job(job, clear=False)                  # accepted: host_reject (set) cleared by the start
    st = await b.read(STATUS)
    assert st == ST_DONE | ST_ONLINE, f"STATUS {st:#x} after an accepted job that followed a refusal, expected " \
                                      f"{ST_DONE | ST_ONLINE:#x}"
    job = make_job(r, "a_ends_at_top_n64", FLAT - BEAT * nbeats(64), 0x0600_0000, 64, 0x0700_0000)
    await b.run_job(job)                               # A's one beat ends exactly at 4 GiB (N = 65 was refused)
    job = make_job(r, "r_top_beat", 0x0800_0000, 0x0900_1000, 300, FLAT - BEAT)
    await b.run_job(job)                               # R + 128 = 2^32 exactly
    started = await b.read(JOBS_STARTED)
    assert started == njob + 3, f"JOBS_STARTED {started}, expected {njob + 3}"


@cocotb.test()
async def test_reject__while_dma(dut):
    """A valid start while a 32 KiB host DMA runs is refused with cause bit 9 alone (N = 0 adds bit 0); the
    transfer lands exactly; no read, no result."""
    b = Bench(dut, 1202)
    await b.start()
    r = b.rng
    await b.run_job(make_job(r, "before", 0x0800_0000, 0x0900_0000, 700, 0x0A00_0000))
    await b.write(CONTROL, CTL_CLEAR)
    host, ddr, count = 0x40_0000, 0x0B00_0F80, 32 * 1024
    job = make_job(r, "during_dma", 0x0C00_0000, 0x0D00_1000, 900, 0x0E00_0000)
    for x, data in b.layout(job):
        b.put(x, data)                                 # the refused job's data and poisoned result beat
    await b.dma_start(host, ddr, count, see_busy=True)
    await refuse(b, job.A, job.B, job.N, job.R, "valid start while a DMA runs", dma_busy=True, quiet=60)
    await refuse(b, job.A, job.B, 0, job.R, "N = 0 while a DMA runs", dma_busy=True, quiet=0)
    st = await b.read(STATUS)
    assert st & ST_DMA_BUSY, f"STATUS {st:#x}: the DMA ended before the refusals were checked (bench too short)"
    await b.dma_finish(host, ddr, count)
    await b.expect_quiet(50, "after the DMA")
    b.compare("after the starts refused during the DMA")
    await b.run_job(job)                               # the same job, now accepted


@cocotb.test()
async def test_reject__while_busy(dut):
    """A start while a job is busy is refused with bit 8 alone (N = 0 adds bit 0); busy stays, the counters stay
    the last job's; the running job's result is right and at its own R, the refused R untouched."""
    b = Bench(dut, 1303, ddr_cfg={"p_valid": 0.25, "p_ready": 0.5})
    await b.start()
    r = b.rng
    await b.run_job(make_job(r, "first", 0x1000_0000, 0x1100_0000, 300, 0x1200_0000))
    long = make_job(r, "long", 0x1300_0000, 0x1400_1000, 60000, 0x1500_0000)
    other = make_job(r, "refused", 0x1600_0000, 0x1700_0000, 5000, 0x1800_0000)
    for x, data in b.layout(other):
        b.put(x, data)
    start = await b.begin_job(long)
    p = await b.bus.poll(STATUS, lambda v: v & ST_BUSY, 4)
    assert p.hit is not None and p.hit.value == ST_BUSY | ST_ONLINE, \
        f"STATUS {[hex(o.value) for o in p.responses]} after the accepted start, expected {ST_BUSY | ST_ONLINE:#x}"
    await refuse(b, other.A, other.B, other.N, other.R, "valid start while a job is busy", busy=True, quiet=40)
    await refuse(b, other.A, other.B, 0, other.R, "N = 0 while a job is busy", busy=True, quiet=0)
    st = await b.read(STATUS)
    assert st & ST_BUSY, f"STATUS {st:#x}: the job ended before the refusals were checked (bench too short)"
    await b.finish_job(long, start, reject_set=True)
    st = await b.read(STATUS)
    assert st == ST_DONE | ST_REJECT | ST_ONLINE, \
        f"STATUS {st:#x} after the job's done, expected {ST_DONE | ST_REJECT | ST_ONLINE:#x} (done; host_reject " \
        f"from the refusals during it)"
    started, done = await b.read(JOBS_STARTED), await b.read(JOBS_DONE)
    assert (started, done) == (2, 2), f"JOBS_STARTED {started}, JOBS_DONE {done}; expected 2 and 2"
    words = await b.read_words(0, 4)
    assert words == [other.A, other.B, 0, other.R], f"mailbox words 0..3 {[hex(w) for w in words]}, expected the " \
                                                    f"last written"
    c = await b.read(DDR_A_BEATS) + await b.read(DDR_B_BEATS)
    assert c == 2 * nbeats(long.N), f"the long job's beats {c}, expected {2 * nbeats(long.N)}"
