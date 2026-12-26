"""Per-edge register-bus driver and checker for sync_fifo (spec/architecture.md R-1 .. R-6).

One `step` is one rising edge e of clk (edges numbered from the first, at 5 ns: edge e is at 10*e + 5 ns).
The inputs are driven right after edge e-1; reg_rvalid / reg_rdata are sampled in ReadOnly before edge e (what
edge e samples); then, at edge e:
  - rst_n = 0: every pending read is dropped (R-6: reads at e-3, e-2, e-1), reg_rvalid must be 0, the model resets.
  - else a reg_rvalid = 1 is paired with the oldest pending read and must come exactly at its issue edge + 3
    (R-1, L = 3); one with no read due is a stray; a read with no reg_rvalid at issue + 3 fails at once.
  - reg_rdata (all 64 bits) is compared only when reg_rvalid = 1, with the model's value at the read's issue edge
    (R-3 snapshot).
  - the model applies the access sampled at e (a read and a write together: the read alone, R-4).
"""
import random
from collections import Counter, deque

from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

from fifo_model import (AE, AF, CLEAR, DEPTH, LEVEL, MASK64, POP, PUSH, STATUS, FifoModel, reg_name)

L = 3            # fixed read latency (R-1)
BUS_TIMEOUT = 1023


def ns(e):
    return 10 * e + 5


class Bus:
    def __init__(self, dut, seed=1):
        self.dut = dut
        self.rng = random.Random(seed)   # garbage on idle edges
        self.m = FifoModel()
        self.pending = deque()
        self.edge = -1
        self.armed = False               # checks start at the first reset edge
        self.issued = 0
        self.answered = 0
        self.dropped = 0
        self.writes = 0
        self.latencies = Counter()
        self.cov = Counter()
        self.values = []                 # (issue edge, addr, value) of answered reads, when record is on
        self.record = False

    # ------------------------------------------------------------------ core
    async def start(self, reset_edges=4):
        d = self.dut
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        Clock(d.clk, 10, unit="ns").start(start_high=False)
        await self.reset(reset_edges)

    def fail(self, msg):
        raise AssertionError(msg)

    async def step(self, rst_n=1, rd=0, wr=0, addr=0, data=0, expect=None, note=""):
        d = self.dut
        d.rst_n.value = rst_n
        d.reg_read.value = rd
        d.reg_write.value = wr
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        await ReadOnly()
        v = d.reg_rvalid.value
        rv = int(v) if v.is_resolvable else -1
        rdata = d.reg_rdata.value if rv == 1 else None
        await RisingEdge(d.clk)
        self.edge += 1
        e = self.edge
        m = self.m

        # ---- check what edge e sampled
        if rst_n == 0:
            self.dropped += len(self.pending)
            self.pending.clear()
            if rv != 0:
                self.fail(f"edge {e} ({ns(e)} ns): reg_rvalid read {'X/Z' if rv < 0 else rv} at an edge sampled "
                          f"with rst_n = 0; want 0 at every reset edge, the reset edge included (R-6)")
            self.armed = True
            self.cov["reset_edges"] += 1
            m.reset()
            return
        if self.armed:
            if rv < 0:
                self.fail(f"edge {e} ({ns(e)} ns): reg_rvalid is X/Z; want 0 or 1")
            if rv == 1:
                if not self.pending:
                    self.fail(f"edge {e} ({ns(e)} ns): stray reg_rvalid = 1 with no read pending "
                              f"(every read gets exactly one reg_rvalid, R-1/R-2/R-6)")
                t, a, want, snap, nt = self.pending[0]
                if e - t != L:
                    self.fail(f"edge {e} ({ns(e)} ns): reg_rvalid answers the read of {reg_name(a)} issued at edge "
                              f"{t} ({ns(t)} ns) after {e - t} edges; want exactly {L} (R-1){nt}")
                if not rdata.is_resolvable:
                    self.fail(f"edge {e} ({ns(e)} ns): reg_rdata has X/Z bits ({rdata}) answering the read of "
                              f"{reg_name(a)} issued at edge {t}; want {want:#018x}{nt}")
                got = int(rdata)
                if got != want:
                    self.fail(f"edge {e} ({ns(e)} ns): read of {reg_name(a)} (index {a:#x}) issued at edge {t} "
                              f"({ns(t)} ns) returned {got:#018x}, want {want:#018x}; model before that read: "
                              f"LEVEL {snap[0]} UNDERFLOW {snap[1]} OVERFLOW {snap[2]} AE {snap[3]} AF {snap[4]}{nt}")
                self.pending.popleft()
                self.answered += 1
                self.latencies[e - t] += 1
                if self.record:
                    self.values.append((t, a, got))
            elif self.pending and e - self.pending[0][0] >= L:
                t, a, want, snap, nt = self.pending[0]
                self.fail(f"edge {e} ({ns(e)} ns): the read of {reg_name(a)} issued at edge {t} ({ns(t)} ns) is "
                          f"not answered: reg_rvalid 0 at edge {t + L}, want 1 there (R-1 L = {L}; "
                          f"no answer within {BUS_TIMEOUT} edges either){nt}")

        # ---- apply the access sampled at e
        if rd:
            if wr:
                self.cov["rw_same"] += 1
            if addr == POP and not m.q:
                self.cov["empty_pop"] += 1
            snap = (len(m.q), m.uf, m.of, m.ae, m.af)
            val = m.read(addr)
            nt = f" [{note}]" if note else ""
            if expect is not None and val != expect:
                self.fail(f"TEST BUG at edge {e}: the test expects {expect:#x} from {reg_name(addr)} but the model "
                          f"gives {val:#x} (model {m.describe()}){nt}")
            self.pending.append((e, addr, val, snap, nt))
            self.issued += 1
        elif wr:
            if addr == PUSH:
                if len(m.q) == DEPTH:
                    self.cov["full_push"] += 1
            elif addr == CLEAR:
                self.cov["clear"] += 1
            m.write(addr, data)
            self.writes += 1
        if len(m.q) == DEPTH:
            self.cov["at_full"] += 1

    # ------------------------------------------------------------------ helpers
    async def idle(self, n=1):
        """Edges with no strobe; reg_addr / reg_wdata hold random garbage (must be ignored)."""
        r = self.rng
        for _ in range(n):
            await self.step(addr=r.choice((0, 1, 4, 5, 6, r.getrandbits(18))), data=r.getrandbits(64))

    async def push(self, w, note=""):
        await self.step(wr=1, addr=PUSH, data=w, note=note)

    async def pop(self, expect=None, note=""):
        await self.step(rd=1, addr=POP, expect=expect, note=note)

    async def rd(self, addr, expect=None, note=""):
        await self.step(rd=1, addr=addr, expect=expect, note=note)

    async def wr(self, addr, data, note=""):
        await self.step(wr=1, addr=addr, data=data, note=note)

    async def reset(self, n=2, garbage=True, last=None):
        """n edges with rst_n = 0. garbage: random strobes / addr / data on them (legal small values among them);
        last: (rd, wr, addr, data) held at the last reset edge."""
        r = self.rng
        for i in range(n):
            if i == n - 1 and last is not None:
                rd, wr, a, dta = last
            elif garbage:
                rd, wr = r.getrandbits(1), r.getrandbits(1)
                a = r.choice((0, 1, 2, 3, 4, 5, 6, r.randrange(7), r.getrandbits(18)))
                dta = r.choice((r.randrange(8), 0x3FF, 0x200, MASK64, r.getrandbits(64)))
            else:
                rd = wr = a = dta = 0
            await self.step(rst_n=0, rd=rd, wr=wr, addr=a, data=dta)
        self.cov["resets"] += 1

    async def run(self, ops):
        """ops: iterable of (rd, wr, addr, data) or (rd, wr, addr, data, expect), one per edge, back to back."""
        for op in ops:
            await self.step(1, *op)

    async def finish(self):
        """Wait out every pending read, then a few edges for strays; check the counts."""
        for _ in range(L + 1):
            await self.idle()
        if self.pending:
            self.fail(f"edge {self.edge}: {len(self.pending)} reads still pending after the pipeline drained")
        await self.idle(4)
        if self.issued != self.answered + self.dropped:
            self.fail(f"reads issued {self.issued} != answered {self.answered} + dropped by reset {self.dropped}")
        return self.issued, self.answered, self.dropped
