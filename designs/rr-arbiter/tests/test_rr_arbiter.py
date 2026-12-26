"""cocotb tests of rr_arbiter (top), through its ports only, against tests/rr_model.py.

One test per requirement: test_arb_rr, test_idle_step, test_clear, test_regmap, test_back_to_back, test_reset.

The bus driver (Bus) runs one rising edge per call of `cycle()`: it drives the inputs at the falling edge before the
edge, lets the model take the edge exactly as spec/architecture.md section 2 says (a read's expected value is taken
at its issue edge before that edge's write applies, R2/R3; reset wins over a write, W1; a read at a reset edge is not
answered, R5), then samples reg_rvalid / reg_rdata after the edge (ReadOnly). Every reg_rvalid pulse is paired with
the oldest unanswered read (issue order); a pulse with no read outstanding is a stray pulse (fails), a read
unanswered for 1023 cycles fails. Each answer's latency (edges from issue to the edge after which rvalid was seen,
1 = the cycle right after the read's edge) is recorded; test_regmap holds every latency to exactly 1 (spec R1).
"""

import random
from collections import deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

import rr_model as rm
from rr_model import CLEAR, COUNT0, GRANT, LAST, MASK64, REQ, STEP, RRModel, reg_name

TIMEOUT_CYCLES = 1023
STATE_REGS = [REQ, GRANT, LAST] + [COUNT0 + i for i in range(8)]
ALL_LOW = list(range(0, 32))
ALIASES = [0x10000, 0x10001, 0x10002, 0x10003, 0x10004, 0x10008, 0x1000F, 0x20000, 0x20001, 0x20002, 0x20003,
           0x20004, 0x2000B, 0x3FFF0, 0x3FFF8, 0x3FFFF, 0x00010, 0x00020, 0x00100, 0x01000, 0x08000, 0x0FFFF]
RO_OR_UNUSED = [GRANT, LAST, 5, 6, 7] + [COUNT0 + i for i in range(8)] + list(range(16, 32)) + ALIASES


def rand_data(rng):
    """STEP/CLEAR/ignored write data: 0, all ones or random."""
    k = rng.randrange(4)
    return 0 if k == 0 else MASK64 if k == 1 else rng.getrandbits(64)


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.model = RRModel()
        self.edge = 0  # edges this bus has driven
        self.pending = deque()  # (issue_edge, addr, expected, note)
        self.latencies = []
        self.answers = 0
        self.log = deque(maxlen=12)  # recent operations, for failure messages

    def _recent(self):
        return " | ".join(self.log)

    async def start(self, reset_cycles=4):
        d = self.dut
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        Clock(d.clk, 10, unit="ns").start(start_high=False)
        # first rising edge at 5 ns: let it pass in reset, then the bus owns every edge
        await RisingEdge(d.clk)
        for _ in range(reset_cycles):
            await self.cycle(rst_n=0)

    async def cycle(self, write=None, read=None, rst_n=1):
        """One rising edge. write: (addr, data) or None; read: addr or None."""
        d = self.dut
        await FallingEdge(d.clk)
        d.rst_n.value = rst_n
        if write is not None:
            d.reg_write.value = 1
            d.reg_addr.value = write[0]
            d.reg_wdata.value = write[1] & MASK64
        else:
            d.reg_write.value = 0
            d.reg_wdata.value = 0
        if read is not None:
            d.reg_read.value = 1
            d.reg_addr.value = read
        else:
            d.reg_read.value = 0
        if write is not None and read is not None:
            assert write[0] == read, "one address bus: a read and a write at one edge share reg_addr"
        if write is None and read is None:
            d.reg_addr.value = 0
        await RisingEdge(d.clk)
        self.edge += 1
        t = self.edge
        m = self.model
        if rst_n == 0:
            m.reset()
            self.log.append(f"e{t}:RESET" + (f"(lost W {reg_name(write[0])})" if write else "")
                            + (f"(R {reg_name(read)} unanswered)" if read is not None else ""))
        else:
            ops = []
            if read is not None:
                self.pending.append((t, read, m.read(read), m.describe()))
                ops.append(f"R {reg_name(read)}")
            if write is not None:
                ops.append("W " + m.write(write[0], write[1]))
            self.log.append(f"e{t}:" + (",".join(ops) if ops else "idle"))
        await ReadOnly()
        rv = d.reg_rvalid.value
        if not rv.is_resolvable:
            raise AssertionError(f"edge {t}: reg_rvalid is {rv} (X/Z) after the edge; recent: {self._recent()}")
        if int(rv):
            if not self.pending:
                raise AssertionError(
                    f"edge {t}: reg_rvalid = 1 with no read outstanding (a stray or second pulse; "
                    f"{self.answers} reads answered so far, rst_n at this edge {rst_n}); recent: {self._recent()}")
            it, addr, want, state = self.pending.popleft()
            rd = d.reg_rdata.value
            if not rd.is_resolvable:
                raise AssertionError(f"edge {t}: reg_rdata = {rd} (X/Z) answering the read of {reg_name(addr)} "
                                     f"issued at edge {it}")
            got = int(rd)
            lat = t - it + 1
            self.latencies.append(lat)
            self.answers += 1
            if got != want:
                raise AssertionError(
                    f"edge {t}: read of {reg_name(addr)} (index {addr:#07x}) issued at edge {it} returned "
                    f"{got:#018x}, want {want:#018x}; model before that read's edge: {state}; recent: {self._recent()}")
        if self.pending and t - self.pending[0][0] + 1 > TIMEOUT_CYCLES:
            it, addr, want, _ = self.pending[0]
            raise AssertionError(f"edge {t}: read of {reg_name(addr)} issued at edge {it} not answered within "
                                 f"{TIMEOUT_CYCLES} cycles (want {want:#018x}); recent: {self._recent()}")

    # --- helpers ---------------------------------------------------------------------------------------------------
    async def write(self, addr, data=0):
        await self.cycle(write=(addr, data))

    async def read(self, addr):
        await self.cycle(read=addr)

    async def idle(self, n=1):
        for _ in range(n):
            await self.cycle()

    async def drain(self):
        """Idle until every read is answered (bounded by the timeout check in cycle())."""
        for _ in range(TIMEOUT_CYCLES + 2):
            if not self.pending:
                return
            await self.cycle()
        assert not self.pending, f"reads still unanswered: {list(self.pending)[:3]}"

    async def read_regs(self, addrs):
        for a in addrs:
            await self.read(a)

    async def check_state(self):
        await self.read_regs(STATE_REGS)

    async def set_ptr(self, p, rng=None):
        """Bring the pointer to p through the ports: CLEAR (p = 0) or a single-requester step granting p-1.
        Leaves REQ = 1 << (p - 1) (or unchanged after CLEAR)."""
        if p == 0 and (rng is None or rng.random() < 0.5):
            await self.write(CLEAR, rand_data(rng) if rng else 0)
        else:
            await self.write(REQ, 1 << ((p - 1) % 8))
            await self.write(STEP, rand_data(rng) if rng else 0)
        assert self.model.ptr == p

    def counts_reads(self):
        return [COUNT0 + i for i in range(8)]


async def new_bus(dut, reset_cycles=4):
    bus = Bus(dut)
    await bus.start(reset_cycles)
    return bus


async def finish(bus):
    await bus.drain()
    await bus.idle(2)  # a stray pulse after the last answer fails here
    assert bus.answers > 0, "no read was answered"


# ======================================================================================================================
@cocotb.test()
async def test_arb_rr(dut):
    """ARB_RR: every REQ 1..255 from every pointer 0..7 (2,040 arbitrations), GRANT/LAST/REQ/all counters checked
    after each; then from each pointer 8 steps at REQ = 0xFF grant p, p+1, ... each exactly once."""
    rng = random.Random(0xA5B1)
    bus = await new_bus(dut)
    await bus.check_state()
    cases = 0
    for p in range(8):
        await bus.write(CLEAR, rand_data(rng))
        reqs = list(range(1, 256))
        rng.shuffle(reqs)
        for r in reqs:
            await bus.set_ptr(p, rng)
            # REQ written with random upper bits in a quarter of the cases (ignored, wdata[63:8])
            data = r | ((rng.getrandbits(56) << 8) if rng.random() < 0.25 else 0)
            await bus.write(REQ, data)
            want_g = rm.arbitrate(r, p)
            await bus.write(STEP, rand_data(rng))
            assert bus.model.last == want_g and bus.model.grant == 0x100 | (1 << want_g)
            # zero-gap reads: GRANT and LAST first, then REQ and the counters
            await bus.read_regs([GRANT, LAST, REQ] + bus.counts_reads())
            cases += 1
    await bus.drain()
    assert cases == 2040
    # 8 consecutive steps at 0xFF from every pointer
    for p in range(8):
        await bus.set_ptr(p, rng)
        await bus.write(REQ, 0xFF)
        before = list(bus.model.counts)
        for k in range(8):
            await bus.write(STEP, rand_data(rng))
            assert bus.model.last == (p + k) % 8
            await bus.read_regs([GRANT, LAST])
        assert [c - b for c, b in zip(bus.model.counts, before)] == [1] * 8
        await bus.read_regs(bus.counts_reads())
    # and 8 back-to-back steps at 0xFF with no read between them
    await bus.set_ptr(3, rng)
    await bus.write(REQ, 0xFF)
    for _ in range(8):
        await bus.write(STEP, 0)
    await bus.check_state()
    await finish(bus)
    dut._log.info(f"test_arb_rr: {cases} REQ x PTR cases, {bus.answers} reads checked")


# ======================================================================================================================
@cocotb.test()
async def test_arb_rr__count_carry(dut):
    """ARB_RR, the counters' width: REQ = 0x81 alternates grants of requesters 0 and 7, 2 x 65,537 back-to-back
    steps, so COUNT0 and COUNT7 carry past bits 8 and 16 to 0x10001 (a counter narrower than 17 bits fails); the
    others stay 0. Counters read at the carry points 0xFF/0x100 and 0xFFFF/0x10000."""
    bus = await new_bus(dut)
    await bus.write(CLEAR, 0)
    await bus.write(REQ, 0x81)
    checkpoints = {0xFF, 0x100, 0xFFFF, 0x10000, 0x10001}
    for n in range(1, 0x10001 + 1):
        await bus.write(STEP, 0)  # grants 0
        await bus.write(STEP, 0)  # grants 7
        if n in checkpoints:
            assert bus.model.counts[0] == n and bus.model.counts[7] == n
            await bus.read_regs([COUNT0, COUNT0 + 7, GRANT, LAST])
    await bus.check_state()
    await finish(bus)


# ======================================================================================================================
@cocotb.test()
async def test_idle_step(dut):
    """IDLE_STEP: STEP with REQ = 0 grants nobody: GRANT reads 0, LAST, counters and the pointer are unchanged
    (the next grant at 0xFF is at the old pointer). From every pointer, after grants, 1..3 idle steps in a row."""
    rng = random.Random(0x1D1E)
    bus = await new_bus(dut)
    # idle step right after reset
    await bus.write(STEP, rand_data(rng))
    await bus.check_state()
    await bus.write(REQ, 0xFF)
    await bus.write(STEP, 0)  # grants 0: pointer was not moved by the idle step
    await bus.read_regs([GRANT, LAST])
    # the contract's example: REQ = 0x01, STEP, REQ = 0, STEP -> GRANT 0x000 (not 0x101)
    await bus.write(REQ, 0x01)
    await bus.write(STEP, 0)
    await bus.read(GRANT)
    await bus.write(REQ, 0)
    await bus.write(STEP, 0)
    await bus.read(GRANT)
    await bus.check_state()
    for rep in range(3):
        for p in range(8):
            # some activity so counters and LAST are nonzero and varied
            await bus.write(REQ, rng.randrange(1, 256))
            for _ in range(rng.randrange(1, 6)):
                await bus.write(STEP, rand_data(rng))
            await bus.set_ptr(p, rng)
            if p == 0 and bus.model.last == 0 and sum(bus.model.counts) == 0:
                await bus.write(REQ, 0x80)
                await bus.write(STEP, 0)  # pointer 0 with LAST = 7 and a counter set
            snap = bus.model.snapshot()
            await bus.write(REQ, (rng.getrandbits(56) << 8) if rng.random() < 0.5 else 0)  # REQ[7:0] = 0
            for _ in range(rep + 1):
                await bus.write(STEP, rand_data(rng))
                await bus.read_regs([GRANT, LAST, REQ])
            s2 = bus.model.snapshot()
            assert s2["ptr"] == snap["ptr"] and s2["last"] == snap["last"] and s2["counts"] == snap["counts"]
            assert s2["grant"] == 0
            await bus.read_regs(bus.counts_reads())
            # the pointer did not move: a step at 0xFF grants p
            await bus.write(REQ, 0xFF)
            await bus.write(STEP, rand_data(rng))
            assert bus.model.last == p
            await bus.read_regs([GRANT, LAST, COUNT0 + p])
            # idle step right after a grant, back to back
            await bus.write(REQ, 0)
            await bus.write(STEP, 0)
            await bus.read_regs([GRANT, LAST])
    await bus.check_state()
    await finish(bus)


# ======================================================================================================================
@cocotb.test()
async def test_clear(dut):
    """CLEAR after activity: counters 0, GRANT 0, LAST 0, REQ kept, next search from requester 0 (0xFF grants 0, a
    mask grants its lowest bit). CLEAR data varied (0, ones, random); CLEAR with REQ = 0; CLEAR twice; STEP the edge
    after CLEAR; reads the edge after CLEAR."""
    rng = random.Random(0xC1EA)
    bus = await new_bus(dut)
    for rep in range(40):
        # activity: a random number of grants with random masks
        for _ in range(rng.randrange(1, 30)):
            await bus.write(REQ, rng.randrange(0, 256))
            await bus.write(STEP, rand_data(rng))
        await bus.write(REQ, 0xFF)
        await bus.write(STEP, 0)  # at least one counter nonzero, GRANT valid
        keep = rng.choice([0xFF, 0x00, 0x80, 0x5A, rng.randrange(1, 256)])
        await bus.write(REQ, keep | ((rng.getrandbits(56) << 8) if rep % 3 == 0 else 0))
        assert sum(bus.model.counts) > 0 and bus.model.grant != 0
        await bus.write(CLEAR, rand_data(rng))
        if rep % 5 == 4:
            await bus.write(CLEAR, rand_data(rng))  # twice
        await bus.check_state()  # zero gap after CLEAR: REQ kept, GRANT/LAST/counters 0
        await bus.read_regs([CLEAR, STEP])
        if keep == 0:
            await bus.write(STEP, 0)  # idle step after CLEAR: still nothing granted
            await bus.read_regs([GRANT, LAST])
            await bus.write(REQ, 0xFF)
            keep = 0xFF
        # next search starts at 0: the lowest set bit of REQ
        want = (keep & -keep).bit_length() - 1
        await bus.write(STEP, 0)
        assert bus.model.last == want
        await bus.check_state()
    # STEP at the edge right after CLEAR, at 0xFF, with the pointer elsewhere
    await bus.set_ptr(5, rng)
    await bus.write(REQ, 0xFF)
    await bus.write(CLEAR, MASK64)
    await bus.write(STEP, MASK64)
    assert bus.model.last == 0
    await bus.check_state()
    await finish(bus)


# ======================================================================================================================
@cocotb.test()
async def test_regmap(dut):
    """REGMAP: reset values of every index 0..31 and of 18-bit aliases; REQ reads back [7:0] only; writes to
    read-only and unused indices (aliases 0x10000.., 0x20003, 0x3FFFF) change nothing; STEP/CLEAR read 0; reads
    have no side effects; every read answered by exactly one rvalid pulse, latency exactly 1, in issue order;
    reads back to back at every edge; a read and a write at one edge (R3)."""
    rng = random.Random(0x4E6A)
    bus = await new_bus(dut)
    # reset values, everywhere
    await bus.read_regs(ALL_LOW + ALIASES)
    # REQ width: every bit position, random upper bits
    for v in [MASK64, 0xFFFFFFFFFFFFFF00, 0x100, 0xFF, 0x01, 0x80] + [rng.getrandbits(64) for _ in range(20)]:
        await bus.write(REQ, v)
        await bus.read(REQ)
    for b in range(8):
        await bus.write(REQ, 1 << b)
        await bus.read(REQ)
    # make state nonzero: grants, counters, LAST
    await bus.write(REQ, 0xFF)
    for _ in range(11):
        await bus.write(STEP, 0)
    await bus.write(REQ, 0x96)
    await bus.write(STEP, 0)
    await bus.check_state()
    # every read-only / unused index written with 0, ones, random: nothing changes (no REQ load, no step, no clear)
    targets = RO_OR_UNUSED + [rng.randrange(16, 1 << 18) for _ in range(40)]
    for a in targets:
        for data in (MASK64, 0, rng.getrandbits(64)):
            await bus.write(a, data)
        await bus.read(a)
        await bus.read_regs([REQ, GRANT, LAST, COUNT0 + (a % 8)])
    await bus.check_state()
    # writes to the 18-bit aliases of REQ, STEP, CLEAR specifically, with REQ = 0x96 and counters nonzero
    for a in (0x10000, 0x20000, 0x30000, 0x3FF00, 0x00100, 0x01000, 0x10001, 0x20001, 0x3FFF1, 0x10002, 0x20002,
              0x3FFF2, 0x20003, 0x3FFFF):
        await bus.write(a, 0x01)
        await bus.check_state()
    # reads have no side effects: every index read many times, including STEP and CLEAR (and their aliases)
    snap = bus.model.snapshot()
    for _ in range(4):
        for a in [STEP, CLEAR, 0x10001, 0x10002, 0x20001, 0x20002] + ALL_LOW:
            await bus.read(a)
    assert bus.model.snapshot() == snap
    await bus.check_state()
    await bus.write(STEP, 0)  # the pointer was untouched by the reads: grant as the model says
    await bus.read_regs([GRANT, LAST])
    # back-to-back reads at every edge, random indices
    pool = ALL_LOW + ALIASES + STATE_REGS * 3
    for _ in range(400):
        await bus.read(rng.choice(pool))
    await bus.drain()
    # reads at gap 0 and 1 alternating with writes
    for _ in range(60):
        await bus.write(REQ, rng.randrange(256))
        await bus.read(REQ)
        await bus.write(STEP, 0)
        await bus.read(GRANT)
        await bus.idle(rng.randrange(0, 2))
        await bus.read(LAST)
    # R3: a read and a write of the same index at one edge: the read sees the old value
    for _ in range(20):
        await bus.cycle(write=(REQ, rng.randrange(256)), read=REQ)
        await bus.read(REQ)
        await bus.cycle(write=(STEP, 0), read=STEP)
        await bus.read_regs([GRANT, LAST])
    await finish(bus)
    bad = [l for l in bus.latencies if l != 1]
    assert not bad, (f"read latency must be exactly 1 cycle (spec R1); {len(bad)} of {len(bus.latencies)} reads "
                     f"answered at latencies {sorted(set(bad))}")
    dut._log.info(f"test_regmap: {bus.answers} reads, all latency 1")


# ======================================================================================================================
@cocotb.test()
async def test_back_to_back(dut):
    """BACK_TO_BACK: random runs of 1..40 writes, one at every edge (REQ with random upper bits, STEP and CLEAR with
    0/ones/random data, ignored indices), each followed at zero gap by 1..12 reads at every edge, then writes again
    at the next edge; long bursts of back-to-back STEPs at 0xFF and alternating REQ/STEP; all against the model."""
    rng = random.Random(0xB2B)
    bus = await new_bus(dut)
    ignored = RO_OR_UNUSED
    n_writes = 0
    kinds = {"REQ": 0, "STEP": 0, "CLEAR": 0, "ign": 0}
    for seg in range(600):
        for _ in range(rng.randrange(1, 41)):
            k = rng.random()
            if k < 0.35:
                await bus.write(REQ, rng.choice([0, 0xFF, 1 << rng.randrange(8), rng.randrange(256)])
                                | ((rng.getrandbits(56) << 8) if rng.random() < 0.3 else 0))
                kinds["REQ"] += 1
            elif k < 0.85:
                await bus.write(STEP, rand_data(rng))
                kinds["STEP"] += 1
            elif k < 0.90:
                await bus.write(CLEAR, rand_data(rng))
                kinds["CLEAR"] += 1
            else:
                await bus.write(rng.choice(ignored), rand_data(rng))
                kinds["ign"] += 1
            n_writes += 1
        nreads = rng.randrange(1, 13)
        regs = [GRANT, LAST, REQ] + rng.sample(bus.counts_reads(), 8)
        for a in (regs + regs)[:nreads]:
            await bus.read(a)
    await bus.check_state()
    # 64 back-to-back STEPs at 0xFF: each counter +8
    await bus.write(REQ, 0xFF)
    for _ in range(64):
        await bus.write(STEP, rand_data(rng))
    await bus.check_state()
    # REQ/STEP alternating every edge, single requesters and masks, 200 writes
    for _ in range(100):
        await bus.write(REQ, rng.choice([1 << rng.randrange(8), rng.randrange(256)]))
        await bus.write(STEP, 0)
    await bus.check_state()
    # REQ, REQ, STEP: the step sees the second REQ; STEP, CLEAR, STEP: the second step searches from 0
    for _ in range(50):
        await bus.write(REQ, rng.randrange(1, 256))
        await bus.write(REQ, rng.randrange(1, 256))
        await bus.write(STEP, 0)
        await bus.write(CLEAR, 0)
        await bus.write(STEP, 0)
        await bus.read_regs([GRANT, LAST, REQ])
    await bus.check_state()
    await finish(bus)
    assert min(kinds.values()) > 100, f"stimulus mix too thin: {kinds}"
    dut._log.info(f"test_back_to_back: {n_writes} writes in bursts, mix {kinds}, {bus.answers} reads")


# ======================================================================================================================
@cocotb.test()
async def test_reset(dut):
    """RESET: reset values after power-up; then, repeatedly, activity (grants, counters nonzero, REQ set), a read
    issued at the edge before reset (answered with pre-reset values, latency 1), writes and reads during reset (lost,
    unanswered, no rvalid), release, every register as after CLEAR with REQ = 0, then a STEP at 0xFF granting
    requester 0. Reset lengths 1..6 cycles; a write at the release edge takes effect."""
    rng = random.Random(0x5E7)
    bus = await new_bus(dut, reset_cycles=3)
    await bus.read_regs(ALL_LOW)
    await bus.write(REQ, 0xFF)
    await bus.write(STEP, 0)
    assert bus.model.last == 0
    await bus.read_regs([GRANT, LAST, COUNT0])
    for rep in range(30):
        for _ in range(rng.randrange(3, 40)):
            await bus.write(REQ, rng.randrange(1, 256))
            await bus.write(STEP, rand_data(rng))
        await bus.write(REQ, rng.randrange(1, 256))
        await bus.write(STEP, 0)
        await bus.write(REQ, rng.randrange(1, 256))
        assert sum(bus.model.counts) > 0 and bus.model.grant != 0 and bus.model.req != 0
        await bus.check_state()
        # a read in flight at the reset edge
        await bus.read(rng.choice(STATE_REGS))
        n = 1 + rep % 6
        for i in range(n):
            k = rng.randrange(4)
            if k == 0:
                await bus.cycle(write=(REQ, 0xFF), rst_n=0)
            elif k == 1:
                await bus.cycle(write=(STEP, 0), rst_n=0)
            elif k == 2:
                await bus.cycle(read=rng.choice(STATE_REGS), rst_n=0)
            else:
                await bus.cycle(rst_n=0)
        assert not bus.pending, "the read before reset must have been answered before the reset edge (latency 1)"
        if rep % 4 == 3:
            # a write at the release edge takes effect
            await bus.write(REQ, 0x30)
            await bus.check_state()
            await bus.write(STEP, 0)
            assert bus.model.last == 4
            await bus.check_state()
            continue
        await bus.check_state()  # REQ 0, GRANT 0, LAST 0, counters 0
        await bus.write(STEP, 0)  # idle after reset (REQ = 0)
        await bus.read(GRANT)
        await bus.write(REQ, 0xFF)
        await bus.write(STEP, rand_data(rng))
        assert bus.model.last == 0
        await bus.check_state()
    await finish(bus)
