"""Shared bench of the dotprod_role tests (the Verifier's), written from the contract and spec/architecture.md.

Everything drives and reads the top's ports only:
- Bus: the shell's register bus (shell_clk). One-cycle reg_read / reg_write strobes; reads answered in order by
  reg_rvalid; a reg_rvalid with no read outstanding, or a read unanswered within 1023 cycles, fails the test. A poll
  mode reads one register every shell_clk cycle.
- Ddr: both DIMM ports (amm_a, amm_b, comp_clk): Avalon-MM, 1024-bit beats, burstcount 1..32, random ready and
  stalls, variable in-order read latency, readdatavalid throttled like a DIMM, byte enables; 2 GiB per DIMM, a DIMM
  byte address past 2^31 aliases to the low memory (as the board); sparse. It fails the test at once on a burst that
  crosses a 4 KiB page, a burstcount outside 1..32, an unaligned address, a beat outside the job's vector beats (or
  read more often than the vectors hold it), and any byte written outside what the test allows.
- DmaShell: the shell's DMA stream (dma_*), adapted from the library's published model
  (ip:vulcan/ip/host_image_load/tests/test_host_image_load.py, class Shell): host reads only, one outstanding.

Flat DDR address X lives on DIMM X[12] at DIMM byte {X[31:13], X[11:0]} (the board's spec).
"""

from __future__ import annotations

import hashlib
import random
import struct
from collections import Counter, deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import Event, ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time

FLAT = 1 << 32
DIMM_BYTES = 1 << 31
PAGE = 4096
BEAT = 128
MAXN = 8 * 1024 * 1024
M64 = (1 << 64) - 1
ROLE_ID = 0xD0710016
ROLE_VERSION = 0x0001_0000

MAGIC, ABI_VERSION, CONTROL, STATUS, STAGE_ADDR, STAGE_DATA = 0, 1, 2, 3, 4, 5
JOB_CYCLES, REJECT_CAUSE, JOBS_STARTED, JOBS_DONE = 7, 8, 9, 10
DDR_A_BEATS, DDR_B_BEATS, STARTS_REFUSED = 12, 13, 14
DMA_HOST_ADDR, DMA_DDR_ADDR, DMA_BYTE_COUNT, DMA_CONTROL, DMA_STATUS, DMA_COMPLETED = 16, 17, 18, 19, 20, 21
DIAGS = (24, 25, 26, 27, 28, 29)
JOB_A_ADDR, JOB_B_ADDR, JOB_N, JOB_R_ADDR = 32, 33, 34, 35     # aliases of mailbox words 0..3 (spec section 3)
REG_NAMES = {0: "MAGIC", 1: "ABI_VERSION", 2: "CONTROL", 3: "STATUS", 4: "STAGE_ADDR", 5: "STAGE_DATA",
             7: "JOB_CYCLES", 8: "REJECT_CAUSE", 9: "JOBS_STARTED", 10: "JOBS_DONE", 12: "DDR_A_BEATS",
             13: "DDR_B_BEATS", 14: "STARTS_REFUSED", 16: "DMA_HOST_ADDR", 17: "DMA_DDR_ADDR",
             18: "DMA_BYTE_COUNT", 19: "DMA_CONTROL", 20: "DMA_STATUS", 21: "DMA_COMPLETED",
             24: "DIAG_A_RD_WAIT", 25: "DIAG_B_RD_WAIT", 26: "DIAG_A_IDLE", 27: "DIAG_B_IDLE", 28: "DIAG_WAIT_A",
             29: "DIAG_WAIT_B", 32: "JOB_A_ADDR", 33: "JOB_B_ADDR", 34: "JOB_N", 35: "JOB_R_ADDR"}

ST_BUSY, ST_DONE, ST_DMA_BUSY, ST_REJECT, ST_ONLINE = 0x1, 0x2, 0x4, 0x8, 0x10
CTL_START, CTL_CLEAR = 0x1, 0x2
DMA_START, DMA_CLEAR = 0x1, 0x4
DMA_ST_BUSY, DMA_ST_DONE, DMA_ST_ERRORS = 0x1, 0x2, 0xFC0000
DMA_E_REFUSED = 1 << 22
RESULT_BE = (1 << 24) - 1
HALF_LO, HALF_HI = (1 << 64) - 1, ((1 << 64) - 1) << 64

DDR_CFG = {"p_ready": 0.85, "p_valid": 0.7, "lat_min": 8, "lat_max": 60, "p_stall": 0.01, "stall_max": 40}
HEAVY_DDR = {"p_ready": 0.3, "p_valid": 0.4, "lat_min": 50, "lat_max": 300, "p_stall": 0.02, "stall_max": 150}
DMA_CFG = {"p_cmd_ready": 0.7, "p_gap": 0.1, "latency": 20}


def now_ns() -> float:
    return get_sim_time("ns")


def nbeats(n: int) -> int:
    return (n + 63) // 64


def dimm_of(x: int) -> tuple[int, int]:
    """Flat byte X -> (DIMM, DIMM byte address)."""
    return (x >> 12) & 1, ((x >> 13) << 12) | (x & 0xFFF)


def flat_of(d: int, da: int) -> int:
    return ((da >> 12) << 13) | (d << 12) | (da & 0xFFF)


def vector_keys(addr: int, n: int) -> list[tuple[int, int]]:
    """The (DIMM, DIMM beat address) of each beat of a vector of n int16 at flat addr (128-byte aligned)."""
    return [dimm_of(addr + BEAT * i) for i in range(nbeats(n))]


def s64(x: int) -> int:
    x &= M64
    return x - (1 << 64) if x >> 63 else x


def reject_cause(A: int, B: int, N: int, R: int, busy: bool = False, dma_busy: bool = False,
                 online: bool = True) -> int:
    """REJECT_CAUSE as spec/architecture.md section 3 defines each bit, over the 64-bit mailbox words."""
    nv = 1 <= N <= MAXN
    nb = nbeats(N) if nv else 0
    c = 0
    c |= 1 if N == 0 else 0
    c |= 2 if N > MAXN else 0
    c |= 4 if A & 0x7F else 0
    c |= 8 if B & 0x7F else 0
    c |= 16 if R & 0x7F else 0
    c |= 32 if (A >> 32) or (nv and (A & 0xFFFFFFFF) + BEAT * nb > FLAT) else 0
    c |= 64 if (B >> 32) or (nv and (B & 0xFFFFFFFF) + BEAT * nb > FLAT) else 0
    c |= 128 if (R >> 32) or (R & 0xFFFFFFFF) + BEAT > FLAT else 0
    c |= 256 if busy else 0
    c |= 512 if dma_busy else 0
    c |= 1024 if not online else 0
    return c


EXTREMES = (-32768, 32767, -32767, -1, 1)


def rand_vals(rng: random.Random, n: int, p_ext: float = 0.15) -> list[int]:
    return [rng.choice(EXTREMES) if rng.random() < p_ext else rng.randint(-32768, 32767) for _ in range(n)]


def nonzero_vals(rng: random.Random, n: int) -> list[int]:
    """Nonzero int16 (half of them -32768 or 32767): the data past a vector's end, which must never be summed."""
    out = []
    for _ in range(n):
        v = rng.choice((-32768, 32767)) if rng.random() < 0.5 else rng.randint(-32768, 32767)
        out.append(v or 12345)
    return out


def pack16(vals: list[int]) -> bytes:
    return struct.pack(f"<{len(vals)}h", *vals)


class Job:
    """One job: A, B, N, R and the data; its reference result and the beats it must read."""

    def __init__(self, name: str, A: int, B: int, N: int, R: int, avals: list[int], bvals: list[int]):
        assert len(avals) == N and len(bvals) == N
        self.name, self.A, self.B, self.N, self.R = name, A, B, N, R
        self.avals, self.bvals = avals, bvals
        self.dot = sum(a * b for a, b in zip(avals, bvals))
        self.suma = sum(avals)
        assert abs(self.dot) < 1 << 63 and abs(self.suma) < 1 << 63
        self.result = struct.pack("<qqq", self.dot, self.suma, N)
        self.keys = vector_keys(A, N) + vector_keys(B, N)
        self.a_beats = sum(1 for d, _ in self.keys if d == 0)
        self.b_beats = len(self.keys) - self.a_beats
        self.rkey = (dimm_of(R)[0], dimm_of(R)[1])

    def __str__(self) -> str:
        return f"job {self.name} (A {self.A:#x}, B {self.B:#x}, N {self.N}, R {self.R:#x})"


def make_job(rng: random.Random, name: str, A: int, B: int, N: int, R: int, a=None, b=None,
             same: bool = False) -> Job:
    avals = [a] * N if isinstance(a, int) else (a if a is not None else rand_vals(rng, N))
    if same:
        bvals = avals
    else:
        bvals = [b] * N if isinstance(b, int) else (b if b is not None else rand_vals(rng, N))
    return Job(name, A, B, N, R, avals, bvals)


class Mem:
    """Sparse DDR: (DIMM, DIMM beat address) -> bytearray(128); a beat never written holds a nonzero background."""

    def __init__(self) -> None:
        self.beats: dict[tuple[int, int], bytearray] = {}

    @staticmethod
    def background(key: tuple[int, int]) -> bytes:
        h = hashlib.blake2b(f"{key[0]}:{key[1]:x}".encode(), digest_size=64).digest()
        return h + hashlib.blake2b(h, digest_size=64).digest()

    def beat(self, key: tuple[int, int]) -> bytearray:
        b = self.beats.get(key)
        if b is None:
            b = self.beats[key] = bytearray(self.background(key))
        return b

    def get(self, key: tuple[int, int]) -> bytes:
        b = self.beats.get(key)
        return bytes(b) if b is not None else self.background(key)

    def write_flat(self, x: int, data: bytes) -> None:
        off = 0
        while off < len(data):
            a = x + off
            n = min(BEAT - a % BEAT, len(data) - off)
            d, da = dimm_of(a)
            b = self.beat((d, da & ~(BEAT - 1)))
            b[da % BEAT:da % BEAT + n] = data[off:off + n]
            off += n

    def read_flat(self, x: int, n: int) -> bytes:
        out = bytearray()
        while len(out) < n:
            a = x + len(out)
            k = min(BEAT - a % BEAT, n - len(out))
            d, da = dimm_of(a)
            out += self.get((d, da & ~(BEAT - 1)))[da % BEAT:da % BEAT + k]
        return bytes(out)


def compare_mem(actual: Mem, expected: Mem, what: str) -> None:
    if actual.beats == expected.beats:
        return
    for k in sorted(set(actual.beats) | set(expected.beats)):
        got, want = actual.get(k), expected.get(k)
        if got != want:
            j = next(i for i in range(BEAT) if got[i] != want[i])
            raise AssertionError(
                f"{what}: DDR differs from the expected image at flat {flat_of(k[0], k[1]) + j:#x} (DIMM "
                f"{'AB'[k[0]]} byte {k[1] + j:#x}): {got[j]:#04x}, expected {want[j]:#04x}; that beat reads "
                f"{got[:32].hex()}..., expected {want[:32].hex()}...")


class _Op:
    __slots__ = ("kind", "idx", "value", "edge", "comp", "latency", "ev", "poll")

    def __init__(self, kind: str, idx: int, value: int = 0) -> None:
        self.kind, self.idx, self.value = kind, idx, value
        self.edge = self.comp = self.latency = None
        self.ev = Event()
        self.poll = None


class _Poll:
    def __init__(self, idx: int, until, limit: int) -> None:
        self.idx, self.until, self.limit = idx, until, limit
        self.issued = self.answered = 0
        self.hit: _Op | None = None
        self.responses: list[_Op] = []
        self.active = True
        self.ev = Event()


class Bus:
    """The register bus in shell_clk; the only driver of reg_*."""

    def __init__(self, bench) -> None:
        dut = bench.dut
        self.b = bench
        self.h_read, self.h_write, self.h_addr, self.h_wdata = dut.reg_read, dut.reg_write, dut.reg_addr, dut.reg_wdata
        self.h_rvalid, self.h_rdata = dut.reg_rvalid, dut.reg_rdata
        self.q: deque[_Op] = deque()
        self.out: deque[_Op] = deque()
        self.signal: list = []
        self.poll_st: _Poll | None = None
        self.edge = 0
        self.armed = False
        self.latencies: Counter = Counter()
        for h in (self.h_read, self.h_write, self.h_addr, self.h_wdata):
            h.value = 0

    def submit(self, kind: str, idx: int, value: int = 0) -> _Op:
        op = _Op(kind, idx, value & M64)
        self.q.append(op)
        return op

    async def write(self, idx: int, value: int) -> _Op:
        op = self.submit("w", idx, value)
        await op.ev.wait()
        return op

    async def read_op(self, idx: int) -> _Op:
        op = self.submit("r", idx)
        await op.ev.wait()
        return op

    async def read(self, idx: int) -> int:
        return (await self.read_op(idx)).value

    async def poll(self, idx: int, until, limit: int) -> _Poll:
        """Read idx every shell_clk cycle (after the ops already queued) until until(value) or limit reads."""
        st = _Poll(idx, until, limit)
        self.poll_st = st
        await st.ev.wait()
        return st

    async def run(self) -> None:
        driven: _Op | None = None
        busy = False
        while True:
            await RisingEdge(self.b.dut.shell_clk)
            self.edge += 1
            if driven is not None:
                driven.edge, driven.comp = self.edge, self.b.comp_n
                if driven.kind == "w":
                    self.signal.append(driven)
                else:
                    self.out.append(driven)
            for op in self.signal:
                op.ev.set()
            self.signal = []
            driven = None
            st = self.poll_st
            if self.q:
                driven = self.q.popleft()
            elif st is not None and st.active and st.issued < st.limit:
                driven = _Op("r", st.idx)
                driven.poll = st
                st.issued += 1
            if driven is not None:
                self.h_addr.value = driven.idx
                if driven.kind == "w":
                    self.h_wdata.value = driven.value
                    self.h_write.value, self.h_read.value = 1, 0
                else:
                    self.h_read.value, self.h_write.value = 1, 0
                busy = True
            elif busy:
                self.h_read.value, self.h_write.value = 0, 0
                busy = False
            await ReadOnly()
            if not self.armed:
                continue
            if int(self.h_rvalid.value):
                if not self.out:
                    raise AssertionError(
                        f"shell_clk edge {self.edge} ({now_ns():.1f} ns): reg_rvalid high with no read outstanding "
                        f"(each read is answered by exactly one cycle of reg_rvalid)")
                op = self.out.popleft()
                op.value = int(self.h_rdata.value)
                op.latency = self.edge - op.edge + 1
                self.latencies[op.latency] += 1
                p = op.poll
                if p is None:
                    self.signal.append(op)
                elif p.active:
                    p.answered += 1
                    p.responses.append(op)
                    if p.until(op.value):
                        p.hit, p.active = op, False
                        self.signal.append(p)
                    elif p.answered >= p.limit:
                        p.active = False
                        self.signal.append(p)
            if self.out and self.edge - self.out[0].edge + 1 > 1023:
                o = self.out[0]
                raise AssertionError(
                    f"read of register {o.idx} ({REG_NAMES.get(o.idx, 'unlisted')}) sampled at shell_clk edge "
                    f"{o.edge} not answered (reg_rvalid) within 1023 cycles (the board's read timeout)")


class Port:
    def __init__(self, dut, name: str, d: int) -> None:
        p = f"amm_{name}_"
        self.name, self.d = name.upper(), d
        self.ready, self.read, self.write = getattr(dut, p + "ready"), getattr(dut, p + "read"), getattr(dut, p + "write")
        self.address, self.burstcount = getattr(dut, p + "address"), getattr(dut, p + "burstcount")
        self.byteenable, self.writedata = getattr(dut, p + "byteenable"), getattr(dut, p + "writedata")
        self.readdata, self.readdatavalid = getattr(dut, p + "readdata"), getattr(dut, p + "readdatavalid")
        self.q: deque = deque()            # (ready_at, memory key) of each beat owed, in request order
        self.last_ready = 0
        self.held = None
        self.stall = 0
        self.rdy = 0
        self.rdy_drv = -1
        self.rv_drv = -1
        self.returned = 0                  # beats returned since the job was armed
        self.reads = self.writes = 0       # commands accepted since mark()
        self.ready.value = 0
        self.readdatavalid.value = 0
        self.readdata.value = 0


class Ddr:
    """Both DIMM ports on comp_clk; also counts comp_clk edges (bench.comp_n)."""

    def __init__(self, bench, rng: random.Random, cfg: dict) -> None:
        self.b, self.rng, self.cfg = bench, rng, cfg
        # per-port overrides: cfg["a"] / cfg["b"] (a slow DIMM beside a fast one)
        self.pcfg = [{**cfg, **cfg.get("a", {})}, {**cfg, **cfg.get("b", {})}]
        self.on_return = None              # callable(memory key) per returned beat, or None
        dut = bench.dut
        self.ports = [Port(dut, "a", 0), Port(dut, "b", 1)]
        self.mem = bench.actual
        self.allowed_reads: Counter = Counter()
        self.allowed_writes: dict[tuple[int, int], int] = {}
        self.result_key = None
        self.result_edge = None
        self.armed = False
        self.both_busy = 0

    def arm(self, reads: Counter, writes: dict, result_key=None) -> None:
        self.allowed_reads = Counter(reads)
        self.allowed_writes = dict(writes)
        self.result_key, self.result_edge = result_key, None
        for p in self.ports:
            p.returned = 0

    def disarm(self) -> None:
        self.arm(Counter(), {})

    def mark(self) -> None:
        for p in self.ports:
            p.reads = p.writes = 0

    def commands(self) -> int:
        return sum(p.reads + p.writes for p in self.ports)

    def unread(self) -> list:
        return [k for k, v in self.allowed_reads.items() if v > 0]

    def summary(self) -> str:
        return ", ".join(f"DIMM {p.name}: {p.returned} beats returned, {len(p.q)} owed" for p in self.ports) + \
            f", {sum(self.allowed_reads.values())} vector beats not yet requested"

    async def run(self) -> None:
        dut, rng = self.b.dut, self.rng
        clk, rst = dut.comp_clk, dut.comp_reset
        while True:
            await RisingEdge(clk)
            self.b.comp_n += 1
            n = self.b.comp_n
            for p in self.ports:
                c = self.pcfg[p.d]
                give = True
                if p.stall > 0:
                    p.stall -= 1
                    r, give = 0, False
                elif rng.random() < c["p_stall"]:
                    p.stall = rng.randint(1, c["stall_max"])
                    r, give = 0, False
                else:
                    r = int(rng.random() < c["p_ready"])
                if r != p.rdy_drv:
                    p.ready.value = r
                    p.rdy_drv = r
                p.rdy = r
                v = 0
                if give and p.q and p.q[0][0] <= n and rng.random() < c["p_valid"]:
                    _, key = p.q.popleft()
                    p.readdata.value = int.from_bytes(self.mem.get(key), "little")
                    p.returned += 1
                    if self.on_return is not None:
                        self.on_return(key)
                    v = 1
                if v != p.rv_drv:
                    p.readdatavalid.value = v
                    p.rv_drv = v
            await ReadOnly()
            if int(rst.value):
                for p in self.ports:
                    p.q.clear()
                    p.held = None
                continue
            if not self.armed:
                continue
            for p in self.ports:
                self._sample(p, n)
            if self.ports[0].q and self.ports[1].q:
                self.both_busy += 1

    def _where(self, p: Port, edge: int) -> str:
        return f"DIMM {p.name} (amm_{p.name.lower()}), comp_clk edge {edge} ({now_ns():.1f} ns)"

    def _sample(self, p: Port, n: int) -> None:
        rd, wr = int(p.read.value), int(p.write.value)
        if not rd and not wr:
            if p.held is not None:
                raise AssertionError(f"{self._where(p, n)}: a {p.held[0]} command withdrawn before ready accepted it")
            return
        if rd and wr:
            raise AssertionError(f"{self._where(p, n)}: read and write asserted together")
        addr, cnt = int(p.address.value), int(p.burstcount.value)
        if wr:
            be = int(p.byteenable.value)
            cur = ("write", addr, cnt, be)
        else:
            cur = ("read", addr, cnt)
        if p.held is not None and p.held != cur:
            raise AssertionError(f"{self._where(p, n)}: command changed before ready accepted it: {p.held} -> {cur}")
        if not p.rdy:
            p.held = cur
            return
        p.held = None
        edge = n + 1
        if rd:
            self._read(p, addr, cnt, edge)
        else:
            self._write(p, addr, cnt, be, int(p.writedata.value), edge)

    def _read(self, p: Port, addr: int, cnt: int, edge: int) -> None:
        w = self._where(p, edge)
        if not 1 <= cnt <= 32:
            raise AssertionError(f"{w}: read burstcount {cnt} at {addr:#x}, outside 1..32")
        if addr % BEAT:
            raise AssertionError(f"{w}: read address {addr:#x} not a multiple of 128")
        if addr % PAGE + BEAT * cnt > PAGE:
            raise AssertionError(f"{w}: read burst of {cnt} beats at DIMM byte {addr:#x} crosses a 4 KiB page "
                                 f"(ends at {addr + BEAT * cnt:#x})")
        for k in range(cnt):
            a = addr + BEAT * k
            key = (p.d, a)
            if self.allowed_reads[key] <= 0:
                what = "past 2 GiB of the DIMM (aliases to the low memory)" if a >= DIMM_BYTES else \
                    f"flat {flat_of(p.d, a):#x}"
                raise AssertionError(f"{w}: read of DIMM byte {a:#x} ({what}), beat {k} of a {cnt}-beat burst at "
                                     f"{addr:#x}: not a beat of the job's vectors, or read more often than they "
                                     f"hold it (or no job runs)")
            self.allowed_reads[key] -= 1
        c = self.pcfg[p.d]
        lat = self.rng.randint(c["lat_min"], c["lat_max"])
        ready_at = max(edge + lat, p.last_ready)
        p.last_ready = ready_at
        for k in range(cnt):
            p.q.append((ready_at, (p.d, (addr + BEAT * k) % DIMM_BYTES)))
        p.reads += 1

    def _write(self, p: Port, addr: int, cnt: int, be: int, data: int, edge: int) -> None:
        w = self._where(p, edge)
        if cnt != 1:
            raise AssertionError(f"{w}: write burstcount {cnt} at {addr:#x} (every write is a single beat)")
        if addr % BEAT:
            raise AssertionError(f"{w}: write address {addr:#x} not a multiple of 128")
        key = (p.d, addr)
        allowed = self.allowed_writes.get(key, 0)
        if be & ~allowed:
            bad = be & ~allowed
            j = (bad & -bad).bit_length() - 1
            raise AssertionError(f"{w}: write at DIMM byte {addr:#x} (flat {flat_of(p.d, addr % DIMM_BYTES):#x}) "
                                 f"byteenable {be:#x}: byte {j} may not be written (allowed mask {allowed:#x}; a "
                                 f"job writes only the 24 result bytes at R)")
        raw = data.to_bytes(BEAT, "little")
        b = self.mem.beat((p.d, addr % DIMM_BYTES))
        if be == (1 << BEAT) - 1:
            b[:] = raw
        else:
            m = be
            while m:
                j = (m & -m).bit_length() - 1
                b[j] = raw[j]
                m &= m - 1
        p.writes += 1
        if key == self.result_key:
            self.result_edge = edge


class Host:
    """Host memory for the DMA stream: bytes the test put, else random per 64-byte line."""

    def __init__(self, rng: random.Random) -> None:
        self.rng, self.lines = rng, {}

    def put(self, addr: int, data: bytes) -> None:
        assert addr % 64 == 0 and len(data) % 64 == 0
        for o in range(0, len(data), 64):
            self.lines[addr + o] = bytes(data[o:o + 64])

    def read(self, addr: int, n: int) -> bytes:
        out = b""
        for a in range(addr, addr + n, 64):
            if a not in self.lines:
                self.lines[a] = self.rng.randbytes(64)
            out += self.lines[a]
        return out


def dma_commands(host: int, count: int) -> list[tuple[int, int]]:
    """The host reads of a transfer (the library's rule): 128 bytes on a 128-byte boundary when 128 are left, else 64."""
    out, a, left = [], host, count
    while left > 0:
        n = 128 if a % 128 == 0 and left >= 128 else 64
        out.append((a, n))
        a, left = a + n, left - n
    return out


class DmaShell:
    """The shell's DMA stream (host reads), from the library's published model (test_host_image_load.py, Shell),
    without its fault injection: takes host read commands (random ready), returns each command's frame of 128-bit
    beats (random gaps) and its completion; a shell_reset edge drops the command in flight."""

    def __init__(self, dut, host: Host, rng: random.Random, cfg: dict) -> None:
        self.dut, self.host, self.rng, self.cfg = dut, host, rng, cfg
        self.errors: list[str] = []
        self.reset()
        for name in ("dma_cmd_ready", "dma_cpl_valid", "dma_cpl_error", "dma_abort", "dma_rx_valid", "dma_rx_last",
                     "dma_tx_ready"):
            getattr(dut, name).value = 0
        dut.dma_rx_data.value = 0
        dut.dma_rx_keep.value = 0

    def reset(self) -> None:
        self.cmds: list[tuple[int, int]] = []
        self.busy = False
        self.beats: list[dict] = []
        self.cpl = self.cpl_first = False
        self.wait = 0

    def start_command(self, addr: int, n: int) -> None:
        self.cmds.append((addr, n))
        data = self.host.read(addr, n)
        nb = n // 16
        self.beats = [{"data": int.from_bytes(data[16 * i:16 * i + 16], "little"), "keep": 0xFFFF,
                       "last": int(i == nb - 1)} for i in range(nb)]
        self.cpl, self.cpl_first = True, self.rng.random() < 0.2
        self.wait = self.rng.randint(1, self.cfg["latency"])
        self.busy = True

    async def run(self) -> None:
        dut, rng, c = self.dut, self.rng, self.cfg
        while True:
            await RisingEdge(dut.shell_clk)
            dut.dma_cmd_ready.value = int(rng.random() < c["p_cmd_ready"])
            rx = cpl = False
            if self.busy:
                if self.wait > 0:
                    self.wait -= 1
                else:
                    if self.beats and rng.random() >= c["p_gap"]:
                        b = self.beats[0]
                        dut.dma_rx_data.value, dut.dma_rx_keep.value = b["data"], b["keep"]
                        dut.dma_rx_last.value = b["last"]
                        rx = True
                    cpl = self.cpl and (self.cpl_first or not self.beats) and rng.random() >= c["p_gap"]
            dut.dma_rx_valid.value = int(rx)
            dut.dma_cpl_valid.value = int(cpl)
            dut.dma_cpl_error.value = 0
            await ReadOnly()
            if int(dut.shell_reset.value):
                self.reset()
                continue
            if rx and self.beats:
                if int(dut.dma_rx_ready.value):
                    self.beats.pop(0)
                else:
                    self.errors.append(f"{now_ns():.1f} ns: dma_rx_ready low inside a frame")
            if cpl and int(dut.dma_cpl_ready.value):
                self.cpl = False
            if self.busy and not (self.beats or self.cpl):
                self.busy = False
            if int(dut.dma_cmd_valid.value) and int(dut.dma_cmd_ready.value):
                addr, n = int(dut.dma_cmd_addr.value), int(dut.dma_cmd_bytes.value)
                if self.busy:
                    self.errors.append(f"{now_ns():.1f} ns: host read {addr:#x} taken while the previous one is "
                                       f"unresolved")
                if int(dut.dma_cmd_write.value) or n not in (64, 128) or addr % n:
                    self.errors.append(f"{now_ns():.1f} ns: bad host read {addr:#x}/{n} "
                                       f"(write {int(dut.dma_cmd_write.value)})")
                else:
                    self.start_command(addr, n)
            if int(dut.dma_tx_valid.value):
                self.errors.append(f"{now_ns():.1f} ns: dma_tx_valid asserted")


def write_masks(x: int, count: int) -> dict:
    """The byte-enable mask of every beat a host transfer of count bytes at flat x writes (64-byte lines)."""
    m: dict = {}
    for off in range(0, count, 64):
        d, da = dimm_of(x + off)
        key = (d, da & ~(BEAT - 1))
        m[key] = m.get(key, 0) | (HALF_HI if da & 64 else HALF_LO)
    return m


class JobRun:
    def __init__(self, job: Job, start: _Op, poll: _Poll, d: int, returned: tuple[int, int]) -> None:
        self.job, self.start, self.poll = job, start, poll
        self.cs, self.r, self.d = start.comp, poll.hit.comp, d
        self.returned = returned


class Bench:
    def __init__(self, dut, seed: int, ddr_cfg: dict | None = None, dma_cfg: dict | None = None) -> None:
        self.dut, self.seed = dut, seed
        self.rng = random.Random(seed)
        self.ddr_cfg = {**DDR_CFG, **(ddr_cfg or {})}
        self.dma_cfg = {**DMA_CFG, **(dma_cfg or {})}
        self.actual, self.expected = Mem(), Mem()
        self.comp_n = 0

    async def start(self, release_comp: bool = True) -> None:
        dut = self.dut
        dut.shell_reset.value = 0
        dut.comp_reset.value = 0
        self.bus = Bus(self)
        self.ddr = Ddr(self, random.Random(self.seed + 1), self.ddr_cfg)
        self.host = Host(random.Random(self.seed + 2))
        self.shell = DmaShell(dut, self.host, random.Random(self.seed + 3), self.dma_cfg)
        cocotb.start_soon(Clock(dut.shell_clk, 10, unit="ns").start())
        await Timer(1500, unit="ps")
        cocotb.start_soon(Clock(dut.comp_clk, 5, unit="ns").start())
        cocotb.start_soon(self.bus.run())
        cocotb.start_soon(self.ddr.run())
        cocotb.start_soon(self.shell.run())
        await self.shell_cycles(2)
        dut.shell_reset.value = 1
        dut.comp_reset.value = 1
        await self.shell_cycles(10)
        dut.shell_reset.value = 0
        self.bus.armed = True
        self.ddr.armed = True
        await self.comp_cycles(10)
        if release_comp:
            dut.comp_reset.value = 0
            await self.wait_online()

    async def shell_cycles(self, n: int) -> None:
        for _ in range(n):
            await RisingEdge(self.dut.shell_clk)

    async def comp_cycles(self, n: int) -> None:
        for _ in range(n):
            await RisingEdge(self.dut.comp_clk)

    async def wait_online(self) -> None:
        p = await self.bus.poll(STATUS, lambda v: v & ST_ONLINE, 300)
        last = p.responses[-1].value if p.responses else None
        assert p.hit is not None, f"STATUS.ddr_online never read 1 within 300 shell_clk cycles after comp_reset " \
                                  f"fell (last STATUS {last})"

    async def write(self, idx: int, value: int) -> _Op:
        return await self.bus.write(idx, value)

    async def read(self, idx: int) -> int:
        return await self.bus.read(idx)

    async def set_mailbox(self, A: int, B: int, N: int, R: int, via: str = "mailbox") -> None:
        """The job's parameters: through STAGE_ADDR/STAGE_DATA (the host's mailbox path), or through registers
        32..35 (`via="alias"`, the path the board vectors use)."""
        if via == "alias":
            for idx, v in zip((JOB_A_ADDR, JOB_B_ADDR, JOB_N, JOB_R_ADDR), (A, B, N, R)):
                await self.write(idx, v)
            return
        await self.write(STAGE_ADDR, 0)
        for v in (A, B, N, R):
            await self.write(STAGE_DATA, v)

    async def read_words(self, first: int, n: int) -> list[int]:
        await self.write(STAGE_ADDR, first)
        return [await self.read(STAGE_DATA) for _ in range(n)]

    def check_models(self) -> None:
        assert not self.shell.errors, "DMA stream model: " + "; ".join(self.shell.errors[:4])

    def compare(self, what: str) -> None:
        compare_mem(self.actual, self.expected, what)

    def put(self, x: int, data: bytes) -> None:
        """Backdoor: the same bytes into the model's memory and the expected image."""
        self.actual.write_flat(x, data)
        self.expected.write_flat(x, data)

    def layout(self, job: Job, before: int = 1, after: int = 2) -> list[tuple[int, bytes]]:
        """The regions (flat address, bytes) a job's DDR holds before it runs, in the order to write them: around
        each vector a nonzero beat before and `after` beats after it (where DDR has room), its last beat filled past
        N with nonzero int16; then the vectors; then the result beat's poison."""
        rng = self.rng
        regions = []
        bodies = []
        for addr, vals in ((job.A, job.avals), (job.B, job.bvals)):
            nb = nbeats(job.N)
            if before and addr >= BEAT * before:
                regions.append((addr - BEAT * before, pack16(nonzero_vals(rng, 64 * before))))
            k = min(after, (FLAT - (addr + BEAT * nb)) // BEAT)
            if k > 0:
                regions.append((addr + BEAT * nb, pack16(nonzero_vals(rng, 64 * k))))
            bodies.append((addr, pack16(list(vals) + nonzero_vals(rng, 64 * nb - job.N))))
        for k in job.keys:
            assert k != job.rkey, f"{job}: the result beat overlaps a vector beat (not a case of this bench)"
        if job.A == job.B:
            bodies = bodies[:1]
        poison = bytes(rng.randint(1, 255) for _ in range(BEAT))
        return regions + bodies + [(job.R, poison)]

    async def begin_job(self, job: Job, layout: bool = True, clear: bool = True, control: int = CTL_START,
                        via: str = "mailbox") -> _Op:
        """Lay the job's DDR out, allow its reads and its result write, write the parameters, (clear,) and queue the
        start write; returns the start's op (its edge and comp count are set once it is sampled)."""
        if layout:
            for x, data in self.layout(job):
                self.put(x, data)
        self.ddr.arm(Counter(job.keys), {job.rkey: RESULT_BE}, job.rkey)
        await self.set_mailbox(job.A, job.B, job.N, job.R, via)
        if clear:
            await self.write(CONTROL, CTL_CLEAR)
        return self.bus.submit("w", CONTROL, control)

    async def run_job(self, job: Job, layout: bool = True, clear: bool = True, limit: int | None = None,
                      polls_check=None, control: int = CTL_START, via: str = "mailbox") -> JobRun:
        """One job as the host runs it; checks what FUNC requires and returns the edges COUNTERS needs."""
        start = await self.begin_job(job, layout, clear, control, via)
        return await self.finish_job(job, start, limit, polls_check)

    async def finish_job(self, job: Job, start: _Op, limit: int | None = None, polls_check=None,
                         reject_set: bool = False) -> JobRun:
        """Read STATUS every cycle until done; check STATUS, the result write and every byte of DDR."""
        limit = limit or 3000 + 60 * nbeats(job.N)
        stop = ST_DONE if reject_set else ST_DONE | ST_REJECT
        p = await self.bus.poll(STATUS, lambda v: v & stop, limit)
        if p.hit is None:
            last = p.responses[-1].value if p.responses else None
            raise AssertionError(f"{job}: no STATUS read returned done (or host_reject) in {limit} shell_clk cycles "
                                 f"of reads after the start (last STATUS {last}); DDR: {self.ddr.summary()}")
        v = p.hit.value
        if v & ST_REJECT and not reject_set:
            cause = await self.read(REJECT_CAUSE)
            raise AssertionError(f"{job}: STATUS {v:#x} after a valid start: host_reject set (the start refused, "
                                 f"or host_reject not cleared by an accepted start), REJECT_CAUSE {cause:#x}")
        for op in p.responses:
            assert not (op.value & ST_BUSY and op.value & ST_DONE), \
                f"{job}: STATUS read {op.value:#x} at shell_clk edge {op.edge}: busy and done both set"
        assert not v & ST_BUSY, f"{job}: STATUS {v:#x} with done: busy still set"
        if polls_check is not None:
            polls_check(p)
        d = self.ddr.result_edge
        assert d is not None, f"{job}: STATUS.done read set (shell_clk edge {p.hit.edge}) but no write to the result " \
                              f"beat was accepted at the DIMM port"
        assert d <= p.hit.comp, f"{job}: STATUS.done read set at comp edge count {p.hit.comp}, before the result " \
                                f"write was accepted (comp edge {d})"
        left = self.ddr.unread()
        assert not left, f"{job}: done, but {len(left)} vector beats were never read, first at flat " \
                         f"{flat_of(*left[0]):#x}"
        for prt in self.ddr.ports:
            assert not prt.q, f"{job}: done with {len(prt.q)} read beats still owed on DIMM {prt.name}"
        self.expected.write_flat(job.R, job.result)
        self.compare(f"{job} after done (expected dot {job.dot}, sum(A) {job.suma}, count {job.N})")
        returned = (self.ddr.ports[0].returned, self.ddr.ports[1].returned)
        self.ddr.disarm()
        self.check_models()
        return JobRun(job, start, p, d, returned)

    async def counters(self) -> dict:
        regs = (JOB_CYCLES, DDR_A_BEATS, DDR_B_BEATS) + DIAGS
        out = {i: await self.read(i) for i in regs}
        w = await self.read_words(4, 3)
        out.update({"w4": w[0], "w5": w[1], "w6": w[2]})
        return out

    async def check_counters(self, run: JobRun, check_m: bool = True) -> dict:
        """COUNTERS on one job (spec section 7): JOB_CYCLES against M and the port's done edge; the beats exact.
        check_m: STATUS was read every cycle from the start on (else M is not the contract's)."""
        job = run.job
        c = await self.counters()
        jc, a, b = c[JOB_CYCLES], c[DDR_A_BEATS], c[DDR_B_BEATS]
        m = run.r - run.cs
        assert not check_m or jc >= m - 16,f"{job}: JOB_CYCLES {jc} < M - 16 = {m - 16} (M = {m} comp_clk edges from the shell " \
                             f"edge sampling the start write to the one sampling the first STATUS read with done)"
        s_lat = run.d - jc - run.cs
        assert 1 <= s_lat <= 4, \
            f"{job}: JOB_CYCLES {jc} puts the start edge {s_lat} comp_clk edges after the shell edge that sampled " \
            f"the start write (result write accepted at comp edge {run.d}, start write sampled after comp edge " \
            f"{run.cs}); spec sections 4 and 7: the count runs from the start edge, 1 to 4 comp edges after it, to " \
            f"the result write's acceptance"
        assert a == job.a_beats and b == job.b_beats, \
            f"{job}: DDR_A_BEATS {a}, DDR_B_BEATS {b}; expected {job.a_beats} and {job.b_beats} (2 x ceil(N/64) = " \
            f"{2 * nbeats(job.N)} beats, split by flat address bit 12)"
        assert (a, b) == run.returned, f"{job}: the DIMM ports returned {run.returned} beats, the counters say {(a, b)}"
        for i in DIAGS:
            assert c[i] <= jc, f"{job}: {REG_NAMES[i]} {c[i]} > JOB_CYCLES {jc}"
        c["m"], c["s_lat"], c["done_lat"] = m, s_lat, run.r - run.d
        cocotb.log.info(f"{job}: JOB_CYCLES {jc}, M {m}, M - JOB_CYCLES {m - jc}, start latency {s_lat}, done edge "
                        f"to the done read {run.r - run.d} comp edges, beats A {a} B {b}, diags "
                        f"{[c[i] for i in DIAGS]}")
        return c

    async def dma(self, host: int, ddr: int, count: int, see_busy: bool | None = None) -> None:
        """One host DMA transfer through the loader (DMA_* registers), checked: status, bytes, placement."""
        await self.dma_start(host, ddr, count, see_busy)
        await self.dma_finish(host, ddr, count)

    async def dma_start(self, host: int, ddr: int, count: int, see_busy: bool | None = None) -> None:
        self.shell.reset()
        self.ddr.arm(Counter(), write_masks(ddr, count))
        self.ddr.mark()
        await self.write(DMA_CONTROL, DMA_CLEAR)
        await self.write(DMA_HOST_ADDR, host)
        await self.write(DMA_DDR_ADDR, ddr)
        await self.write(DMA_BYTE_COUNT, count)
        for idx, want in ((DMA_HOST_ADDR, host), (DMA_DDR_ADDR, ddr), (DMA_BYTE_COUNT, count)):
            got = await self.read(idx)
            assert got == want, f"{REG_NAMES[idx]} (register {idx}) reads {got:#x}, written {want:#x}"
        await self.write(DMA_CONTROL, DMA_START)
        if see_busy is None:
            see_busy = count >= 1024
        if see_busy:
            p = await self.bus.poll(STATUS, lambda v: v & ST_DMA_BUSY, 16)
            assert p.hit is not None, f"DMA {count} bytes to {ddr:#x}: STATUS.dma_busy not read 1 within 16 cycles " \
                                      f"of the DMA start (last STATUS {p.responses[-1].value if p.responses else None})"

    async def dma_finish(self, host: int, ddr: int, count: int) -> None:
        limit = 2000 + (count // 64) * (self.dma_cfg["latency"] + 30)
        p = await self.bus.poll(DMA_STATUS, lambda v: v & DMA_ST_DONE, limit)
        assert p.hit is not None, f"DMA {count} bytes host {host:#x} -> DDR {ddr:#x}: DMA_STATUS never done in " \
                                  f"{limit} cycles"
        st = p.hit.value
        assert st == DMA_ST_DONE, f"DMA {count} bytes -> {ddr:#x}: DMA_STATUS {st:#x}, expected {DMA_ST_DONE:#x}"
        done_bytes = await self.read(DMA_COMPLETED)
        assert done_bytes == count, f"DMA -> {ddr:#x}: DMA_COMPLETED {done_bytes}, expected {count}"
        p = await self.bus.poll(STATUS, lambda v: not v & ST_DMA_BUSY, 8)
        assert p.hit is not None, f"DMA -> {ddr:#x}: STATUS.dma_busy still 1 8 cycles after DMA_STATUS done"
        assert self.shell.cmds == dma_commands(host, count), \
            f"DMA -> {ddr:#x}: host reads {self.shell.cmds[:3]}..., expected {dma_commands(host, count)[:3]}..."
        self.expected.write_flat(ddr, self.host.read(host, count))
        self.check_models()
        self.compare(f"DMA of {count} bytes host {host:#x} -> flat {ddr:#x} at done")
        self.ddr.disarm()

    async def dma_load(self, x: int, data: bytes, host: int) -> None:
        """Load bytes at flat x through the loader, in chunks of at most 4 MiB."""
        self.host.put(host, data)
        for off in range(0, len(data), 4 << 20):
            n = min(4 << 20, len(data) - off)
            await self.dma(host + off, x + off, n)

    async def expect_quiet(self, cycles: int, what: str) -> None:
        """No DDR read for `cycles` shell_clk cycles (the DDR model also fails at once on any read, and on any write
        the test does not allow)."""
        self.ddr.mark()
        await self.shell_cycles(cycles)
        reads = sum(p.reads for p in self.ddr.ports)
        assert reads == 0, f"{what}: {reads} DDR read commands"
