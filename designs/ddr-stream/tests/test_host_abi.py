"""HOST_ABI: the host ABI (vulcan-ddr-host-abi/v2) at the board's register indexes: MAGIC, ABI_VERSION, CONTROL
start/clear, STATUS busy/done/dma_busy/host_reject/ddr_online, the mailbox through STAGE_ADDR/STAGE_DATA, the DMA_*
loader placing host data at flat DDR addresses (DIMM = address bit 12); the register map of spec/architecture.md
section 3. Through the ports of dotprod_role (tests/dotprod_bench.py, its DMA stream model from the library's)."""

from __future__ import annotations

import cocotb

from dotprod_bench import (ABI_VERSION, CONTROL, CTL_CLEAR, CTL_START, DIAGS, DDR_A_BEATS, DDR_B_BEATS,
                           DMA_BYTE_COUNT, DMA_COMPLETED, DMA_CONTROL, DMA_CLEAR, DMA_DDR_ADDR, DMA_E_REFUSED,
                           DMA_HOST_ADDR, DMA_START, DMA_ST_DONE, DMA_STATUS, FLAT, JOB_A_ADDR, JOB_B_ADDR,
                           JOB_CYCLES, JOB_N, JOB_R_ADDR, JOBS_DONE,
                           JOBS_STARTED, M64, MAGIC, REG_NAMES, REJECT_CAUSE, ROLE_ID, ROLE_VERSION, STAGE_ADDR,
                           STAGE_DATA, STARTS_REFUSED, STATUS, ST_BUSY, ST_DONE, ST_ONLINE, ST_REJECT, Bench,
                           make_job, s64)

TOP = "dotprod_role"
METRICS: dict = {}
ALIASES = (JOB_A_ADDR, JOB_B_ADDR, JOB_N, JOB_R_ADDR)


async def status_is(b: Bench, want: int, what: str) -> None:
    st = await b.read(STATUS)
    assert st == want, f"{what}: STATUS {st:#x}, expected {want:#x}"
    port = int(b.dut.role_status.value)
    assert port == want, f"{what}: role_status port {port:#x}, expected STATUS's bits {want:#x}"


def latency_one(b: Bench) -> None:
    lat = dict(b.bus.latencies)
    assert set(lat) == {1}, f"register reads answered after {lat} cycles (latency: count); spec section 3: every " \
                            f"read answered with reg_rvalid in the next cycle (latency 1)"


async def results_in_mailbox(b: Bench, job, what: str) -> None:
    w = await b.read_words(0, 7)
    want = [job.A, job.B, job.N, job.R, job.dot & M64, job.suma & M64, job.N]
    assert w == want, f"{what}: mailbox words 0..6 {[hex(x) for x in w]}, expected {[hex(x) for x in want]} " \
                      f"(A, B, N, R, then DOT {job.dot}, SUMA {job.suma}, COUNT {job.N})"


@cocotb.test()
async def test_host_abi__registers(dut):
    """MAGIC, ABI_VERSION, role_id/role_version, the reset values, unlisted indexes, writes ignored where read-only,
    the 18-bit decode, the mailbox's auto-increment and 64-bit STAGE_ADDR, read latency 1."""
    b = Bench(dut, 3101)
    await b.start()
    rid, rver = int(dut.role_id.value), int(dut.role_version.value)
    assert rid == ROLE_ID, f"role_id port {rid:#x}, expected {ROLE_ID:#x}"
    assert rver == ROLE_VERSION, f"role_version port {rver:#x}, expected {ROLE_VERSION:#x}"
    magic = await b.read(MAGIC)
    assert magic == ROLE_ID, f"MAGIC (register 0) reads {magic:#x}, expected {ROLE_ID:#x} (the role id, upper 32 bits 0)"
    abi = await b.read(ABI_VERSION)
    assert abi == 2, f"ABI_VERSION (register 1) reads {abi:#x}, expected 2"
    await status_is(b, ST_ONLINE, "after reset")
    resets = [CONTROL, STAGE_ADDR, JOB_CYCLES, REJECT_CAUSE, JOBS_STARTED, JOBS_DONE, DDR_A_BEATS, DDR_B_BEATS,
              STARTS_REFUSED, DMA_HOST_ADDR, DMA_DDR_ADDR, DMA_BYTE_COUNT, DMA_CONTROL, DMA_STATUS,
              DMA_COMPLETED] + list(DIAGS) + list(ALIASES)
    for idx in resets:
        v = await b.read(idx)
        assert v == 0, f"{REG_NAMES[idx]} (register {idx}) reads {v:#x} after reset, expected 0"
    w = await b.read_words(0, 8)
    assert w == [0] * 8, f"mailbox words 0..7 after reset {[hex(x) for x in w]}, expected 0"
    sa = await b.read(STAGE_ADDR)
    assert sa == 8, f"STAGE_ADDR {sa} after 8 STAGE_DATA reads from 0, expected 8 (each read advances it)"
    unlisted = [6, 11, 15, 22, 23, 30, 31, 0x100, 0x10000, 0x10003, 0x20004, 0x2_0000 | 1, 0x3FFFF]
    for idx in unlisted:
        v = await b.read(idx)
        assert v == 0, f"unlisted register {idx:#x} reads {v:#x}, expected 0 (all 18 bits of reg_addr decoded)"
    # writes the role must ignore: read-only registers, unlisted indexes, aliases of STAGE_ADDR/STAGE_DATA/CONTROL
    await b.write(STAGE_ADDR, 0)
    junk = 0xA5A5_5A5A_DEAD_BEEF
    for idx in [MAGIC, ABI_VERSION, STATUS, JOB_CYCLES, REJECT_CAUSE, JOBS_STARTED, JOBS_DONE, DDR_A_BEATS,
                DDR_B_BEATS, STARTS_REFUSED] + list(DIAGS) + [6, 11, 0x10004, 0x10005, 0x20005, 0x10002, 0x3FFFF]:
        await b.write(idx, junk if idx not in (0x10002,) else CTL_START)
    sa = await b.read(STAGE_ADDR)
    assert sa == 0, f"STAGE_ADDR {sa:#x}: a write to an alias index (0x10004, bit 16 set) or to STAGE_DATA's " \
                    f"aliases changed it"
    for idx in (MAGIC, ABI_VERSION):
        v = await b.read(idx)
        assert v == (ROLE_ID if idx == MAGIC else 2), f"{REG_NAMES[idx]} reads {v:#x} after a write to it"
    for idx in resets[2:9] + list(DIAGS) + [6, 11, 0x10004, 0x3FFFF]:
        if idx in (STAGE_ADDR,):
            continue
        v = await b.read(idx)
        assert v == 0, f"register {idx:#x} ({REG_NAMES.get(idx, 'unlisted')}) reads {v:#x} after a write of " \
                       f"{junk:#x} (read-only or unlisted: writes ignored)"
    w = await b.read_words(0, 8)
    assert w == [0] * 8, f"mailbox {[hex(x) for x in w]} after writes to alias indexes, expected all 0"
    await status_is(b, ST_ONLINE, "after the ignored writes (0x10002 is no CONTROL: no start)")
    await b.expect_quiet(50, "after the ignored writes")
    # the mailbox
    r = b.rng
    words = [r.getrandbits(64) | (1 << 63), r.getrandbits(64), r.getrandbits(64) | (1 << 40), r.getrandbits(64)]
    await b.write(STAGE_ADDR, 0)
    for x in words:
        await b.write(STAGE_DATA, x)
    sa = await b.read(STAGE_ADDR)
    assert sa == 4, f"STAGE_ADDR {sa} after 4 STAGE_DATA writes from 0, expected 4"
    w = await b.read_words(0, 8)
    assert w == words + [0, 0, 0, 0], f"mailbox read back {[hex(x) for x in w]}, written {[hex(x) for x in words]} " \
                                      f"then words 4..7 0"
    await b.write(STAGE_ADDR, 2)
    v = await b.read(STAGE_DATA)
    assert v == words[2], f"STAGE_DATA at STAGE_ADDR 2 reads {v:#x}, expected {words[2]:#x}"
    sa = await b.read(STAGE_ADDR)
    assert sa == 3, f"STAGE_ADDR {sa} after a read at 2, expected 3"
    await b.write(STAGE_ADDR, 1)
    words[1] = r.getrandbits(64)
    await b.write(STAGE_DATA, words[1])
    sa = await b.read(STAGE_ADDR)
    assert sa == 2, f"STAGE_ADDR {sa} after a write at 1, expected 2"
    for idx_word in (4, 5, 6, 7, (1 << 32) + 1, (1 << 63) | 2):
        await b.write(STAGE_ADDR, idx_word)
        await b.write(STAGE_DATA, junk)
        sa = await b.read(STAGE_ADDR)
        assert sa == (idx_word + 1) & M64, f"STAGE_ADDR {sa:#x} after a STAGE_DATA write at {idx_word:#x}, " \
                                           f"expected {(idx_word + 1) & M64:#x} (all 64 bits kept)"
    w = await b.read_words(0, 8)
    assert w == words + [0, 0, 0, 0], f"mailbox {[hex(x) for x in w]} after writes at indexes 4..7, 2^32 + 1 and " \
                                      f"2^63 + 2 (ignored), expected {[hex(x) for x in words]} then 0"
    # registers 32..35: the same storage as mailbox words 0..3, written and read either way, STAGE_ADDR unchanged
    for k, idx in enumerate(ALIASES):
        v = await b.read(idx)
        assert v == words[k], f"{REG_NAMES[idx]} (register {idx}) reads {v:#x}; mailbox word {k} holds {words[k]:#x}"
    await b.write(STAGE_ADDR, 6)
    new = [r.getrandbits(64) | (1 << 63), r.getrandbits(64) | (1 << 35), r.getrandbits(64), r.getrandbits(64)]
    for idx, x in zip(ALIASES, new):
        await b.write(idx, x)
    sa = await b.read(STAGE_ADDR)
    assert sa == 6, f"STAGE_ADDR {sa} after writes to registers 32..35, expected 6 (unchanged)"
    for idx in (0x10020, 0x20021, 0x10022 | 0x20000, 0x30023):   # registers 32..35 with bit 16 or 17 set: no alias
        await b.write(idx, junk)
    w = await b.read_words(0, 4)
    assert w == new, f"mailbox words 0..3 {[hex(x) for x in w]} after writes to registers 32..35 of " \
                     f"{[hex(x) for x in new]} (and to 0x10020.. which must be ignored)"
    for k, idx in enumerate(ALIASES):
        v = await b.read(idx)
        assert v == new[k], f"{REG_NAMES[idx]} reads {v:#x}, written {new[k]:#x}"
    words = new
    big = 0x1234_5678_9ABC_DEF0
    await b.write(STAGE_ADDR, big)
    sa = await b.read(STAGE_ADDR)
    assert sa == big, f"STAGE_ADDR reads {sa:#x}, written {big:#x}"
    v = await b.read(STAGE_DATA)
    assert v == 0, f"STAGE_DATA at index {big:#x} reads {v:#x}, expected 0"
    sa = await b.read(STAGE_ADDR)
    assert sa == big + 1, f"STAGE_ADDR {sa:#x} after a read at {big:#x}, expected {big + 1:#x}"
    w = [await b.read(idx) for idx in ALIASES]
    assert w == words, f"registers 32..35 {[hex(x) for x in w]} at the end, expected {[hex(x) for x in words]}"
    latency_one(b)


@cocotb.test()
async def test_host_abi__control(dut):
    """CONTROL start and clear, and STATUS through a job: busy (never with done), done, clear; clear and start in one
    write; a start while done is set; a clear during a job; host_reject set by a refusal, cleared by clear and by an
    accepted start; the results in mailbox words 4..6; the job counters."""
    b = Bench(dut, 3202)
    await b.start()
    r = b.rng

    def all_busy_then_done(p) -> None:
        vals = [op.value for op in p.responses]
        assert vals[0] == ST_BUSY | ST_ONLINE, f"first STATUS read after the accepted start {vals[0]:#x}, expected " \
                                               f"{ST_BUSY | ST_ONLINE:#x} (busy set at the start's edge)"
        assert all(v == ST_BUSY | ST_ONLINE for v in vals[:-1]) and vals[-1] == ST_DONE | ST_ONLINE, \
            f"STATUS during the job {sorted(set(hex(v) for v in vals))}, expected {ST_BUSY | ST_ONLINE:#x} until " \
            f"{ST_DONE | ST_ONLINE:#x}"

    j1 = make_job(r, "j1", 0x0100_0000, 0x0200_1000, 3000, 0x0300_0000)
    await b.run_job(j1, polls_check=all_busy_then_done)
    await status_is(b, ST_DONE | ST_ONLINE, "after j1's done")
    await results_in_mailbox(b, j1, "after j1")
    await b.write(CONTROL, CTL_CLEAR)
    await status_is(b, ST_ONLINE, "after CONTROL.clear")
    await results_in_mailbox(b, j1, "after CONTROL.clear")

    j2 = make_job(r, "j2", 0x0400_0F80, 0x0500_0000, 777, 0x0600_1000)
    await b.run_job(j2, clear=False, polls_check=all_busy_then_done, via="alias")   # parameters via 32..35
    await status_is(b, ST_DONE | ST_ONLINE, "after j2")
    j3 = make_job(r, "j3_clear_and_start", 0x0700_0000, 0x0800_0000, 129, 0x0900_0000)
    await b.run_job(j3, clear=False, control=CTL_CLEAR | CTL_START, polls_check=all_busy_then_done)
    j4 = make_job(r, "j4_start_while_done", 0x0A00_1000, 0x0B00_1000, 64, 0x0C00_0000)
    await b.run_job(j4, clear=False, polls_check=all_busy_then_done, via="alias")
    await results_in_mailbox(b, j4, "after j4")

    j5 = make_job(r, "j5_clear_during", 0x0D00_0000, 0x0E00_1000, 20000, 0x0F00_0000)
    start = await b.begin_job(j5)
    p = await b.bus.poll(STATUS, lambda v: v & ST_BUSY, 4)
    assert p.hit is not None, "STATUS.busy not read 1 after j5's start"
    await b.write(CONTROL, CTL_CLEAR)
    await status_is(b, ST_BUSY | ST_ONLINE, "after CONTROL.clear during a job (it never affects a running job)")
    await b.finish_job(j5, start)
    await status_is(b, ST_DONE | ST_ONLINE, "after j5")
    await results_in_mailbox(b, j5, "after j5")

    await b.set_mailbox(0x1000_0000, 0x1100_0000, 0, 0x1200_0000)
    await b.write(CONTROL, CTL_START)
    await b.shell_cycles(4)
    await status_is(b, ST_DONE | ST_REJECT | ST_ONLINE, "after a refused start with done set")
    w = await b.read_words(4, 3)
    assert w == [j5.dot & M64, j5.suma & M64, j5.N], f"mailbox words 4..6 {[hex(x) for x in w]} after a refusal, " \
                                                     f"expected j5's results"
    await b.write(CONTROL, CTL_CLEAR)
    await status_is(b, ST_ONLINE, "after CONTROL.clear (done and host_reject cleared)")
    await b.write(CONTROL, CTL_START)
    await b.shell_cycles(4)
    await status_is(b, ST_REJECT | ST_ONLINE, "after a refused start with done clear")
    cause = await b.read(REJECT_CAUSE)
    assert cause == 1, f"REJECT_CAUSE {cause:#x}, expected 0x1 (N = 0)"
    j6 = make_job(r, "j6_after_reject", 0x1300_0000, 0x1400_0000, 1, 0x1500_0000, -32768, 32767)
    await b.run_job(j6, clear=False, polls_check=all_busy_then_done)   # host_reject cleared by the accepted start
    await status_is(b, ST_DONE | ST_ONLINE, "after j6")
    await results_in_mailbox(b, j6, "after j6")
    counts = [await b.read(i) for i in (JOBS_STARTED, JOBS_DONE, STARTS_REFUSED)]
    assert counts == [6, 6, 2], f"JOBS_STARTED, JOBS_DONE, STARTS_REFUSED read {counts}, expected [6, 6, 2]"
    dot_bits = await b.read_words(4, 1)
    assert s64(dot_bits[0]) == j6.dot, f"DOT word {dot_bits[0]:#x} as int64 {s64(dot_bits[0])}, expected {j6.dot}"
    latency_one(b)


@cocotb.test()
async def test_host_abi__loader(dut):
    """DMA_* at 16..21: host transfers to flat addresses in a page, across pages (DIMMs), across flat 2 GiB, above
    2 GiB and ending at the 4 GiB top land at DIMM X[12], DIMM byte {X[31:13], X[11:0]}, nothing else written;
    dma_busy during; a job on vectors the loader placed; a DMA while a job runs is refused."""
    b = Bench(dut, 3303)
    await b.start()
    r = b.rng
    transfers = [
        (0x0001_0000, 0x0000_0000, 64),
        (0x0002_0040, 0x0000_1F80, 256),          # last 128 bytes of a DIMM A page, then DIMM B
        (0x0003_0000, 0x0123_4000, 8192),         # two pages
        (0x0004_0000, 0x7FFF_FF00, 512),          # across flat 2 GiB
        (0x0005_0000, 0xA000_0FC0, 4096),         # above 2 GiB, 64-byte offset, across a page
        (0x0006_0000, FLAT - 4096, 4096),         # ends at the 4 GiB top
        (0x0007_0040, 0xC000_0040, 192),
        (0x0008_0000, 0x0200_0000, 65536),
    ]
    for host, ddr, count in transfers:
        await b.dma(host, ddr, count)
        await status_is(b, ST_ONLINE, f"after the DMA to {ddr:#x}")
    job = make_job(r, "dma_loaded", 0x0500_0F80, 0xB000_1000, 3001, 0xD000_0000)
    host = 0x100_0000
    for x, data in b.layout(job):
        await b.dma_load(x, data, host)
        host += (len(data) + 4095) & ~4095
    await b.run_job(job, layout=False)
    # a DMA while a job runs: refused by the loader, nothing written
    long = make_job(r, "long", 0x0600_0000, 0x0700_1000, 20000, 0x0800_0000)
    start = await b.begin_job(long)
    p = await b.bus.poll(STATUS, lambda v: v & ST_BUSY, 4)
    assert p.hit is not None, "STATUS.busy not read 1 after the job's start"
    b.shell.reset()
    await b.write(DMA_CONTROL, DMA_CLEAR)
    for idx, v in ((DMA_HOST_ADDR, 0x200_0000), (DMA_DDR_ADDR, 0x0900_0000), (DMA_BYTE_COUNT, 4096)):
        await b.write(idx, v)
    await b.write(DMA_CONTROL, DMA_START)
    p = await b.bus.poll(DMA_STATUS, lambda v: v & DMA_ST_DONE, 200)
    assert p.hit is not None, "a DMA started while a job runs: DMA_STATUS never done (refused)"
    assert p.hit.value == DMA_ST_DONE | DMA_E_REFUSED, \
        f"DMA during a job: DMA_STATUS {p.hit.value:#x}, expected {DMA_ST_DONE | DMA_E_REFUSED:#x} (refused)"
    v = await b.read(DMA_COMPLETED)
    assert v == 0, f"DMA during a job: DMA_COMPLETED {v}, expected 0"
    assert not b.shell.cmds, f"DMA during a job issued host reads {b.shell.cmds[:3]}"
    st = await b.read(STATUS)
    assert st & ST_BUSY, f"STATUS {st:#x}: the job ended before the DMA's refusal was checked (bench too short)"
    await b.finish_job(long, start)
    latency_one(b)


@cocotb.test()
async def test_host_abi__ddr_online(dut):
    """comp_reset held: STATUS.ddr_online 0 and a valid start refused with REJECT_CAUSE bit 10 alone; released:
    ddr_online 1, then a job gives the reference result."""
    b = Bench(dut, 3404)
    await b.start(release_comp=False)
    await b.shell_cycles(50)
    await status_is(b, 0, "comp_reset held (DDR offline)")
    job = make_job(b.rng, "after_online", 0x0100_0000, 0x0200_1000, 1000, 0x0300_0000)
    await b.set_mailbox(job.A, job.B, job.N, job.R)
    await b.write(CONTROL, CTL_START)
    await b.shell_cycles(4)
    await status_is(b, ST_REJECT, "after a start while DDR is offline")
    cause = await b.read(REJECT_CAUSE)
    assert cause == 1 << 10, f"REJECT_CAUSE {cause:#x} for a valid start while DDR is offline, expected 0x400"
    refused = await b.read(STARTS_REFUSED)
    assert refused == 1, f"STARTS_REFUSED {refused}, expected 1"
    await b.comp_cycles(5)
    dut.comp_reset.value = 0
    await b.wait_online()
    await status_is(b, ST_REJECT | ST_ONLINE, "after comp_reset fell")
    await b.run_job(job)
    await status_is(b, ST_DONE | ST_ONLINE, "after the job")
    w = await b.read_words(4, 3)
    assert w == [job.dot & M64, job.suma & M64, job.N], f"mailbox words 4..6 {[hex(x) for x in w]}"
