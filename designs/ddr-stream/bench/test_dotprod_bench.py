"""Builder's bench for dotprod_role (proves nothing; the Verifier's tests do).

Models: two DIMM ports on comp_clk (random ready, a per-command latency, read data in request order at most
2 beats per 3 cycles = the DIMM's 0.667 beats a comp_clk cycle, the alias past 2 GiB, the page rule checked on every
burst), a minimal shell DMA stream (host reads answered with frames and a clean completion), and the register bus on
shell_clk. Each job is checked against a Python reference: the result block in DDR (24 bytes, the rest of the beat
unchanged), mailbox words 4..6, the beat counts, every vector beat read exactly once and nothing else, JOB_CYCLES
against the port-level M of COUNTERS.
"""

from __future__ import annotations

import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer

TOP = "dotprod_role"

MAGIC, ABI, CONTROL, STATUS, STAGE_ADDR, STAGE_DATA = 0, 1, 2, 3, 4, 5
JOB_CYCLES, REJECT, STARTED, DONE_CNT, A_BEATS, B_BEATS, REFUSED = 7, 8, 9, 10, 12, 13, 14
DIAG = list(range(24, 30))
DMA_HOST, DMA_DDR, DMA_CNT, DMA_CTL, DMA_STATUS, DMA_COMPLETED = 16, 17, 18, 19, 20, 21
M64 = (1 << 64) - 1
COMP_PHASE = 1.3   # ns: comp_clk edges at 1.3 + 5k, never coincident with shell_clk's (10k)


def dimm_of(x: int) -> tuple[int, int]:
    return (x >> 12) & 1, ((x >> 13) << 12) | (x & 0xFFF)


def flat_of(dimm: int, daddr: int) -> int:
    daddr &= (1 << 31) - 1
    return ((daddr >> 12) << 13) | (dimm << 12) | (daddr & 0xFFF)


class Mem:
    """Flat 4 GiB DDR as two DIMMs of 128-byte beats; never-written beats read as a fixed pattern."""

    def __init__(self) -> None:
        self.beats: dict[tuple[int, int], bytearray] = {}

    def beat(self, dimm: int, daddr: int) -> bytearray:
        key = (dimm, (daddr & ((1 << 31) - 1)) >> 7)
        b = self.beats.get(key)
        if b is None:
            b = bytearray(((key[1] * 2654435761 + dimm * 97) & 0xFF ^ i) & 0xFF for i in range(128))
            self.beats[key] = b
        return b

    def write_flat(self, x: int, data: bytes) -> None:
        for i in range(0, len(data)):
            d, a = dimm_of(x + i)
            self.beat(d, a)[a & 127] = data[i]

    def read_flat(self, x: int, n: int) -> bytes:
        out = bytearray()
        for i in range(n):
            d, a = dimm_of(x + i)
            out.append(self.beat(d, a)[a & 127])
        return bytes(out)


class Dimm:
    def __init__(self, dut, idx: int, mem: Mem, rng: random.Random, cfg: dict) -> None:
        self.dut, self.idx, self.mem, self.rng, self.cfg = dut, idx, mem, rng, cfg
        p = "amm_a_" if idx == 0 else "amm_b_"
        self.s = {k: getattr(dut, p + k) for k in ("ready", "read", "write", "address", "burstcount", "byteenable",
                                                     "writedata", "readdata", "readdatavalid")}
        self.errors: list[str] = []
        self.queue: list[list] = []      # [ready_time, daddr] per beat, in order
        self.tokens = 0.0
        self.now = 0
        self.reads: list[int] = []       # flat beat indexes read
        self.writes: list[tuple] = []
        self.s["ready"].value = 0
        self.s["readdatavalid"].value = 0
        self.s["readdata"].value = 0
        self.last_ready_time = 0

    async def run(self) -> None:
        s, rng, cfg = self.s, self.rng, self.cfg
        while True:
            self.now += 1
            rdy = int(rng.random() < cfg["p_ready"])
            s["ready"].value = rdy
            self.tokens = min(self.tokens + cfg["rate"], 2.0)
            if self.queue and self.queue[0][0] <= self.now and self.tokens >= 1.0:
                _, daddr = self.queue.pop(0)
                self.tokens -= 1.0
                s["readdata"].value = int.from_bytes(self.mem.beat(self.idx, daddr), "little")
                s["readdatavalid"].value = 1
            else:
                s["readdatavalid"].value = 0
            await ReadOnly()
            if int(self.dut.comp_reset.value) == 0 and rdy:
                if int(s["read"].value):
                    addr, n = int(s["address"].value), int(s["burstcount"].value)
                    if n == 0 or n > 32 or addr % 128 or (addr & 0xFFF) + 128 * n > 4096 or addr >= 1 << 31:
                        self.errors.append(f"DIMM {self.idx}: bad read {addr:#x} x{n}")
                    lat = rng.randint(cfg["lat_min"], cfg["lat_max"])
                    t = max(self.now + lat, self.last_ready_time)
                    self.last_ready_time = t
                    for k in range(max(n, 1)):
                        self.queue.append([t, addr + 128 * k])
                        self.reads.append(flat_of(self.idx, addr + 128 * k) >> 7)
                if int(s["write"].value):
                    addr, n = int(s["address"].value), int(s["burstcount"].value)
                    be, data = int(s["byteenable"].value), int(s["writedata"].value)
                    self.writes.append((self.now, addr, n, be))
                    if n != 1 or addr % 128:
                        self.errors.append(f"DIMM {self.idx}: bad write {addr:#x} x{n}")
                    b = self.mem.beat(self.idx, addr)
                    raw = data.to_bytes(128, "little")
                    for j in range(128):
                        if be >> j & 1:
                            b[j] = raw[j]
            await RisingEdge(self.dut.comp_clk)


class DmaShell:
    """Host reads: each accepted command answered (after a few cycles) by its frame and a clean completion."""

    def __init__(self, dut, host_mem: dict[int, bytes]) -> None:
        self.dut, self.host = dut, host_mem
        self.pending = None
        for n in ("dma_cmd_ready", "dma_cpl_valid", "dma_cpl_error", "dma_abort", "dma_rx_valid", "dma_rx_last",
                  "dma_tx_ready", "dma_rx_data", "dma_rx_keep"):
            getattr(dut, n).value = 0

    def host_bytes(self, a: int, n: int) -> bytes:
        return bytes((((a + i) * 31 + 7) >> 3) & 0xFF for i in range(n))

    async def run(self) -> None:
        dut = self.dut
        beats, cpl = [], False
        while True:
            cmd_ready = not beats and not cpl
            dut.dma_cmd_ready.value = int(cmd_ready)
            rx = bool(beats)
            if rx:
                dut.dma_rx_data.value = beats[0][0]
                dut.dma_rx_last.value = beats[0][1]
                dut.dma_rx_keep.value = 0xFFFF
            dut.dma_rx_valid.value = int(rx)
            dut.dma_cpl_valid.value = int(cpl and not beats)
            await ReadOnly()
            if rx and int(dut.dma_rx_ready.value):
                beats.pop(0)
            if cpl and not rx and int(dut.dma_cpl_ready.value):
                cpl = False
            if cmd_ready and int(dut.dma_cmd_valid.value):
                a, n = int(dut.dma_cmd_addr.value), int(dut.dma_cmd_bytes.value)
                data = self.host_bytes(a, n)
                beats = [(int.from_bytes(data[16 * i:16 * i + 16], "little"), int(i == n // 16 - 1))
                         for i in range(n // 16)]
                cpl = True
            await RisingEdge(dut.shell_clk)


class Bench:
    def __init__(self, dut, seed: int, cfg: dict) -> None:
        self.dut, self.rng, self.cfg = dut, random.Random(seed), cfg
        self.mem = Mem()

    async def start(self) -> None:
        dut = self.dut
        for n in ("reg_read", "reg_write", "reg_addr", "reg_wdata"):
            getattr(dut, n).value = 0
        dut.shell_reset.value = 1
        dut.comp_reset.value = 1
        cocotb.start_soon(Clock(dut.shell_clk, 10, unit="ns").start())
        await Timer(COMP_PHASE, unit="ns")
        cocotb.start_soon(Clock(dut.comp_clk, 5, unit="ns").start())
        self.dimms = [Dimm(dut, d, self.mem, random.Random(self.rng.random()), {**self.cfg, **self.cfg.get(d, {})})
                      for d in (0, 1)]
        for d in self.dimms:
            cocotb.start_soon(d.run())
        self.dma = DmaShell(dut, {})
        cocotb.start_soon(self.dma.run())
        for _ in range(6):
            await RisingEdge(dut.shell_clk)
        dut.shell_reset.value = 0
        for _ in range(9):
            await RisingEdge(dut.comp_clk)
        dut.comp_reset.value = 0
        for _ in range(40):
            await RisingEdge(dut.shell_clk)
            if (await self.rd(STATUS)) & 0x10:
                return
        raise AssertionError("ddr_online never rose")

    async def wr(self, idx: int, val: int) -> None:
        dut = self.dut
        await RisingEdge(dut.shell_clk)
        dut.reg_write.value, dut.reg_addr.value, dut.reg_wdata.value = 1, idx, val & M64
        await RisingEdge(dut.shell_clk)
        dut.reg_write.value = 0

    async def rd(self, idx: int) -> int:
        dut = self.dut
        await RisingEdge(dut.shell_clk)
        dut.reg_read.value, dut.reg_addr.value = 1, idx
        await RisingEdge(dut.shell_clk)
        dut.reg_read.value = 0
        await ReadOnly()
        assert int(dut.reg_rvalid.value) == 1, f"no rvalid one cycle after the read of {idx}"
        v = int(dut.reg_rdata.value)
        await RisingEdge(dut.shell_clk)
        await ReadOnly()
        assert int(dut.reg_rvalid.value) == 0, "reg_rvalid high for more than one cycle"
        return v

    def errors(self) -> list[str]:
        return self.dimms[0].errors + self.dimms[1].errors

    async def job(self, a: int, b: int, n: int, r: int, va: list[int], vb: list[int], tag: str = "",
                  alias: bool = False) -> dict:
        """Place A and B (with nonzero poison past each end and around the result), run, check; return stats."""
        dut, rng, mem = self.dut, self.rng, self.mem
        nb = (n + 63) // 64
        for base, v in ((a, va), (b, vb)):
            raw = b"".join((x & 0xFFFF).to_bytes(2, "little") for x in v)
            tail = bytes(rng.randrange(1, 256) for _ in range(nb * 128 - len(raw)))
            mem.write_flat(base, raw + tail)
            mem.write_flat(base + nb * 128, bytes(rng.randrange(1, 256) for _ in range(128)) if
                           base + nb * 128 < 1 << 32 else b"")
        poison = bytes(rng.randrange(1, 256) for _ in range(128))
        mem.write_flat(r, poison)
        dot = sum(x * y for x, y in zip(va, vb))
        suma = sum(va)
        want = [dot & M64, suma & M64, n]
        for d in self.dimms:
            d.reads.clear()
            d.writes.clear()
        if alias:      # registers 32..35, then read back both ways
            for i, w in enumerate((a, b, n, r)):
                await self.wr(32 + i, w)
            await self.wr(STAGE_ADDR, 0)
            back = [await self.rd(STAGE_DATA) for _ in range(4)] + [await self.rd(32 + i) for i in range(4)]
            assert back == [a, b, n, r] * 2, f"{tag}: aliases read back {back}"
        else:
            await self.wr(STAGE_ADDR, 0)
            for w in (a, b, n, r):
                await self.wr(STAGE_DATA, w)
        await self.wr(CONTROL, 2)
        # the start write, then STATUS read every shell_clk cycle (COUNTERS' M)
        await RisingEdge(dut.shell_clk)
        dut.reg_write.value, dut.reg_addr.value, dut.reg_wdata.value = 1, CONTROL, 1
        await RisingEdge(dut.shell_clk)
        t0 = cocotb.utils.get_sim_time("ns")
        dut.reg_write.value = 0
        dut.reg_read.value, dut.reg_addr.value = 1, STATUS
        t_sample = None
        for k in range(2_000_000):
            await RisingEdge(dut.shell_clk)
            t_edge = cocotb.utils.get_sim_time("ns")
            await ReadOnly()
            if int(dut.reg_rvalid.value):
                st = int(dut.reg_rdata.value)
                assert not (st & 1 and st & 2), "busy and done read together"
                if st & 0x8:
                    raise AssertionError(f"{tag}: start refused, REJECT_CAUSE read later")
                if st & 2:
                    t_sample = t_edge - 10      # the edge that sampled this read
                    break
            assert not self.errors(), self.errors()[:5]
        await RisingEdge(dut.shell_clk)
        dut.reg_read.value = 0
        m = int((t_sample - COMP_PHASE) // 5) - int((t0 - COMP_PHASE) // 5)
        jc = await self.rd(JOB_CYCLES)
        ab, bb = await self.rd(A_BEATS), await self.rd(B_BEATS)
        diag = [await self.rd(i) for i in DIAG]
        await self.wr(STAGE_ADDR, 4)
        got = [await self.rd(STAGE_DATA) for _ in range(3)]
        assert got == want, f"{tag}: mailbox 4..6 {[hex(x) for x in got]} expected {[hex(x) for x in want]}"
        blk = mem.read_flat(r, 128)
        exp_blk = b"".join(x.to_bytes(8, "little") for x in want) + poison[24:]
        assert blk == exp_blk, f"{tag}: result beat in DDR differs"
        # reads: each vector beat exactly once, nothing else
        reads = sorted(self.dimms[0].reads + self.dimms[1].reads)
        exp = sorted([(a >> 7) + i for i in range(nb)] + [(b >> 7) + i for i in range(nb)])
        assert reads == exp, f"{tag}: beats read differ from the vectors' ({len(reads)} vs {len(exp)})"
        exp_a = sum(1 for x in exp if (x >> 5) & 1 == 0)
        assert (ab, bb) == (exp_a, len(exp) - exp_a), f"{tag}: beats {ab},{bb} expected {exp_a},{len(exp) - exp_a}"
        wr = self.dimms[0].writes + self.dimms[1].writes
        assert len(wr) == 1 and wr[0][3] == 0xFFFFFF, f"{tag}: writes {wr}"
        assert jc >= m - 16, f"{tag}: JOB_CYCLES {jc} < M {m} - 16"
        assert all(x <= jc for x in diag), f"{tag}: diag {diag} > JOB_CYCLES {jc}"
        assert not self.errors(), self.errors()[:5]
        bpc = (ab + bb) / jc
        dut._log.info(f"{tag}: N={n} A={a:#x} B={b:#x} R={r:#x} JOB_CYCLES={jc} M={m} M-JC={m - jc} "
                      f"beats={ab}+{bb} beats/cycle={bpc:.3f} diag={diag}")
        return {"jc": jc, "m": m, "bpc": bpc, "diag": diag}


def rand_vec(rng: random.Random, n: int) -> list[int]:
    v = [rng.randint(-32768, 32767) for _ in range(n)]
    for i in range(min(n, 4)):
        v[rng.randrange(n)] = rng.choice((-32768, 32767))
    return v


FAST = {"p_ready": 0.8, "rate": 2 / 3, "lat_min": 8, "lat_max": 40}
REAL = {"p_ready": 0.9, "rate": 2 / 3, "lat_min": 100, "lat_max": 200}


@cocotb.test()
async def test_small(dut):
    bench = Bench(dut, 1, FAST)
    await bench.start()
    rng = bench.rng
    assert await bench.rd(MAGIC) == 0xD0710016 and await bench.rd(ABI) == 2
    cases = [1, 2, 3, 63, 64, 65, 127, 129, 2047, 2048, 2049, 4095, 4097, 5000]
    for k, n in enumerate(cases):
        a = rng.randrange(0, 1 << 20) * 128
        b = rng.randrange(0, 1 << 20) * 128 + (4096 if k % 2 else 0)
        if k % 3 == 0:
            b = (b & ~0x1FFF) | (a & 0x1FFF)          # same DIMM, same page offset
        r = rng.randrange(0, 1 << 25) * 128
        va, vb = rand_vec(rng, n), rand_vec(rng, n)
        await bench.job(a, b, n, r, va, vb, f"small{k}")
    # all -32768 x -32768
    n = 2049
    await bench.job(0x10000, 0x20000 + 128 * 5, n, 0x30000, [-32768] * n, [-32768] * n, "extremes")
    await bench.job(0x10000, 0x20000, n, 0x30000, [32767] * n, [-32768] * n, "extremes2")


@cocotb.test()
async def test_high(dut):
    bench = Bench(dut, 2, FAST)
    await bench.start()
    rng = bench.rng
    n = 3001
    nb = (n + 63) // 64
    a = (1 << 32) - nb * 128                      # ends exactly at 4 GiB
    b = 0x9000_0000 + 128 * 7
    r = 0xC000_0F80
    await bench.job(a, b, n, r, rand_vec(rng, n), rand_vec(rng, n), "top")
    # refusals: N = 0, misaligned, past the top, then a good job still works
    await bench.wr(STAGE_ADDR, 0)
    for w in (a + 128, b, n, r):
        await bench.wr(STAGE_DATA, w)
    await bench.wr(CONTROL, 3)
    st = await bench.rd(STATUS)
    assert st & 0x8 and not st & 0x3, f"STATUS {st:#x}"
    assert await bench.rd(REJECT) == 1 << 5
    await bench.wr(STAGE_ADDR, 2)
    await bench.wr(STAGE_DATA, 0)
    await bench.wr(CONTROL, 3)
    assert await bench.rd(REJECT) == 1 << 0
    assert await bench.rd(REFUSED) == 2
    await bench.job(0x8000_0000 - 128 * 3, 0x7FFF_F000, 70, 0xFFFF_FF80, rand_vec(rng, 70), rand_vec(rng, 70),
                    "cross2G", alias=True)
    assert await bench.rd(STAGE_ADDR) == 7         # 4 (set by job) + the three result reads


@cocotb.test()
async def test_dma(dut):
    bench = Bench(dut, 3, FAST)
    await bench.start()
    for host, ddr, cnt in ((0x1000, 0x0000_0F80, 384), (0x2040, 0x8000_1FC0, 192)):
        await bench.wr(DMA_HOST, host)
        await bench.wr(DMA_DDR, ddr)
        await bench.wr(DMA_CNT, cnt)
        await bench.wr(DMA_CTL, 4)
        await bench.wr(DMA_CTL, 1)
        for _ in range(500):
            st = await bench.rd(DMA_STATUS)
            if st & 2:
                break
        assert st & 0xFC0000 == 0 and st & 2, f"DMA_STATUS {st:#x}"
        assert await bench.rd(DMA_COMPLETED) == cnt
        assert bench.mem.read_flat(ddr, cnt) == bench.dma.host_bytes(host, cnt), "DMA data in DDR differs"


@cocotb.test()
async def test_perf(dut):
    bench = Bench(dut, 4, REAL)
    await bench.start()
    rng = bench.rng
    nbeats = int(os.environ.get("PERF_BEATS", "3000"))
    n = 64 * nbeats
    va, vb = rand_vec(rng, n), rand_vec(rng, n)
    same = await bench.job(0x0100_0000, 0x0200_0000, n, 0x0300_0000, va, vb, "perf_same_dimm")
    opp = await bench.job(0x0100_0000, 0x0200_1000, n, 0x0300_0000, va, vb, "perf_opposite_dimm")
    dut._log.info(f"PERF beats/cycle same-DIMM {same['bpc']:.3f} opposite {opp['bpc']:.3f}")


async def fifo_monitor(dut, peak: dict) -> None:
    """Bench-only: each beat FIFO's words (RAM + read pipeline + prefetch) never exceed its 512 credits."""
    e = dut.u_engine
    fifos = {"fa0": e.u_fa0, "fa1": e.u_fa1, "fb0": e.u_fb0, "fb1": e.u_fb1}
    while True:
        await RisingEdge(dut.comp_clk)
        await ReadOnly()
        for k, f in fifos.items():
            occ = ((int(f.wptr.value) - int(f.rptr.value)) % 1024) + int(f.pf_credit_q.value)
            peak[k] = max(peak.get(k, 0), occ)
            assert occ <= 512, f"{k} holds {occ} words"


@cocotb.test()
async def test_stress(dut):
    """Skewed DIMMs (one slow, one fast) so the fast DIMM's FIFOs run into their credits; low ready; random sizes."""
    cfg = {"p_ready": 0.5, "rate": 1.0, "lat_min": 1, "lat_max": 30,
           0: {"lat_min": 300, "lat_max": 900, "rate": 2 / 3}, 1: {"p_ready": 0.9}}
    bench = Bench(dut, 5, cfg)
    await bench.start()
    peak: dict = {}
    cocotb.start_soon(fifo_monitor(dut, peak))
    rng = bench.rng
    for k, n in enumerate((64 * 1500 + 17, 64 * 900, 4096 * 3 + 5, 1, 64 * 1200 - 1)):
        a = rng.randrange(0, 1 << 18) * 128
        b = (a & ~0x1FFF) + 0x0400_0000 + (a & 0x1FFF) if k % 2 == 0 else rng.randrange(0, 1 << 18) * 128 + 0x0500_0000
        r = rng.randrange(1 << 24, 1 << 25) * 128
        await bench.job(a, b, n, r, rand_vec(rng, n), rand_vec(rng, n), f"stress{k}")
    dut._log.info(f"FIFO peak words {peak}")
    assert max(peak.values()) >= 400, f"the credits were never approached: {peak}"
