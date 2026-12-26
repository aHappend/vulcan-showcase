"""HOST_ABI: the host ABI v2 as spec §2-§3 places it: MAGIC (the role's id, as its role_id port drives it),
ABI_VERSION 2, the STATUS bits (busy, done, dma_busy, host_reject, ddr_online) as the ABI means them, CONTROL.clear,
JOB_CYCLES and the beat counts held until the next accepted start (spec: updated only at done), the mailbox
(STAGE_ADDR / STAGE_DATA), and the DMA_* loader writing the host's data into DDR (every job here reads data the
loader uploaded)."""

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge

from dot_bench import (A_ADDR, ABI_VERSION, B_ADDR, CONTROL, DDR_A_BEATS, DDR_B_BEATS, DMA_BYTE_COUNT,
                       DMA_COMPLETED, DMA_CONTROL, DMA_DDR_ADDR, DMA_DONE, DMA_HOST_ADDR, DMA_REFUSED, DMA_STATUS, FAST, JOB_CYCLES, JOBS_DONE, M64, MAGIC, N_REG, R_ADDR, RANDOM,
                       REJECT_CAUSE, SLOW, ST_BUSY, ST_DMA_BUSY, ST_DONE, ST_HREJ, ST_ONLINE, STAGE_ADDR,
                       STAGE_DATA, STATUS, Bench, rand_values, vec_beats)

TOP = "ddr_dot_role"


async def uploaded_job(b: Bench, a: int, bb: int, n: int, r: int, host: int, what: str, eq: bool = False):
    """Build the vectors' beats and the poisoned result beat in a scratch image, upload each region through the
    loader (DMA_*), check DDR holds them, and return the prepared job (not yet started)."""
    va = rand_values(b.rng, n)
    vb = None if eq else rand_values(b.rng, n)
    scratch = Bench.__new__(Bench)
    scratch.mem, scratch.rng = {}, b.rng
    Bench.prepare(scratch, a, bb, n, r, va, vb)
    regions = []
    for x in ([a] if eq else [a, bb]):
        bf, bl = vec_beats(x, n)
        regions.append((bf * 128, (bl - bf + 1) * 128))
    regions.append((r - r % 128, 128))
    for k, (x, cnt) in enumerate(regions):
        data = Bench.mem_read_flat(scratch, x, cnt)
        await b.upload(host + 0x10_0000 * k, x, data, f"{what}: upload {k} of {cnt} bytes to {x:#x}")
    return b.prepare(a, bb, n, r, va, vb)   # memory already holds these bytes: prepare() only builds the Job


async def check_status(b: Bench, want: int, what: str, mask: int = 0x1F) -> int:
    st = await b.reg_read(STATUS)
    assert st & mask == want & mask, f"{what}: STATUS {st:#x}, expected {want:#x} (bits busy 0x1 done 0x2 " \
                                     f"dma_busy 0x4 host_reject 0x8 ddr_online 0x10; compared {mask:#x})"
    assert st >> 5 == 0, f"{what}: STATUS {st:#x} has bits above bit 4"
    return st


async def held(b: Bench, want: dict, what: str) -> None:
    for idx, v in want.items():
        got = await b.reg_read(idx)
        assert got == v, f"{what}: register {idx} reads {got:#x}, expected {v:#x} (held from the last done)"


async def snapshot(b: Bench) -> dict:
    out = {idx: await b.reg_read(idx) for idx in (JOB_CYCLES, DDR_A_BEATS, DDR_B_BEATS)}
    await b.reg_write(STAGE_ADDR, 0)
    for w in range(3):
        out[("mbx", w)] = await b.reg_read(STAGE_DATA)
    return out


async def held_all(b: Bench, want: dict, what: str) -> None:
    await held(b, {k: v for k, v in want.items() if isinstance(k, int)}, what)
    await b.reg_write(STAGE_ADDR, 0)
    for w in range(3):
        got = await b.reg_read(STAGE_DATA)
        assert got == want[("mbx", w)], f"{what}: mailbox word {w} reads {got:#x}, expected {want[('mbx', w)]:#x} " \
                                        f"(held from the last done)"


@cocotb.test()
async def test_host_abi__registers(dut):
    """Reset values, MAGIC == role_id, ABI_VERSION 2, the parameter registers' 64-bit read-back, STAGE_ADDR, then
    an uploaded job and its results through the mailbox."""
    b = Bench(dut, 401)
    await b.start()
    rid = int(dut.role_id.value)
    magic = await b.reg_read(MAGIC)
    assert magic == rid and rid != 0, f"MAGIC {magic:#x}, the role_id port {rid:#x}: MAGIC reads the role's id"
    assert magic == 0xD071_2026, f"MAGIC {magic:#x}, spec §2's default ROLE_ID is 0xD0712026"
    v = await b.reg_read(ABI_VERSION)
    assert v == 2, f"ABI_VERSION {v}, expected 2"
    await check_status(b, ST_ONLINE, "after reset")
    for idx in (JOB_CYCLES, DDR_A_BEATS, DDR_B_BEATS, CONTROL, A_ADDR, B_ADDR, N_REG, R_ADDR, REJECT_CAUSE, JOBS_DONE,
                STAGE_ADDR, 6, 8, 31, 39, 100, 0x1000):
        got = await b.reg_read(idx)
        assert got == 0, f"after reset register {idx} reads {got:#x}, expected 0"
    st = int(dut.role_status.value)
    assert st == ST_ONLINE, f"role_status port {st:#x} after reset, expected STATUS's low bits {ST_ONLINE:#x}"
    pats = {A_ADDR: 0xDEAD_BEEF_0123_4567, B_ADDR: 0x8000_0000_0000_0040, N_REG: M64, R_ADDR: 0x1_0000_00C0}
    for idx, p in pats.items():
        await b.reg_write(idx, p)
    for idx, p in pats.items():
        got = await b.reg_read(idx)
        assert got == p, f"register {idx} reads {got:#x} after writing {p:#x} (64-bit read-back)"
    await b.reg_write(MAGIC, 0x1234)
    await b.reg_write(ABI_VERSION, 7)
    assert await b.reg_read(MAGIC) == magic and await b.reg_read(ABI_VERSION) == 2, "a write changed MAGIC/ABI_VERSION"
    await b.reg_write(STAGE_ADDR, 5)
    got = await b.reg_read(STAGE_ADDR)
    assert got == 5, f"STAGE_ADDR reads {got} after writing 5"
    # an uploaded job
    n, a, bb, r = 3000, 0x2000_0040, 0x2100_1000, 0x2200_0040
    job = await uploaded_job(b, a, bb, n, r, 0x8000_0000, "registers")
    await b.write_params(a, bb, n, r)
    t_s = await b.start_job(job)
    info = await b.finish_job(job, t_s, "uploaded job")
    b.check_results(job, info, "uploaded job")
    # the mailbox by word: STAGE_ADDR selects, each STAGE_DATA read moves it on, words >= 3 read 0
    await b.reg_write(STAGE_ADDR, 1)
    w1 = await b.reg_read(STAGE_DATA)
    assert w1 == job.want[1], f"STAGE_ADDR 1: STAGE_DATA {w1:#x}, expected sum(A) {job.want[1]:#x}"
    sa = await b.reg_read(STAGE_ADDR)
    assert sa == 2, f"STAGE_ADDR reads {sa} after one STAGE_DATA read from 1, expected 2"
    w2 = await b.reg_read(STAGE_DATA)
    assert w2 == job.want[2], f"STAGE_DATA word 2 {w2}, expected {job.want[2]}"
    w3 = await b.reg_read(STAGE_DATA)
    assert w3 == 0, f"mailbox word 3 reads {w3:#x}, expected 0"
    jd = await b.reg_read(JOBS_DONE)
    assert jd == 1, f"JOBS_DONE {jd} after one job"
    st = int(dut.role_status.value)
    stat = await b.reg_read(STATUS)
    assert st == stat & 0x1F, f"role_status port {st:#x}, STATUS {stat:#x}"


@cocotb.test()
async def test_host_abi__status_and_hold(dut):
    """busy/done/host_reject through two jobs, a refused start, CONTROL.clear and clear+start; JOB_CYCLES, the beat
    counts and the mailbox held from each done until the next done (also through the next accepted start)."""
    b = Bench(dut, 403, RANDOM, SLOW)
    await b.start()
    await check_status(b, ST_ONLINE, "after reset")
    n1, a1, b1, r1 = 9000, 0x3000_0000, 0x3100_0000, 0x3200_0000
    job1 = await uploaded_job(b, a1, b1, n1, r1, 0x4000_0000, "job 1")
    await b.write_params(a1, b1, n1, r1)
    zero = await snapshot(b)
    assert all(v == 0 for v in zero.values()), f"before any job: {zero}"
    t_s = await b.start_job(job1)
    await check_status(b, ST_BUSY | ST_ONLINE, "right after job 1's accepted start")
    await held_all(b, zero, "job 1 running")
    await check_status(b, ST_BUSY | ST_ONLINE, "job 1 still running (slow DIMM B)")
    info1 = await b.finish_job(job1, t_s, "job 1")
    b.check_results(job1, info1, "job 1")
    await check_status(b, ST_DONE | ST_ONLINE, "after job 1")
    s1 = await snapshot(b)
    assert s1[("mbx", 0)] == job1.want[0] and s1[DDR_A_BEATS] + s1[DDR_B_BEATS] == sum(job1.expect_beats) and \
        s1[JOB_CYCLES] > 0, f"job 1's values {s1}"
    # a refused start: host_reject, done kept, values held
    await b.reg_write(N_REG, 0)
    await b.reg_write(CONTROL, 1)
    await check_status(b, ST_DONE | ST_HREJ | ST_ONLINE, "after a refused start (N = 0) following job 1")
    await held_all(b, s1, "after the refused start")
    # clear: done and host_reject to 0, values held
    await b.reg_write(CONTROL, 2)
    await check_status(b, ST_ONLINE, "after CONTROL.clear")
    await held_all(b, s1, "after CONTROL.clear")
    # refused again, then an accepted start clears host_reject; values held while job 2 runs
    await b.reg_write(CONTROL, 1)
    await check_status(b, ST_HREJ | ST_ONLINE, "refused start (N = 0)")
    n2, a2, b2, r2 = 7000, 0x3300_0040, 0x3300_0040, 0x3400_1040
    job2 = await uploaded_job(b, a2, b2, n2, r2, 0x5000_0000, "job 2 (A == B)", eq=True)
    await b.write_params(a2, b2, n2, r2)
    t_s = await b.start_job(job2)
    await check_status(b, ST_BUSY | ST_ONLINE, "right after job 2's accepted start (host_reject cleared)")
    await held_all(b, s1, "job 2 running")
    info2 = await b.finish_job(job2, t_s, "job 2")
    b.check_results(job2, info2, "job 2")
    s2 = await snapshot(b)
    assert s2 != s1, "job 2's values equal job 1's"
    # done is cleared by the next accepted start, and clear+start in one write is a clear then an accepted start
    n3, a3, b3, r3 = 129, 0x3500_0000, 0x3500_1000, 0x3600_0000
    job3 = await uploaded_job(b, a3, b3, n3, r3, 0x6000_0000, "job 3")
    await b.write_params(a3, b3, n3, r3)
    await check_status(b, ST_DONE | ST_ONLINE, "before job 3")
    t_s = await b.start_job(job3, control=3)
    st = await check_status(b, ST_ONLINE, "right after clear+start of job 3", mask=ST_DONE | ST_HREJ | ST_ONLINE)
    info3 = await b.finish_job(job3, t_s, "job 3")
    b.check_results(job3, info3, "job 3")
    jd = await b.reg_read(JOBS_DONE)
    assert jd == 3, f"JOBS_DONE {jd} after three jobs"


@cocotb.test()
async def test_host_abi__dma(dut):
    """The loader: dma_busy while an upload runs, DMA_STATUS done and DMA_COMPLETED, DDR holding the host's bytes
    (several chunks, both DIMMs, half beats); an upload started while a job runs is refused (DMA_STATUS bit 22) and
    writes nothing."""
    b = Bench(dut, 405, FAST, SLOW)
    await b.start()
    # a 12 KiB upload starting mid-beat, across both DIMMs
    data = bytes(b.rng.randint(0, 255) for _ in range(12288))
    host, ddr = 0x10_0040, 0x4000_0FC0
    b.host_load(host, data)
    await b.upload_start(host, ddr, len(data))
    await check_status(b, ST_DMA_BUSY | ST_ONLINE, "right after DMA_CONTROL start")
    await b.upload_finish(ddr, data, "12 KiB upload")
    await check_status(b, ST_ONLINE, "after the upload")
    # a job on uploaded data
    n, a, bb, r = 20000, 0x4100_0000, 0x4200_0000, 0x4300_0000
    job = await uploaded_job(b, a, bb, n, r, 0x20_0000, "dma job")
    await b.write_params(a, bb, n, r)
    t_s = await b.start_job(job)
    # while it runs, an upload is refused and writes nothing
    b.host_load(0x90_0000, bytes(4096))
    b.dma_cmds = []
    await b.reg_write(DMA_CONTROL, 0x4)
    await b.reg_write(DMA_HOST_ADDR, 0x90_0000)
    await b.reg_write(DMA_DDR_ADDR, 0x4400_0000)
    await b.reg_write(DMA_BYTE_COUNT, 4096)
    await b.reg_write(DMA_CONTROL, 0x1)
    st = 0
    for _ in range(200):
        st = await b.reg_read(DMA_STATUS)
        if st & DMA_DONE:
            break
    assert st & DMA_DONE and st & DMA_REFUSED, f"DMA_STATUS {st:#x} for an upload started while a job runs: " \
                                               f"expected done with bit 22 (refused)"
    comp = await b.reg_read(DMA_COMPLETED)
    assert comp == 0, f"DMA_COMPLETED {comp} for a refused upload"
    assert not b.dma_cmds, f"a refused upload issued host reads {b.dma_cmds[:3]}"
    info = await b.finish_job(job, t_s, "dma job")
    b.check_results(job, info, "dma job")
