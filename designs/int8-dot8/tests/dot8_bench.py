"""Per-edge bus driver and cycle-level reference model of int8_dot8 (spec/architecture.md section 3).

Every step is one rising edge e of clk. The bench drives the inputs for e after the falling edge before it, waits
for ReadOnly, samples reg_rvalid / reg_rdata (what edge e samples), then applies edge e to the model.
"""
from collections import deque
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly

M64 = (1 << 64) - 1
M32 = (1 << 32) - 1
L = 6  # launch latency (R-5)
TIMEOUT = 1023

A_IDX, B_IDX, DOT_IDX, ACC_IDX, COUNT_IDX, CLEAR_IDX, STATUS_IDX = range(7)
NAMES = {0: "A", 1: "B", 2: "DOT", 3: "ACC", 4: "COUNT", 5: "CLEAR", 6: "STATUS"}
EXTREME_PAIRS = [(-128, -128), (-128, 127), (127, -128), (127, 127)]
SPECIAL = [-128, -127, -1, 0, 1, 126, 127]


def rname(i):
    return NAMES.get(i, f"unmapped[{i:#x}]")


def lanes(word):
    out = []
    for i in range(8):
        v = (word >> (8 * i)) & 0xFF
        out.append(v - 256 if v >= 128 else v)
    return out


def pack(vals):
    w = 0
    for i, v in enumerate(vals):
        assert -128 <= v <= 127
        w |= (v & 0xFF) << (8 * i)
    return w


def dot_of(a_word, b_word):
    """Exact signed dot product of the eight int8 lanes, as a 64-bit two's-complement word (R-13)."""
    return sum(x * y for x, y in zip(lanes(a_word), lanes(b_word))) & M64


def s64(v):
    return v - (1 << 64) if v >> 63 else v


def selfcheck_model():
    """Known answers, independent of the model's code path (spec R-13)."""
    def allv(x):
        return pack([x] * 8)
    cases = [
        (allv(-128), allv(-128), 0x20000),
        (allv(-128), allv(127), 0xFFFFFFFFFFFE0400),
        (allv(127), allv(-128), 0xFFFFFFFFFFFE0400),
        (allv(127), allv(127), 0x1F808),
        (pack([-128, 0, 0, 0, 0, 0, 0, 0]), pack([-128, 0, 0, 0, 0, 0, 0, 0]), 16384),
        (pack([0, 0, 0, 0, 0, 0, 0, 1]), pack([0, 0, 0, 0, 0, 0, 0, -1]), M64),
        (0x0102030405060708, 0x0101010101010101, 36),
    ]
    for a, b, want in cases:
        got = dot_of(a, b)
        assert got == want, f"reference model self-check: dot({a:#018x}, {b:#018x}) = {got:#x}, want {want:#x}"


def rand_lane(rng, p_special=0.4):
    if rng.random() < p_special:
        return rng.choice(SPECIAL)
    return rng.randint(-128, 127)


def rand_word(rng, p_special=0.4):
    return pack([rand_lane(rng, p_special) for _ in range(8)])


class Model:
    """Cycle-level reference of spec section 3 (R-2, R-4 .. R-9, R-11)."""

    def __init__(self):
        self.reset()
        self.launch_id = 0
        self.launches = []  # (id, t0, a, b, dot) of every launch since the test started

    def reset(self):
        self.a = 0
        self.b = 0
        self.dot = 0
        self.dot_src = None  # launch id that DOT shows
        self.acc = 0
        self.count = 0
        self.inflight = deque()  # [t0, dot, counted, id]
        self.last_clear = None
        self.counted_since_clear = 0

    def advance(self, t):
        """Complete every launch with t0 + L <= t (R-5), in launch order."""
        q = self.inflight
        while q and q[0][0] + L <= t:
            t0, d, counted, lid = q.popleft()
            self.dot = d
            self.dot_src = lid
            if counted:
                self.acc = (self.acc + d) & M64
                self.count = (self.count + 1) & M32

    def read(self, t, idx):
        """Expected value and an account of it for a read sampled at edge t (call after advance(t))."""
        if idx == A_IDX:
            return self.a, "A as last written"
        if idx == B_IDX:
            return self.b, "B as last written"
        if idx == DOT_IDX:
            if self.dot_src is None:
                return self.dot, "DOT: no launch completed since reset"
            _, t0, a, b, _ = self.launches[self.dot_src]
            return self.dot, (f"DOT of launch #{self.dot_src} at edge {t0} (A={a:#018x}, B={b:#018x}); "
                              f"in flight: {[x[0] for x in self.inflight]}")
        if idx == ACC_IDX:
            return self.acc, (f"ACC = {s64(self.acc)} over the completed launches since the last CLEAR "
                              f"(edge {self.last_clear}); in flight: {[x[0] for x in self.inflight]}")
        if idx == COUNT_IDX:
            return self.count, (f"COUNT of completed launches since the last CLEAR (edge {self.last_clear}); "
                                f"in flight: {[x[0] for x in self.inflight]}")
        if idx == STATUS_IDX:
            busy = 1 if self.inflight else 0
            return busy, f"STATUS.BUSY: launches in flight at edges {[x[0] for x in self.inflight]}"
        return 0, f"{rname(idx)} reads 0"

    def write(self, t, idx, data):
        if idx == A_IDX:
            self.a = data
        elif idx == B_IDX:
            self.b = data
            d = dot_of(self.a, data)
            lid = len(self.launches)
            self.launches.append((lid, t, self.a, data, d))
            self.inflight.append([t, d, True, lid])
        elif idx == CLEAR_IDX:
            self.acc = 0
            self.count = 0
            self.last_clear = t
            for x in self.inflight:
                x[2] = False
        # everything else ignored (R-3)


# Operations: one per edge.
def W(idx, data):
    return ("w", idx, data & M64)


def R(idx, tag=None):
    return ("r", idx, tag)


def N():
    return ("n",)


def RST():
    return ("x",)


class Bench:
    def __init__(self, dut, seed_name, strict=False):
        self.dut = dut
        self.rng = random.Random(seed_name)
        self.strict = strict
        self.model = Model()
        self.e = 0  # index of the edge being applied
        self.pending = deque()  # (t, idx, want, why, tag, dot_src)
        self.started = False
        self.expect_rvalid_zero = False
        self.prev_read = False  # a read was sampled at the previous edge (rst_n = 1)
        self.latencies = set()
        self.reads = 0
        self.answered = 0
        self.dropped = 0
        self.results = {}  # tag -> value read
        self.dot_reads = {}  # launch id -> number of DOT reads that showed it
        self.edge_of = {}  # tag -> edge the read was sampled at

    async def start(self):
        selfcheck_model()
        d = self.dut
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        Clock(d.clk, 10, unit="ns").start(start_high=False)
        await FallingEdge(d.clk)

    def _garbage(self, reset_edge):
        rng = self.rng
        d = self.dut
        if reset_edge:
            kind = rng.random()
            addr = rng.randint(0, 6) if rng.random() < 0.8 else rng.getrandbits(18)
            data = rng.randint(1, 7) if rng.random() < 0.4 else rng.getrandbits(64)
            d.reg_addr.value = addr
            d.reg_wdata.value = data
            d.reg_write.value = 1 if kind < 0.45 else 0
            d.reg_read.value = 1 if 0.45 <= kind < 0.8 else 0
        else:
            d.reg_addr.value = rng.getrandbits(18)
            d.reg_wdata.value = rng.getrandbits(64)
            d.reg_write.value = 0
            d.reg_read.value = 0

    async def step(self, op):
        d = self.dut
        kind = op[0]
        if kind == "w":
            d.rst_n.value = 1
            d.reg_write.value = 1
            d.reg_read.value = 0
            d.reg_addr.value = op[1]
            d.reg_wdata.value = op[2]
        elif kind == "r":
            d.rst_n.value = 1
            d.reg_write.value = 0
            d.reg_read.value = 1
            d.reg_addr.value = op[1]
            d.reg_wdata.value = self.rng.getrandbits(64)
        elif kind == "n":
            d.rst_n.value = 1
            self._garbage(False)
        elif kind == "x":
            d.rst_n.value = 0
            self._garbage(True)
        else:
            raise ValueError(op)
        await ReadOnly()
        rvalid = int(d.reg_rvalid.value)
        rdata = int(d.reg_rdata.value)
        e = self.e
        self._check_outputs(e, rvalid, rdata, kind == "x")
        m = self.model
        m.advance(e)
        if kind == "x":
            self.dropped += len(self.pending)
            self.pending.clear()
            m.reset()
            self.started = True
            self.expect_rvalid_zero = True
            self.prev_read = False
        else:
            self.expect_rvalid_zero = False
            if kind == "r":
                idx = op[1]
                want, why = m.read(e, idx)
                src = m.dot_src if idx == DOT_IDX else None
                self.pending.append((e, idx, want, why, op[2], src))
                self.reads += 1
                self.prev_read = True
            else:
                self.prev_read = False
                if kind == "w":
                    m.write(e, op[1], op[2])
        self.e += 1
        await FallingEdge(d.clk)

    def _check_outputs(self, e, rvalid, rdata, reset_edge):
        if not self.started:
            return
        if self.expect_rvalid_zero:
            assert rvalid == 0, (f"edge {e}: reg_rvalid = 1 in the cycle after a reset edge (edge {e - 1} sampled "
                                 f"rst_n = 0); R-11 wants 0 there")
        if self.strict:
            want_v = 1 if self.prev_read else 0
            assert rvalid == want_v, (
                f"edge {e}: reg_rvalid = {rvalid}, want {want_v} (R-1: rvalid exactly in the cycle after a read; "
                + (f"a read of {rname(self.pending[-1][1])} was sampled at edge {e - 1})" if self.prev_read
                   else f"no read was sampled at edge {e - 1})"))
        if rvalid:
            assert self.pending, (f"edge {e}: stray reg_rvalid pulse (reg_rdata {rdata:#018x}) with no read "
                                  f"unanswered")
            t, idx, want, why, tag, src = self.pending.popleft()
            lat = e - t
            self.latencies.add(lat)
            self.answered += 1
            assert rdata == want, (f"read of {rname(idx)} (index {idx}) sampled at edge {t}, answered at edge {e}: "
                                   f"read {rdata:#018x}, want {want:#018x} [{why}]")
            if tag is not None:
                self.results[tag] = rdata
                self.edge_of[tag] = t
            if idx == DOT_IDX and src is not None:
                self.dot_reads[src] = self.dot_reads.get(src, 0) + 1
        if self.pending:
            t0 = self.pending[0][0]
            assert e - t0 <= TIMEOUT, (f"edge {e}: read of {rname(self.pending[0][1])} sampled at edge {t0} still "
                                       f"unanswered after {e - t0} cycles (limit {TIMEOUT})")

    async def run(self, ops):
        for op in ops:
            await self.step(op)

    async def reset(self, n=3):
        for _ in range(n):
            await self.step(RST())

    async def idle(self, n):
        for _ in range(n):
            await self.step(N())

    async def finish(self):
        """Wait for every open read (bounded), then check the counts."""
        for _ in range(TIMEOUT + 8):
            if not self.pending:
                break
            await self.step(N())
        await self.step(N())
        assert not self.pending, (f"edge {self.e}: {len(self.pending)} reads never answered; the oldest of "
                                  f"{rname(self.pending[0][1])} sampled at edge {self.pending[0][0]}")
        assert self.reads == self.answered + self.dropped, (
            f"reads {self.reads}, answered {self.answered}, dropped by reset {self.dropped}")
        assert self.answered > 0, "no read was answered"
