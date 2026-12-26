"""Port-level bench of ddr_dot_role (ddr_stream shell), written from the contract and spec/architecture.md only.

- shell_clk 10 ns from t = 0; comp_clk 5 ns started 1.5 ns later, so no comp edge ever coincides with a shell edge.
- The register bus (spec §2): a read is reg_read high for one shell cycle, answered by reg_rvalid within 1023 cycles;
  a stray reg_rvalid (no read waiting) fails the test at once.
- The shell's host DMA stream (as ip:vulcan/ip/host_image_load/tests' model): host reads of 64/128 bytes, one at a
  time, data frames of 128-bit beats; any violation fails at once.
- Two Avalon-MM DIMM models (comp_clk): commands held until ready, read data in order, readdatavalid never
  back-pressured. Port rules (read and write together, a command withdrawn or changed before ready) fail at once.
  The job's read and write rules (spec §6, §8: only the vectors' beats, each once per vector, one command per page with
  the page's beat count, increasing addresses per vector and DIMM, the one 24-byte result write after the last read
  beat) are recorded per job as `violations` (a READS test asserts there are none) or, with strict=True, fail at once.
- Python reference: exact integers.
Standard library only (no numpy).
"""

from __future__ import annotations

import array
import collections
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time

M64 = (1 << 64) - 1
FLAT = 1 << 32
NMAX = 8_388_608

# registers (spec §2)
MAGIC, ABI_VERSION, CONTROL, STATUS, STAGE_ADDR, STAGE_DATA, JOB_CYCLES = 0, 1, 2, 3, 4, 5, 7
DDR_A_BEATS, DDR_B_BEATS = 12, 13
DMA_HOST_ADDR, DMA_DDR_ADDR, DMA_BYTE_COUNT, DMA_CONTROL, DMA_STATUS, DMA_COMPLETED = 16, 17, 18, 19, 20, 21
A_ADDR, B_ADDR, N_REG, R_ADDR, REJECT_CAUSE, JOBS_DONE, STARTS_REJECTED = 32, 33, 34, 35, 36, 37, 38
DIAG = list(range(40, 48))
ST_BUSY, ST_DONE, ST_DMA_BUSY, ST_HREJ, ST_ONLINE = 0x1, 0x2, 0x4, 0x8, 0x10
DMA_DONE, DMA_ERRORS, DMA_REFUSED = 0x2, 0xFC0000, 1 << 22

LOW64B, HIGH64B = (1 << 64) - 1, ((1 << 64) - 1) << 64   # byteenable of a beat's lower / upper 64 bytes

# DIMM model configurations: p_ready, max_low (longest run of ready low), lat (min, max), p_data, max_gap
FAST = {"p_ready": 1.0, "max_low": 0, "lat": (8, 20), "p_data": 1.0, "max_gap": 0}
RANDOM = {"p_ready": 0.8, "max_low": 8, "lat": (10, 60), "p_data": 0.7, "max_gap": 8}
SLOW = {"p_ready": 0.6, "max_low": 16, "lat": (40, 120), "p_data": 0.1, "max_gap": 12}
BOARDLIKE = {"p_ready": 0.9, "max_low": 8, "lat": (100, 200), "p_data": 0.667, "max_gap": 6}
FAIR_LIMITS = {"max_low": 64, "lat": 400, "max_gap": 64}   # spec §6: the both-in-flight guarantee holds within these


def is_fair(cfg: dict) -> bool:
    return (cfg["p_ready"] >= 1.0 or cfg["max_low"] <= FAIR_LIMITS["max_low"]) and \
        cfg["lat"][1] <= FAIR_LIMITS["lat"] and (cfg["p_data"] >= 1.0 or cfg["max_gap"] <= FAIR_LIMITS["max_gap"])


def s64(v: int) -> int:
    v &= M64
    return v - (1 << 64) if v >> 63 else v


def dimm_of(x: int) -> tuple[int, int]:
    """Flat byte address -> (DIMM 0 = A / 1 = B, DIMM byte address) (spec §6)."""
    return (x >> 12) & 1, ((x >> 13) << 12) | (x & 0xFFF)


def flat_of(d: int, da: int) -> int:
    return ((da >> 12) << 13) | (d << 12) | (da & 0xFFF)


def vec_beats(x: int, n: int) -> tuple[int, int]:
    """The vector's flat beat numbers [b_first, b_last]."""
    return x // 128, (x + 2 * n - 1) // 128


def vec_cmds(x: int, n: int) -> dict[int, list[tuple[int, int, int]]]:
    """spec §6: per DIMM, in increasing address, (DIMM byte address, burstcount, index of its first beat in V)."""
    bf, bl = vec_beats(x, n)
    out = {0: [], 1: []}
    b = bf
    while b <= bl:
        e = min((b // 32) * 32 + 31, bl)
        d, da = dimm_of(b * 128)
        out[d].append((da, e - b + 1, b - bf))
        b = e + 1
    return out


def bit5_count(lo: int, hi: int, d: int) -> int:
    """How many beat numbers b in [lo, hi) have (b >> 5) & 1 == d."""
    def ones(x: int) -> int:
        return (x >> 6) * 32 + max(0, (x & 63) - 32)
    c1 = ones(hi) - ones(lo)
    return c1 if d else (hi - lo) - c1


def reference(a: list[int], b: list[int]) -> tuple[int, int, int]:
    dot = 0
    for x, y in zip(a, b):
        dot += x * y
    return dot & M64, sum(a) & M64, len(a)


def reject_cause(a: int, b: int, n: int, r: int, busy: bool, dma_busy: bool, online: bool) -> int:
    """spec §4, every operand the full 64-bit register value."""
    nv = 1 <= n <= NMAX
    c = 0
    c |= (n == 0) << 0
    c |= (n > NMAX) << 1
    c |= (a % 64 != 0) << 2
    c |= (b % 64 != 0) << 3
    c |= (r % 64 != 0) << 4
    c |= (a >= FLAT or (nv and a + 2 * n > FLAT)) << 5
    c |= (b >= FLAT or (nv and b + 2 * n > FLAT)) << 6
    c |= (r + 24 > FLAT) << 7
    c |= bool(busy) << 8
    c |= bool(dma_busy) << 9
    c |= (not online) << 10
    return c


def rand_values(rng: random.Random, n: int, kind: str = "rand") -> list[int]:
    if kind == "min":
        return [-32768] * n
    if kind == "max":
        return [32767] * n
    if kind == "ext":
        return [rng.choice((-32768, 32767, -32767, -1, 0, 1)) for _ in range(n)]
    g = rng.getrandbits
    out = [g(16) - 32768 for _ in range(n)]
    # every random vector holds both extremes when it is long enough
    if n >= 4:
        for _ in range(max(1, n // 64)):
            out[rng.randrange(n)] = rng.choice((-32768, 32767))
    return out


class Job:
    """What one accepted job must do at the ports."""

    def __init__(self, a: int, b: int, n: int, r: int, va: list[int], vb: list[int]) -> None:
        self.a, self.b, self.n, self.r = a, b, n, r
        self.va, self.vb = va, vb
        self.cmds = [vec_cmds(a, n), vec_cmds(b, n)]
        self.queues = [{d: collections.deque(self.cmds[v][d]) for d in (0, 1)} for v in (0, 1)]
        self.expect_beats = [sum(c for _da, c, _j in self.cmds[0][d]) + sum(c for _da, c, _j in self.cmds[1][d])
                             for d in (0, 1)]
        # beats each (DIMM, beat address) may be read: once per vector holding it
        self.allow: dict[tuple[int, int], int] = collections.Counter()
        for v, x in ((0, a), (1, b)):
            bf, bl = vec_beats(x, n)
            for fb in range(bf, bl + 1):
                self.allow[dimm_of(fb * 128)] += 1
        rd, rda = dimm_of(r)
        self.res_dimm, self.res_addr, self.res_off = rd, rda & ~127, r % 128
        self.res_be = ((1 << 24) - 1) << self.res_off
        self.want = reference(va, vb)
        self.violations: list[str] = []
        self.n_violations = 0
        self.n_outside = 0             # beats read outside the vectors (or more often than they hold them)
        self.first_read_cyc: int | None = None
        self.write_cyc: int | None = None
        self.accepted = [0, 0]
        self.returned = [0, 0]
        self.both_inflight = 0
        # FIFO lower-bound tracking (one-vector-per-command attribution)
        self.bfirst = [vec_beats(a, n)[0], vec_beats(b, n)[0]]
        self.nbeats = [vec_beats(a, n)[1] - vec_beats(a, n)[0] + 1, vec_beats(b, n)[1] - vec_beats(b, n)[0] + 1]
        self.got = [bytearray(self.nbeats[0]), bytearray(self.nbeats[1])]
        self.prefix = [0, 0]
        self.ret_vd = [[0, 0], [0, 0]]
        self.fifo_bound = [[0, 0], [0, 0]]
        # credit upper limit (spec §7: 512 credits per (vector, DIMM) FIFO, a k-beat command needs k free, a beat
        # the datapath takes gives one back; the datapath takes V's beats in V's order). From the ports: beats of
        # V's accepted commands on DIMM d, less the most the datapath can have taken (V's beats on d inside V's
        # returned prefix), can never exceed 512. Not judged when A == B (a command of A and one of B are the same).
        self.acc_vd = [[0, 0], [0, 0]]
        self.credit_max = [[0, 0], [0, 0]]
        self.credit_first: str | None = None

    def accepted_cmd(self, v: int, d: int, bc: int, edge: int) -> None:
        self.acc_vd[v][d] += bc
        taken_most = bit5_count(self.bfirst[v], self.bfirst[v] + self.prefix[v], d)
        out = self.acc_vd[v][d] - taken_most
        if out > self.credit_max[v][d]:
            self.credit_max[v][d] = out
        if out > 512 and self.credit_first is None:
            self.credit_first = (f"comp edge {edge}: {'AB'[v]}'s accepted read beats on DIMM {'AB'[d]} reached "
                                 f"{self.acc_vd[v][d]} while at most {taken_most} of them can have been taken by "
                                 f"the datapath ({'AB'[v]}'s returned prefix is {self.prefix[v]} beats): {out} "
                                 f"beats outstanding, more than the FIFO's 512 credits (spec §7)")

    def note(self, msg: str) -> None:
        self.n_violations += 1
        if len(self.violations) < 20:
            self.violations.append(msg)

    def returned_beat(self, v: int, j: int, d: int) -> None:
        if v is None or j is None or not (0 <= j < self.nbeats[v]):
            return
        self.got[v][j] = 1
        self.ret_vd[v][d] += 1
        p = self.prefix[v]
        while p < self.nbeats[v] and self.got[v][p]:
            p += 1
        self.prefix[v] = p
        # elements available of each vector: those wholly inside its returned prefix
        avail = []
        for vv, x in ((0, self.a), (1, self.b)):
            byte_end = (self.bfirst[vv] + self.prefix[vv]) * 128 - x
            avail.append(max(0, min(self.n, byte_end // 2)))
        k = min(avail)
        for vv, x in ((0, self.a), (1, self.b)):
            t = 0 if k == 0 else (x + 2 * (k - 1)) // 128 - self.bfirst[vv] + 1
            for dd in (0, 1):
                lb = self.ret_vd[vv][dd] - bit5_count(self.bfirst[vv], self.bfirst[vv] + t, dd)
                if lb > self.fifo_bound[vv][dd]:
                    self.fifo_bound[vv][dd] = lb


class Dimm:
    def __init__(self, idx: int, cfg: dict, rng: random.Random) -> None:
        self.idx, self.cfg, self.rng = idx, cfg, rng
        self.queue: collections.deque = collections.deque()   # [due, daddr, remaining, vec, j]
        self.held = None
        self.low_run = 0
        self.gap = 0
        self.ready = 0
        self.valid = 0
        self.valid_info = None
        self.beats_returned = 0       # every readdatavalid this DIMM drove, ever
        self.hold_off_until = 0       # extreme model: ready low until this cycle


class Bench:
    def __init__(self, dut, seed: int, cfg_a: dict | None = None, cfg_b: dict | None = None,
                 strict: bool = False, shell_latency: int = 4) -> None:
        self.dut = dut
        self.rng = random.Random(seed)
        self.seed = seed
        self.strict = strict
        self.mem: dict[tuple[int, int], bytearray] = {}
        self.dimms = [Dimm(0, cfg_a or RANDOM, random.Random(seed * 7 + 1)),
                      Dimm(1, cfg_b or RANDOM, random.Random(seed * 7 + 2))]
        self.jobs: collections.deque[Job] = collections.deque()
        self.done_jobs: list[Job] = []
        self.up_active: tuple[int, int] | None = None     # (flat DDR address, bytes) of the upload under way
        self.upload_writes = 0
        self.stray_writes: list[str] = []
        self.comp_cyc = 0
        self.shell_cyc = 0
        self.rd_window = False
        self.rvalid_pulses = 0
        self.answered = 0
        self._t_edge = -1
        # host DMA
        self.host_lines: dict[int, bytes] = {}
        self.shell_latency = shell_latency
        self.dma_cmds: list[tuple[int, int]] = []
        self.dma_busy_m = False
        self.dma_beats: list[dict] = []
        self.dma_cpl = False
        self.dma_wait = 0
        self.role_status_log = None
        self.armed = False             # models judge nothing until this test's reset was released

    # ------------------------------------------------------------------ start-up
    async def start(self) -> None:
        dut = self.dut
        for name in ("reg_read", "reg_write", "reg_addr", "reg_wdata", "amm_a_ready", "amm_a_readdatavalid",
                     "amm_b_ready", "amm_b_readdatavalid", "dma_cmd_ready", "dma_cpl_valid", "dma_cpl_error",
                     "dma_abort", "dma_tx_ready", "dma_rx_valid", "dma_rx_last", "dma_rx_data", "dma_rx_keep",
                     "amm_a_readdata", "amm_b_readdata"):
            getattr(dut, name).value = 0
        dut.shell_reset.value = 0
        dut.comp_reset.value = 0
        Clock(dut.shell_clk, 10, unit="ns").start()
        await Timer(1.5, unit="ns")
        Clock(dut.comp_clk, 5, unit="ns").start()
        cocotb.start_soon(self._comp_loop())
        cocotb.start_soon(self._shell_loop())
        await self.shell_cycles(2)
        dut.shell_reset.value = 1
        dut.comp_reset.value = 1
        await self.shell_cycles(10)
        dut.shell_reset.value = 0
        await self.shell_cycles(5)
        dut.comp_reset.value = 0
        self.armed = True
        await self.wait_status(ST_ONLINE, ST_ONLINE, 300, "ddr_online after reset")

    async def shell_cycles(self, n: int) -> None:
        for _ in range(n):
            await RisingEdge(self.dut.shell_clk)
        self._t_edge = get_sim_time("step")

    async def comp_cycles(self, n: int) -> None:
        for _ in range(n):
            await RisingEdge(self.dut.comp_clk)

    # ------------------------------------------------------------------ register bus
    async def _align(self) -> None:
        if get_sim_time("step") != self._t_edge:
            await RisingEdge(self.dut.shell_clk)
            self._t_edge = get_sim_time("step")

    async def reg_write(self, idx: int, value: int) -> int:
        """One write; returns the comp_clk edge count at the shell edge that sampled it."""
        dut = self.dut
        await self._align()
        dut.reg_write.value = 1
        dut.reg_addr.value = idx
        dut.reg_wdata.value = value & M64
        await RisingEdge(dut.shell_clk)
        cnt = self.comp_cyc
        dut.reg_write.value = 0
        self._t_edge = get_sim_time("step")
        return cnt

    async def reg_read_t(self, idx: int) -> tuple[int, int]:
        """One read; returns (value, comp_clk edge count at the shell edge that sampled the read)."""
        dut = self.dut
        await self._align()
        dut.reg_read.value = 1
        dut.reg_addr.value = idx
        self.rd_window = True
        await RisingEdge(dut.shell_clk)
        cnt = self.comp_cyc
        dut.reg_read.value = 0
        for _ in range(1023):
            await ReadOnly()
            if int(dut.reg_rvalid.value):
                v = int(dut.reg_rdata.value)
                self.answered += 1
                await RisingEdge(dut.shell_clk)
                self._t_edge = get_sim_time("step")
                self.rd_window = False
                return v, cnt
            await RisingEdge(dut.shell_clk)
        raise AssertionError(f"read of register {idx} not answered within 1023 shell_clk cycles "
                             f"(the board would read 0xBBBBBBBBBBBBBBBB)")

    async def reg_read(self, idx: int) -> int:
        return (await self.reg_read_t(idx))[0]

    async def wait_status(self, mask: int, value: int, most: int, what: str) -> int:
        st = 0
        for _ in range(most):
            st = await self.reg_read(STATUS)
            if st & mask == value:
                return st
        raise AssertionError(f"{what}: STATUS {st:#x} after {most} reads, waited for (STATUS & {mask:#x}) == "
                             f"{value:#x}")

    def check_bus(self) -> None:
        assert self.rvalid_pulses == self.answered, \
            f"reg_rvalid was high in {self.rvalid_pulses} cycles for {self.answered} answered reads " \
            f"(each read must be answered by exactly one reg_rvalid cycle)"

    # ------------------------------------------------------------------ shell loop: bus monitor + host DMA
    async def _shell_loop(self) -> None:
        dut, rng = self.dut, self.rng
        while True:
            await RisingEdge(dut.shell_clk)
            self.shell_cyc += 1
            dut.dma_cmd_ready.value = int(rng.random() < 0.7)
            rx = cpl = False
            if self.dma_busy_m:
                if self.dma_wait > 0:
                    self.dma_wait -= 1
                else:
                    if self.dma_beats and rng.random() >= 0.1:
                        bt = self.dma_beats[0]
                        dut.dma_rx_data.value = bt["data"]
                        dut.dma_rx_keep.value = 0xFFFF
                        dut.dma_rx_last.value = bt["last"]
                        rx = True
                    cpl = self.dma_cpl and not self.dma_beats and rng.random() >= 0.1
            dut.dma_rx_valid.value = int(rx)
            dut.dma_cpl_valid.value = int(cpl)
            dut.dma_cpl_error.value = 0
            dut.dma_abort.value = 0
            await ReadOnly()
            if not self.armed:
                continue
            if int(dut.reg_rvalid.value):
                self.rvalid_pulses += 1
                if not self.rd_window:
                    raise AssertionError(f"shell cycle {self.shell_cyc}: reg_rvalid high with no read waiting")
            if int(dut.shell_reset.value):
                continue
            if rx and self.dma_beats:
                if int(dut.dma_rx_ready.value):
                    self.dma_beats.pop(0)
                else:
                    raise AssertionError("dma_rx_ready low inside a host DMA frame")
            if cpl and int(dut.dma_cpl_ready.value):
                self.dma_cpl = False
            if self.dma_busy_m and not (self.dma_beats or self.dma_cpl):
                self.dma_busy_m = False
            if int(dut.dma_tx_valid.value):
                raise AssertionError(f"shell cycle {self.shell_cyc}: dma_tx_valid high (the role never sends "
                                     f"data to the host)")
            if int(dut.dma_cmd_valid.value) and int(dut.dma_cmd_ready.value):
                addr, n = int(dut.dma_cmd_addr.value), int(dut.dma_cmd_bytes.value)
                if self.up_active is None:
                    raise AssertionError(f"host DMA command {addr:#x}/{n} with no upload started by the host")
                if self.dma_busy_m:
                    raise AssertionError(f"host read {addr:#x} taken while the previous one is unresolved")
                if int(dut.dma_cmd_write.value) or n not in (64, 128) or addr % n:
                    raise AssertionError(f"bad host read {addr:#x}/{n} (write {int(dut.dma_cmd_write.value)})")
                self.dma_cmds.append((addr, n))
                data = self.host_read(addr, n)
                nb = n // 16
                self.dma_beats = [{"data": int.from_bytes(data[16 * i:16 * i + 16], "little"),
                                   "last": int(i == nb - 1)} for i in range(nb)]
                self.dma_cpl = True
                self.dma_wait = rng.randint(1, self.shell_latency)
                self.dma_busy_m = True

    def host_read(self, addr: int, n: int) -> bytes:
        out = b""
        for a in range(addr, addr + n, 64):
            if a not in self.host_lines:
                raise AssertionError(f"host read of {a:#x}: no host data there (outside the upload's source)")
            out += self.host_lines[a]
        return out

    # ------------------------------------------------------------------ comp loop: two DIMMs
    async def _comp_loop(self) -> None:
        dut = self.dut
        ports = [(dut.amm_a_ready, dut.amm_a_read, dut.amm_a_write, dut.amm_a_address, dut.amm_a_burstcount,
                  dut.amm_a_byteenable, dut.amm_a_writedata, dut.amm_a_readdata, dut.amm_a_readdatavalid),
                 (dut.amm_b_ready, dut.amm_b_read, dut.amm_b_write, dut.amm_b_address, dut.amm_b_burstcount,
                  dut.amm_b_byteenable, dut.amm_b_writedata, dut.amm_b_readdata, dut.amm_b_readdatavalid)]
        while True:
            await RisingEdge(dut.comp_clk)
            self.comp_cyc += 1
            cyc = self.comp_cyc
            for dm, p in zip(self.dimms, ports):
                c = dm.cfg
                if cyc < dm.hold_off_until:
                    r = 0
                elif c["p_ready"] >= 1.0:
                    r = 1
                else:
                    r = int(dm.rng.random() < c["p_ready"] or dm.low_run >= c["max_low"])
                dm.low_run = 0 if r else dm.low_run + 1
                dm.ready = r
                p[0].value = r
                v = 0
                if dm.queue and dm.queue[0][0] <= cyc:
                    if c["p_data"] >= 1.0 or dm.rng.random() < c["p_data"] or dm.gap >= c["max_gap"]:
                        v = 1
                if v:
                    q = dm.queue[0]
                    beat = self.mem.get((dm.idx, q[1]))
                    p[7].value = int.from_bytes(beat, "little") if beat is not None else 0
                    dm.valid_info = (q[3], q[4])
                    q[1] += 128
                    q[2] -= 1
                    if q[4] is not None:
                        q[4] += 1
                    if q[2] == 0:
                        dm.queue.popleft()
                    dm.gap = 0
                else:
                    if dm.queue and dm.queue[0][0] <= cyc:
                        dm.gap += 1
                    dm.valid_info = None
                if v != dm.valid:
                    p[8].value = v
                dm.valid = v
            await ReadOnly()
            if int(dut.comp_reset.value) or not self.armed:
                for dm in self.dimms:
                    dm.held = None
                continue
            job = self.jobs[0] if self.jobs else None
            for dm, p in zip(self.dimms, ports):
                d = dm.idx
                if dm.valid:
                    dm.beats_returned += 1
                    if job is not None:
                        job.returned[d] += 1
                        job.returned_beat(dm.valid_info[0], dm.valid_info[1], d)
                rd, wr = int(p[1].value), int(p[2].value)
                if rd and wr:
                    raise AssertionError(f"comp cycle {cyc}: DIMM {'AB'[d]}: amm read and write high together")
                if not (rd or wr):
                    if dm.held is not None:
                        raise AssertionError(f"comp cycle {cyc}: DIMM {'AB'[d]}: command {dm.held} withdrawn "
                                             f"before amm_ready")
                    continue
                addr, bc = int(p[3].value), int(p[4].value)
                cur = (rd, addr, bc, int(p[5].value) if wr else 0)
                if dm.held is not None and dm.held != cur:
                    raise AssertionError(f"comp cycle {cyc}: DIMM {'AB'[d]}: command changed before amm_ready: "
                                         f"{dm.held} -> {cur}")
                if not dm.ready:
                    dm.held = cur
                    continue
                dm.held = None
                if rd:
                    self._accept_read(job, dm, addr, bc, cyc + 1)
                else:
                    self._accept_write(job, dm, addr, bc, cur[3], int(p[6].value), cyc + 1)
            if job is not None and job.accepted[0] > job.returned[0] and job.accepted[1] > job.returned[1]:
                job.both_inflight += 1

    def set_models(self, cfg_a: dict, cfg_b: dict) -> None:
        """Change the DIMM models between jobs (no job running)."""
        assert not self.jobs, "set_models with a job running"
        self.dimms[0].cfg, self.dimms[1].cfg = cfg_a, cfg_b

    def _violation(self, job: Job | None, msg: str) -> None:
        if job is None or self.strict:
            raise AssertionError(msg)
        job.note(msg)

    def _accept_read(self, job: Job | None, dm: Dimm, addr: int, bc: int, edge: int) -> None:
        d = dm.idx
        name = "AB"[d]
        if job is None:
            raise AssertionError(f"comp edge {edge}: DIMM {name}: read {addr:#x} x{bc} with no job accepted "
                                 f"(idle, an upload or a refused start)")
        if self.up_active is not None:
            raise AssertionError(f"comp edge {edge}: DIMM {name}: read during an upload")
        if job.first_read_cyc is None:
            job.first_read_cyc = edge
        if job.write_cyc is not None:
            raise AssertionError(f"comp edge {edge}: DIMM {name}: read after the job's result write")
        lat = dm.rng.randint(*dm.cfg["lat"])
        vec = j = None
        ok_shape = 1 <= bc <= 32 and addr % 128 == 0 and (addr & 0xFFF) // 128 + bc <= 32
        if not ok_shape:
            self._violation(job, f"comp edge {edge}: DIMM {name}: read {addr:#x} burstcount {bc}: not 128-byte "
                                 f"aligned, burstcount outside 1..32, or across a 4 KiB page")
            bc = max(1, min(bc, 32))
        else:
            for v in (0, 1):
                qd = job.queues[v][d]
                if qd and qd[0][0] == addr and qd[0][1] == bc:
                    vec, j = v, qd[0][2]
                    qd.popleft()
                    job.accepted_cmd(v, d, bc, edge)
                    break
            if vec is None:
                heads = [job.queues[v][d][0][:2] if job.queues[v][d] else None for v in (0, 1)]
                self._violation(job, f"comp edge {edge}: DIMM {name}: read {addr:#x} burstcount {bc} is not the "
                                     f"next command of spec §6 on this DIMM (next of A: {heads[0]}, of B: "
                                     f"{heads[1]}, as (DIMM address, burstcount))")
        for k in range(bc):
            key = (d, addr + 128 * k)
            if job.allow.get(key, 0) <= 0:
                job.n_outside += 1
                self._violation(job, f"comp edge {edge}: DIMM {name}: beat {addr + 128 * k:#x} (flat "
                                     f"{flat_of(d, addr + 128 * k):#x}) is outside A[0..N-1]/B[0..N-1] or read more "
                                     f"often than the vectors hold it")
            else:
                job.allow[key] -= 1
        job.accepted[d] += bc
        dm.queue.append([edge + lat, addr, bc, vec, j])

    def _accept_write(self, job: Job | None, dm: Dimm, addr: int, bc: int, be: int, data: int, edge: int) -> None:
        d = dm.idx
        name = "AB"[d]
        raw = data.to_bytes(128, "little")
        if self.up_active is not None:
            x0, cnt = self.up_active
            fx = flat_of(d, addr)
            if addr % 128 or bc != 1 or be not in (LOW64B, HIGH64B, LOW64B | HIGH64B):
                raise AssertionError(f"comp edge {edge}: DIMM {name}: loader write {addr:#x} burstcount {bc} "
                                     f"byteenable {be:#x}")
            for half in (0, 1):
                if be >> (64 * half) & 1:
                    hx = fx + 64 * half
                    if not (x0 <= hx < x0 + cnt):
                        raise AssertionError(f"comp edge {edge}: loader write of flat {hx:#x} outside the upload "
                                             f"[{x0:#x}, {x0 + cnt:#x})")
                    beat = self.mem.setdefault((d, addr), bytearray(128))
                    beat[64 * half:64 * half + 64] = raw[64 * half:64 * half + 64]
            self.upload_writes += 1
            return
        if job is None or job.write_cyc is not None:
            raise AssertionError(f"comp edge {edge}: DIMM {name}: write {addr:#x} burstcount {bc} byteenable "
                                 f"{be:#x} with no job's result write due")
        if (d, addr, bc, be) != (job.res_dimm, job.res_addr, 1, job.res_be):
            self._violation(job, f"comp edge {edge}: DIMM {name}: write {addr:#x} burstcount {bc} byteenable "
                                 f"{be:#x}; the result write is DIMM {'AB'[job.res_dimm]} {job.res_addr:#x} "
                                 f"burstcount 1 byteenable {job.res_be:#x} (the 24 bytes at R = {job.r:#x})")
        if any(job.queues[v][dd] for v in (0, 1) for dd in (0, 1)) or job.returned != job.expect_beats:
            self._violation(job, f"comp edge {edge}: result write before the last read beat returned (beats "
                                 f"returned A {job.returned[0]}, B {job.returned[1]}, the vectors have "
                                 f"{job.expect_beats})")
        beat = self.mem.setdefault((d, addr), bytearray(128))
        for i in range(128):
            if be >> i & 1:
                beat[i] = raw[i]
        job.write_cyc = edge
        self.done_jobs.append(self.jobs.popleft())

    # ------------------------------------------------------------------ DDR contents
    def mem_write_flat(self, x: int, data: bytes) -> None:
        for i in range(0, len(data)):
            fx = x + i
            d, da = dimm_of(fx)
            beat = self.mem.setdefault((d, da & ~127), bytearray(128))
            beat[fx & 127] = data[i]

    def mem_read_flat(self, x: int, n: int) -> bytes:
        out = bytearray()
        for i in range(n):
            d, da = dimm_of(x + i)
            beat = self.mem.get((d, da & ~127))
            out.append(beat[(x + i) & 127] if beat is not None else 0)
        return bytes(out)

    def fill_beats(self, x: int, nbytes: int) -> None:
        """Nonzero random filler in every beat of [x, x + nbytes) not yet in memory."""
        for fb in range(x // 128, (x + nbytes - 1) // 128 + 1):
            d, da = dimm_of(fb * 128)
            if (d, da) not in self.mem:
                self.mem[(d, da)] = bytearray(self.rng.randint(1, 255) for _ in range(128))

    def place(self, x: int, values: list[int]) -> None:
        self.fill_beats(x, 2 * len(values))
        arr = array.array("h", values)
        if sys.byteorder != "little":
            arr.byteswap()
        raw = arr.tobytes()
        # write whole beats at once
        i = 0
        while i < len(raw):
            fx = x + i
            d, da = dimm_of(fx)
            beat = self.mem[(d, da & ~127)]
            o = fx & 127
            k = min(128 - o, len(raw) - i)
            beat[o:o + k] = raw[i:i + k]
            i += k

    def vector_image(self, x: int, values: list[int]) -> tuple[int, bytes]:
        """The beat-aligned bytes of the vector's beats as they are in memory after place()."""
        bf, bl = vec_beats(x, len(values))
        return bf * 128, self.mem_read_flat(bf * 128, (bl - bf + 1) * 128)

    # ------------------------------------------------------------------ host DMA upload through the loader
    def host_load(self, host: int, data: bytes) -> None:
        assert host % 64 == 0 and len(data) % 64 == 0
        for o in range(0, len(data), 64):
            self.host_lines[host + o] = bytes(data[o:o + 64])

    async def upload_start(self, host: int, ddr: int, count: int) -> None:
        self.up_active = (ddr, count)
        self.dma_cmds = []
        await self.reg_write(DMA_CONTROL, 0x4)
        await self.reg_write(DMA_HOST_ADDR, host)
        await self.reg_write(DMA_DDR_ADDR, ddr)
        await self.reg_write(DMA_BYTE_COUNT, count)
        await self.reg_write(DMA_CONTROL, 0x1)

    async def upload_finish(self, ddr: int, data: bytes, what: str) -> None:
        count = len(data)
        st = 0
        for _ in range(20 * count // 16 + 2000):
            st = await self.reg_read(DMA_STATUS)
            if st & DMA_DONE:
                break
        else:
            raise AssertionError(f"{what}: DMA_STATUS {st:#x}: upload of {count} bytes to {ddr:#x} never done")
        assert st & DMA_ERRORS == 0, f"{what}: DMA_STATUS {st:#x}: error bits set for a legal upload of {count} " \
                                     f"bytes to {ddr:#x}"
        comp = await self.reg_read(DMA_COMPLETED)
        assert comp == count, f"{what}: DMA_COMPLETED {comp}, expected {count}"
        self.up_active = None
        got = self.mem_read_flat(ddr, count)
        if got != data:
            i = next(k for k in range(count) if got[k] != data[k])
            raise AssertionError(f"{what}: after the upload DDR flat {ddr + i:#x} holds {got[i]:#04x}, the host "
                                 f"sent {data[i]:#04x}")

    async def upload(self, host: int, ddr: int, data: bytes, what: str = "upload") -> None:
        self.host_load(host, data)
        for o in range(0, len(data), 4 << 20):
            chunk = data[o:o + (4 << 20)]
            await self.upload_start(host + o, ddr + o, len(chunk))
            await self.upload_finish(ddr + o, chunk, what)

    # ------------------------------------------------------------------ jobs
    def prepare(self, a: int, b: int, n: int, r: int, va: list[int], vb: list[int] | None) -> Job:
        """Put the vectors (A == B when vb is None) and a poisoned result beat into memory."""
        self.place(a, va)
        if vb is None:
            vb = va
            assert a == b
        else:
            self.place(b, vb)
        rd, rda = dimm_of(r)
        if (rd, rda & ~127) not in self.mem:
            self.mem[(rd, rda & ~127)] = bytearray(self.rng.randint(1, 255) for _ in range(128))
        return Job(a, b, n, r, va, vb)

    async def write_params(self, a: int, b: int, n: int, r: int) -> None:
        await self.reg_write(A_ADDR, a)
        await self.reg_write(B_ADDR, b)
        await self.reg_write(N_REG, n)
        await self.reg_write(R_ADDR, r)

    def poll_budget(self, job: Job) -> int:
        beats = sum(job.expect_beats)
        slow = max((1.0 / max(dm.cfg["p_data"], 0.05)) for dm in self.dimms)
        return 3000 + int(beats * slow) + max(dm.cfg["lat"][1] for dm in self.dimms)

    async def start_job(self, job: Job, control: int = 1) -> int:
        """Register the job's expectations and write CONTROL; returns the comp edge count at the start's edge."""
        self.jobs.append(job)
        job.res_before = bytes(self.mem[(job.res_dimm, job.res_addr)])
        return await self.reg_write(CONTROL, control)

    async def wait_done(self, job: Job, what: str) -> tuple[int, int]:
        """Poll STATUS until done; returns (STATUS, comp edge count at the edge that sampled the first done)."""
        for _ in range(self.poll_budget(job)):
            st, cnt = await self.reg_read_t(STATUS)
            if st & ST_DONE:
                assert job.write_cyc is not None and job.write_cyc <= cnt, \
                    f"{what}: STATUS.done read at comp edge {cnt} before the result write was accepted " \
                    f"(write at {job.write_cyc})"
                return st, cnt
        raise AssertionError(f"{what}: no STATUS.done within {self.poll_budget(job)} STATUS reads (beats returned "
                             f"A {job.returned[0]}, B {job.returned[1]} of {job.expect_beats}; result written: "
                             f"{job.write_cyc is not None})")

    async def read_mailbox(self) -> list[int]:
        await self.reg_write(STAGE_ADDR, 0)
        return [await self.reg_read(STAGE_DATA) for _ in range(3)]

    async def finish_job(self, job: Job, t_s: int, what: str) -> dict:
        """After the start: wait done, read everything the host sees of the job."""
        st, t_d = await self.wait_done(job, what)
        info = {"status": st, "t_s": t_s, "t_d": t_d, "M": t_d - t_s}
        info["mailbox"] = await self.read_mailbox()
        info["job_cycles"] = await self.reg_read(JOB_CYCLES)
        info["beats"] = [await self.reg_read(DDR_A_BEATS), await self.reg_read(DDR_B_BEATS)]
        info["block"] = self.mem_read_flat(job.r - job.res_off, 128)
        info["lower"] = (job.write_cyc - job.first_read_cyc) if job.first_read_cyc is not None else None
        self.check_bus()
        return info

    async def run_job(self, a: int, b: int, n: int, r: int, va: list[int], vb: list[int] | None,
                      what: str) -> tuple[Job, dict]:
        job = self.prepare(a, b, n, r, va, vb)
        await self.write_params(a, b, n, r)
        t_s = await self.start_job(job)
        info = await self.finish_job(job, t_s, what)
        return job, info

    # ------------------------------------------------------------------ checks shared by the modules
    def check_results(self, job: Job, info: dict, what: str) -> None:
        dot, sa, cnt = job.want
        names = ("dot product", "sum(A)", "elements consumed")
        for k, (got, want) in enumerate(zip(info["mailbox"], job.want)):
            assert got == want, f"{what}: mailbox word {k} ({names[k]}) {got:#018x} ({s64(got)}), expected " \
                                f"{want:#018x} ({s64(want)}) for N={job.n} A={job.a:#x} B={job.b:#x}"
        o = job.res_off
        blk = info["block"]
        for k in range(3):
            got = int.from_bytes(blk[o + 8 * k:o + 8 * k + 8], "little")
            assert got == job.want[k], f"{what}: DDR result block +{8 * k} ({names[k]}) {got:#018x} ({s64(got)}), " \
                                       f"expected {job.want[k]:#018x} ({s64(job.want[k])}) at R={job.r:#x}, N={job.n}"
        before = job.res_before
        for i in range(128):
            if not (o <= i < o + 24):
                assert blk[i] == before[i], f"{what}: byte {i} of the result beat (R={job.r:#x}) changed from " \
                                            f"{before[i]:#04x} to {blk[i]:#04x}: only the 24 result bytes are written"
        assert info["status"] & ST_BUSY == 0, f"{what}: STATUS {info['status']:#x} has busy with done"

    def check_reads(self, job: Job, info: dict, what: str, fair: bool | None = None) -> None:
        assert not job.n_violations, f"{what}: {job.n_violations} DDR rule violation(s) (spec §6/§8); first: " \
                                     f"{job.violations[0]}"
        assert job.write_cyc is not None, f"{what}: no result write"
        if job.a != job.b:
            assert job.credit_first is None, f"{what}: {job.credit_first}"
        for d in (0, 1):
            assert job.returned[d] == job.expect_beats[d], \
                f"{what}: DIMM {'AB'[d]} returned {job.returned[d]} beats in the job, the vectors hold " \
                f"{job.expect_beats[d]} there"
            assert info["beats"][d] == job.returned[d], \
                f"{what}: DDR_{'AB'[d]}_BEATS {info['beats'][d]}, but DIMM {'AB'[d]} returned {job.returned[d]} " \
                f"read beats in this job (N={job.n} A={job.a:#x} B={job.b:#x})"
        if fair is None:
            fair = all(is_fair(dm.cfg) for dm in self.dimms)
        if fair and min(job.expect_beats) >= 64:
            assert job.both_inflight > 0, \
                f"{what}: no comp_clk cycle with reads in flight on both DIMMs (A {job.expect_beats[0]} beats, " \
                f"B {job.expect_beats[1]} beats to read, spec §6 requires one when both are >= 64)"

    def check_job_cycles(self, job: Job, info: dict, what: str) -> None:
        jc, lo, m = info["job_cycles"], info["lower"], info["M"]
        assert lo is not None, f"{what}: the job issued no read"
        assert jc >= lo, f"{what}: JOB_CYCLES {jc} < {lo}, the comp_clk cycles from the first read command " \
                         f"accepted (edge {job.first_read_cyc}) to the result write accepted (edge {job.write_cyc})"
        assert jc <= m, f"{what}: JOB_CYCLES {jc} > {m}, the comp_clk edges after the CONTROL.start write " \
                        f"(comp edge {info['t_s']}) up to the STATUS read that first showed done (comp edge " \
                        f"{info['t_d']})"


def region(k: int) -> int:
    """The k-th 64 MiB region for vectors (k = 0..55)."""
    return 0x0400_0000 * (k + 1)


def result_addr(rng: random.Random, k: int) -> int:
    """A result block for case k, above the vector regions: either half of a beat, either DIMM."""
    return 0xF000_0000 + 0x2000 * k + 0x1000 * (k % 2) + 64 * rng.randrange(2)


async def run_case(bench: Bench, k: int, n: int, kind: str, vkind: str = "rand", what: str = "") -> tuple:
    a, b = placement(bench.rng, kind, n, region(k))
    r = result_addr(bench.rng, k)
    va = rand_values(bench.rng, n, vkind)
    what = what or f"case {k}: N={n} {kind} {vkind}"
    if b is None:
        what += f" A=B={a:#x} R={r:#x}"
        job, info = await bench.run_job(a, a, n, r, va, None, what)
    else:
        what += f" A={a:#x} B={b:#x} R={r:#x}"
        vb = rand_values(bench.rng, n, vkind)
        job, info = await bench.run_job(a, b, n, r, va, vb, what)
    return job, info, what


def placement(rng: random.Random, kind: str, n: int, base: int) -> tuple[int, int]:
    """A, B flat addresses for a placement kind, inside a region of 64 MiB at base (64 MiB aligned)."""
    span = ((2 * n + 4095) // 4096 + 2) * 4096
    if kind == "same":          # both from a DIMM A page start
        return base, base + 2 * ((span + 8191) // 8192) * 8192
    if kind == "diff":          # A from a DIMM A page start, B from a DIMM B page start
        return base, base + 2 * ((span + 8191) // 8192) * 8192 + 4096
    if kind == "half":          # both half-beat starts, on different DIMMs
        return base + 64, base + 2 * ((span + 8191) // 8192) * 8192 + 4096 + 64 + 128 * rng.randrange(31)
    if kind == "halfA":         # A half-beat, B beat-aligned mid-page
        return base + 4096 + 64 + 128 * rng.randrange(31), base + 2 * ((span + 8191) // 8192) * 8192 + 128 * 7
    if kind == "offs":          # random 64-aligned offsets inside a page
        return base + 64 * rng.randrange(64), base + 2 * ((span + 8191) // 8192) * 8192 + 64 * rng.randrange(128)
    if kind == "eq":
        return base + 64 * rng.randrange(2) + 128 * rng.randrange(32), None
    raise ValueError(kind)
