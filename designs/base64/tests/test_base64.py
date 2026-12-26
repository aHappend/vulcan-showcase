"""cocotb tests of the base64 role (top `base64`, softreg shell), written from the contract and
spec/architecture.md, driving only the top's ports through the register bus.

Every bus access goes through one cycle-by-cycle driver (Bus): inputs change at each falling edge of
clk and are sampled by the next rising edge (the edge index used in every message); the outputs are
sampled 1 ns before every rising edge, reset included, as the shell's flip-flops capture them. Each
read is checked for spec section 2's fixed latency (a read sampled at edge n is answered by
reg_rvalid sampled at edge n+2, for exactly that one cycle, never otherwise), and each
answer is compared, whole word, with a register-level model (b64_ref.Model) whose results come from
Python's base64 module and spec section 7's rule.
"""
import base64
import random
from collections import deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer

import b64_ref as R

# the rule and the running Python's b64decode(validate=True) must agree before anything is expected of them
SELFCHECK_N = R.selfcheck()

DONE_BOUND = 16384          # spec section 4: s+2 <= d <= s+16384
M64 = R.M64


class TestFailure(AssertionError):
    pass


class Rd:
    __slots__ = ("addr", "edge", "due", "busy_v", "done_v", "exact", "pend_id", "was_pending", "got", "op", "note")

    def __init__(self):
        self.got = None


class Bus:
    """Cycle driver of the softreg register bus plus the model it is checked against."""

    def __init__(self, dut):
        self.dut = dut
        self.clk = dut.clk
        self.rst_n = dut.rst_n
        self.rd = dut.reg_read
        self.wr = dut.reg_write
        self.addr = dut.reg_addr
        self.wdata = dut.reg_wdata
        self.rdata = dut.reg_rdata
        self.rvalid = dut.reg_rvalid
        self.f = 0                  # falling edges seen; inputs set now are sampled at rising edge self.f
        self.q = deque()
        self.checking = False
        self.m = R.Model()
        self.pend_id = 0
        self.n_reads = 0
        self.n_writes = 0
        self.idle_junk = True
        self.in_reset = False
        self.reset_edge = 0

    # ---- clocking -------------------------------------------------------------------------
    async def tick(self):
        """Called at a falling edge, with the inputs for rising edge self.f driven. The outputs are sampled
        1 ns before that rising edge: what the shell's flip-flops capture there, combinational changes
        after the inputs changed included. Then on to the next falling edge."""
        e = self.f
        await Timer(4, unit="ns")
        rv_v = self.rvalid.value
        rd_v = self.rdata.value
        await FallingEdge(self.clk)
        self.f += 1
        if self.in_reset:
            # every edge after the first that sampled rst_n=0 follows a reset edge: spec section 1, no reg_rvalid
            if e > self.reset_edge and (not rv_v.is_resolvable or int(rv_v) != 0):
                raise TestFailure(
                    f"reg_rvalid is {rv_v} as edge {e} samples it, with rst_n=0 sampled at edges {self.reset_edge}.."
                    f"{e - 1}: want 0 (spec section 1: no reg_rvalid on a reset edge; section 2: 0 when no read "
                    f"is answered)")
            return
        if not self.checking:
            return
        if not rv_v.is_resolvable:
            raise TestFailure(f"reg_rvalid is {rv_v} (not 0/1) as edge {e} samples it")
        rv = int(rv_v)
        due = self.q[0] if self.q and self.q[0].due == e else None
        if rv:
            if due is None:
                nxt = f"; next read due: {R.reg_name(self.q[0].addr)} sampled at edge {self.q[0].edge}" if self.q else ""
                raise TestFailure(
                    f"reg_rvalid=1 as edge {e} samples it, with no read answered there: a read sampled at edge n "
                    f"is answered at edge n+2 only, for one cycle (spec section 2){nxt}")
            self.q.popleft()
            if not rd_v.is_resolvable:
                raise TestFailure(f"read of {R.reg_name(due.addr)} sampled at edge {due.edge}: reg_rdata "
                                  f"{rd_v} is not a number at edge {e}")
            self._arrive(due, int(rd_v))
        elif due is not None:
            raise TestFailure(
                f"read of {R.reg_name(due.addr)} ({due.addr:#x}) sampled at edge {due.edge}: reg_rvalid was not 1 "
                f"as edge {due.edge + 2} samples it (spec section 2: answered at edge n+2, latency 2)")

    def _drive_idle(self):
        self.rd.value = 0
        self.wr.value = 0
        if self.idle_junk:
            self.addr.value = random.getrandbits(18)
            self.wdata.value = random.getrandbits(64)

    async def step(self, read=None, write=None, rd=None):
        """One cycle: drive at most one access, then go to the next falling edge."""
        if read is not None:
            self.rd.value = 1
            self.wr.value = 0
            self.addr.value = read
            if self.idle_junk:
                self.wdata.value = random.getrandbits(64)
            rd.edge = self.f
            rd.due = self.f + 2
            self.q.append(rd)
            self.n_reads += 1
        elif write is not None:
            a, v = write
            self.rd.value = 0
            self.wr.value = 1
            self.addr.value = a
            self.wdata.value = v & M64
            self.n_writes += 1
        else:
            self._drive_idle()
        await self.tick()

    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def flush(self):
        while self.q:
            await self.step()

    # ---- the model's side of every access ---------------------------------------------------
    def _arrive(self, r, got):
        r.got = got
        m = self.m
        if r.exact is not None:
            if got != r.exact:
                raise TestFailure(
                    f"read {R.reg_name(r.addr)} ({r.addr:#x}) sampled at edge {r.edge}: got {got:#x}, want {r.exact:#x}"
                    f"{(' (' + r.note + ')') if r.note else ''}; op: {self._desc(r)}")
            return
        if got == r.done_v:
            # settle only on a value that tells the finished state from the busy one
            if r.was_pending and got != r.busy_v and m.pending and self.pend_id == r.pend_id:
                m.settle()
            return
        if got == r.busy_v:
            if r.was_pending and not (m.pending and self.pend_id == r.pend_id):
                raise TestFailure(
                    f"read {R.reg_name(r.addr)} sampled at edge {r.edge}: got {got:#x}, the state while busy, after an "
                    f"earlier read had shown the operation finished (finished value {r.done_v:#x}); op: {self._desc(r)}")
            return
        if r.was_pending:
            want = f"{r.busy_v:#x} (still busy) or {r.done_v:#x} (finished)"
        else:
            want = f"{r.done_v:#x}"
        raise TestFailure(
            f"read {R.reg_name(r.addr)} ({r.addr:#x}) sampled at edge {r.edge}: got {got:#x}, want {want}"
            f"{(' (' + r.note + ')') if r.note else ''}; op: {self._desc(r)}")

    def _desc(self, r):
        op = r.op
        if not op:
            return "none since reset"
        save = self.m.op
        self.m.op = op
        try:
            return self.m.describe()
        finally:
            self.m.op = save

    async def read(self, addr, exact=None, note=None):
        r = Rd()
        r.addr = addr
        r.exact = exact
        r.note = note
        r.was_pending = self.m.pending
        r.pend_id = self.pend_id
        r.busy_v, r.done_v = self.m.candidates(addr)
        r.op = self.m.op
        await self.step(read=addr, rd=r)
        return r

    async def read_now(self, addr, exact=None, note=None):
        """A read whose answer the caller needs before going on."""
        r = await self.read(addr, exact, note)
        while r.got is None:
            await self.step()
        return r

    async def write(self, addr, val, model=True, certain_busy=False):
        """A write sampled at the returned edge. While the model is pending the caller must know the
        design samples BUSY=1 at this edge (certain_busy), or apply it to the model itself (model=False)."""
        if model:
            if self.m.pending and not certain_busy:
                raise RuntimeError("test bug: write while the end of the operation is not known")
            res = self.m.write(addr, val)
            if res == "started":
                self.pend_id += 1
        edge = self.f
        await self.step(write=(addr, val))
        return edge

    # ---- reset ------------------------------------------------------------------------------
    async def reset(self, read_in_reset=False):
        self.checking = False
        self.q.clear()
        self.rst_n.value = 0
        self.rd.value = 0
        self.wr.value = 0
        self.addr.value = 0
        self.wdata.value = 0
        self.in_reset = True
        self.reset_edge = self.f            # the first edge that samples rst_n=0
        for i in range(6):
            if read_in_reset and i == 5:
                # spec section 1: a read sampled on an edge with rst_n=0 is not answered
                self.rd.value = 1
                self.addr.value = R.ID
            await self.tick()               # checks reg_rvalid=0 after every reset edge
            self.rd.value = 0
        # rst_n=1 from the next edge on: every edge from here is checked (no read is due: reg_rvalid must be 0)
        self.rst_n.value = 1
        self.in_reset = False
        self.m.reset()
        self.checking = True

    # ---- operations ---------------------------------------------------------------------------
    async def load(self, stream, filler=None, word0=0):
        for w, v in enumerate(R.words_of(stream, filler)):
            await self.write(R.IN_BUF + word0 + w, v)

    async def start(self, mode):
        """Write CONTROL=mode (accepted: the model is idle) and read STATUS at s+1: BUSY=1, DONE=0, MODE."""
        assert not self.m.pending
        s = await self.write(R.CONTROL, mode)
        assert self.m.pending, "test bug: start not accepted by the model"
        await self.read(R.STATUS, exact=R.status_word(mode, busy=True, done=False),
                        note="read sampled at s+1 after the start at edge s: BUSY=1, DONE=0, MODE (spec section 4)")
        return s

    async def wait_done(self, s):
        """Poll STATUS until the model settles; a read sampled at s+16384 or later must show it finished."""
        last = None
        while self.m.pending:
            if last is not None and last.edge >= s + DONE_BOUND:
                raise TestFailure(
                    f"STATUS read sampled at edge {last.edge} (start edge s={s}, s+{last.edge - s}) still shows BUSY "
                    f"({last.got:#x}): spec section 4 bounds the end at s+{DONE_BOUND}; op: {self.m.describe()}")
            last = await self.read_now(R.STATUS)
        await self.flush()

    async def check_after(self, nwords=None, all_words=False):
        """Read back the result registers and the output words (one past the end, where there is room)."""
        for a in (R.STATUS, R.OUT_LEN, R.ERR_POS, R.OP_COUNT, R.IN_LEN):
            await self.read(a)
        out_len = len(self.m.st.out)
        if all_words:
            n = R.NWORDS
        elif nwords is not None:
            n = nwords
        else:
            n = min(R.NWORDS, (out_len + 7) // 8 + 1)
        for w in range(n):
            await self.read(R.OUT_BUF + w)
        await self.flush()

    async def op(self, mode, data=None, in_len=None, filler=None, all_words=False, nwords=None):
        """Load data (if given), set IN_LEN (default: len(data)), start, wait, check everything."""
        if data is not None:
            await self.load(data, filler)
            if in_len is None:
                in_len = len(data)
        if in_len is not None:
            await self.write(R.IN_LEN, in_len)
        s = await self.start(mode)
        await self.wait_done(s)
        await self.check_after(nwords=nwords, all_words=all_words)
        return self.m.st


async def setup(dut, read_in_reset=False):
    Clock(dut.clk, 10, unit="ns").start(start_high=True)
    await FallingEdge(dut.clk)              # every tick starts at a falling edge, 5 ns before the rising one
    bus = Bus(dut)
    await bus.reset(read_in_reset=read_in_reset)
    return bus


async def check_reset_values(bus, out_words=8):
    """Reset values of spec section 3, read back to back."""
    for a in (R.ID, R.STATUS, R.IN_LEN, R.OUT_LEN, R.ERR_POS, R.OP_COUNT, R.CONTROL):
        await bus.read(a, note="after reset")
    for w in range(out_words):
        await bus.read(R.OUT_BUF + w, note="after reset: OUT_LEN=0, every byte reads 0")
    await bus.flush()


def expect_state(bus, mode, cls, pos, out, what):
    """The model's settled state must be the one Python's base64 gives (a guard on the model)."""
    st = bus.m.st
    assert not bus.m.pending
    got = (st.mode, st.cls, st.err_pos, st.out)
    want = (mode, cls, pos, out)
    assert got == want, f"test bug ({what}): model state {got!r}, independent expectation {want!r}"


def rand_text_tail(j):
    return random.choice(b"!=\x00\xff\n A/")


# =====================================================================================================
# ENC
# =====================================================================================================

ENC_LENGTHS = [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 15, 16, 17, 23, 24, 25, 47, 48, 49, 383, 384, 385,
               1023, 1024, 1025, 1536, 2045, 2046, 2047, 2048, 3064, 3065, 3066, 3067, 3068, 3069, 3070, 3071, 3072]


@cocotb.test()
async def test_enc(dut):
    """ENC: RFC 4648 section 10 vectors, boundary and random lengths 0..3072, special data patterns;
    every output word, OUT_LEN, STATUS, ERR_POS and OP_COUNT compared with b64encode."""
    bus = await setup(dut)
    await check_reset_values(bus, out_words=R.NWORDS)
    # RFC 4648 section 10
    for data, text in R.RFC_VECTORS:
        await bus.op(R.MODE_ENC, data, filler=lambda j: random.getrandbits(8))
        expect_state(bus, R.MODE_ENC, R.OK, 0, text, f"RFC {data!r}")
    # boundary lengths, random data, random bytes past the length in the last word
    for L in ENC_LENGTHS:
        data = bytes(random.getrandbits(8) for _ in range(L))
        await bus.op(R.MODE_ENC, data, filler=lambda j: random.getrandbits(8))
        expect_state(bus, R.MODE_ENC, R.OK, 0, base64.b64encode(data), f"length {L}")
    # random lengths
    for _ in range(24):
        L = random.randint(0, R.ENC_MAX)
        data = bytes(random.getrandbits(8) for _ in range(L))
        await bus.op(R.MODE_ENC, data, filler=lambda j: random.getrandbits(8))
    # patterns: all zero, all ones, a ramp (every byte value at every position of a 3-byte group)
    for data in (bytes(3072), b"\xff" * 3072, bytes(range(256)) * 12, bytes((i * 7 + 3) & 0xFF for i in range(770))):
        await bus.op(R.MODE_ENC, data)
    # the buffer is kept between operations: shorter lengths on what is already there, no rewrite
    full = bytes(random.getrandbits(8) for _ in range(R.ENC_MAX))
    await bus.op(R.MODE_ENC, full, all_words=True)
    for L in (3071, 2000, 1, 0, 5, 3072):
        await bus.op(R.MODE_ENC, in_len=L)
        expect_state(bus, R.MODE_ENC, R.OK, 0, base64.b64encode(full[:L]), f"kept buffer, length {L}")
    # a long output followed by a short one: the old output's words read 0 now
    await bus.op(R.MODE_ENC, b"xyz1", all_words=True)


@cocotb.test()
async def test_enc__bus(dut):
    """ENC (register bus, spec sections 1-3): no answer to a read in reset, reset values, latency 2 on
    every read, back-to-back reads, write-then-read, write-only and unmapped indices read 0,
    writes to read-only and unmapped indices do nothing, CONTROL values other than 1 and 2 start nothing."""
    bus = await setup(dut, read_in_reset=True)
    await check_reset_values(bus)
    # back-to-back reads of every register, twice, in one burst
    for a in [R.ID, R.CONTROL, R.STATUS, R.IN_LEN, R.OUT_LEN, R.ERR_POS, R.OP_COUNT] * 2:
        await bus.read(a)
    await bus.flush()
    # a write seen by the read on the next edge, for several values, back to back
    for v in (0x5, 0xFFFFFFFFFFFFFFFF, 0x123456789ABCDEF0, 0x0, 0xC00, 0x8000000000000000):
        await bus.write(R.IN_LEN, v)
        await bus.read(R.IN_LEN, note="IN_LEN keeps the whole 64-bit value written on the edge before")
    await bus.flush()
    # an operation so that STATUS, OUT_LEN, OP_COUNT and OUT_BUF hold values other than 0
    data = bytes(random.getrandbits(8) for _ in range(300))
    await bus.op(R.MODE_ENC, data)
    # write-only registers read 0
    for a in (R.CONTROL, R.IN_BUF, R.IN_BUF + 1, R.IN_BUF + 0x100, R.IN_BUF + 511):
        await bus.read(a, note="write-only register reads 0")
    # unmapped indices read 0, including the aliases a partial decode of reg_addr would give
    unmapped = [0x007, 0x008, 0x00F, 0x010, 0x0FF, 0x100, 0x1FF, 0x200, 0x3FF, 0x800, 0x802, 0x804, 0xA00,
                0xC02, 0xE00, 0x1000, 0x1002, 0x1600, 0x2002, 0x4004, 0x8006, 0x10002, 0x10600, 0x1FF00,
                0x20000, 0x20002, 0x20004, 0x20600, 0x20601, 0x3FFFF, 0x3FE02, 0x2E00, 0x0602 | 0x1000]
    for a in unmapped:
        await bus.read(a, note="unmapped index reads 0 (spec section 2: all 18 bits decoded)")
    await bus.flush()
    # random unmapped indices
    for _ in range(64):
        a = random.getrandbits(18)
        if a < 0x7 or 0x400 <= a < 0x800:
            continue
        await bus.read(a, note="unmapped index reads 0")
    await bus.flush()
    # read-only registers ignore writes
    for a, v in ((R.ID, 0), (R.STATUS, 0), (R.OUT_LEN, 0x55), (R.ERR_POS, 7), (R.OP_COUNT, 0x1234),
                 (R.OUT_BUF, 0), (R.OUT_BUF + 3, 0xFFFFFFFFFFFFFFFF), (R.OUT_BUF + 511, 0x4141414141414141)):
        await bus.write(a, v)
        await bus.read(a, note="read-only register: the write on the edge before does nothing")
    await bus.check_after()
    # unmapped writes do nothing: aliases of IN_LEN, CONTROL and IN_BUF[0] under a partial decode
    await bus.write(R.IN_LEN, 12)
    await bus.load(b"ABCDEFGHIJKL")
    for a, v in ((0x20003, 3000), (0x10003, 1), (0x403 | 0x1000, 9), (0x0803, 2)):
        await bus.write(a, v)
        await bus.read(R.IN_LEN, note=f"a write to unmapped {a:#x} does not change IN_LEN")
    for a, v in ((0x20001, 1), (0x10001, 2), (0x0801, 1), (0x1001, 2)):
        await bus.write(a, v)
        await bus.read(R.STATUS, note=f"a write of {v} to unmapped {a:#x} starts nothing")
        await bus.read(R.OP_COUNT, note=f"a write to unmapped {a:#x} starts nothing")
    for a in (0x20400, 0x10400, 0x0C00, 0x1400, 0x20401):
        await bus.write(a, 0x2121212121212121)
    await bus.flush()
    await bus.op(R.MODE_ENC)       # the IN_BUF aliases left IN_BUF[0..1] as written
    expect_state(bus, R.MODE_ENC, R.OK, 0, base64.b64encode(b"ABCDEFGHIJKL"), "after unmapped writes")
    # CONTROL values other than 1 and 2 start nothing and change nothing (whole 64 bits compared)
    illegal = [0, 3, 4, 7, 0x101, 0x102, 0x201, 0x100000001, 0x100000002, 0x8000000000000001,
               0x8000000000000002, 0xFFFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFE, 0xFFFFFFFFFFFFFFFD, 0x10001, 1 << 63]
    for v in illegal:
        await bus.write(R.CONTROL, v)
        assert not bus.m.pending
        await bus.read(R.STATUS, note=f"CONTROL={v:#x} starts nothing: STATUS unchanged on the next edge")
        await bus.read(R.OP_COUNT, note=f"CONTROL={v:#x} is no start")
        await bus.read(R.OUT_LEN, note=f"CONTROL={v:#x} changes nothing")
    await bus.check_after()
    # illegal values right after reset too: MODE stays 0
    await bus.reset()
    for v in (0, 3, 0x101, 0xFFFFFFFFFFFFFFFF):
        await bus.write(R.CONTROL, v)
        await bus.read(R.STATUS, note=f"after reset, CONTROL={v:#x} starts nothing")
    await check_reset_values(bus)
    # mixed traffic: reads every cycle with writes between them, against the model
    await bus.write(R.IN_LEN, 0)
    for i in range(200):
        a = random.choice([R.ID, R.STATUS, R.IN_LEN, R.OUT_LEN, R.ERR_POS, R.OP_COUNT, R.CONTROL,
                           R.OUT_BUF + random.randrange(4), 0x7, R.IN_BUF + random.randrange(512)])
        if random.random() < 0.3:
            await bus.write(R.IN_LEN, random.choice([0, random.getrandbits(64), random.randrange(4097)]))
        else:
            await bus.read(a)
    await bus.flush()
    await bus.write(R.IN_LEN, 3)
    await bus.load(b"Man")
    await bus.op(R.MODE_ENC)
    expect_state(bus, R.MODE_ENC, R.OK, 0, b"TWFu", "Man")


async def busy_writes(bus, mode, junk_words, n_alt=40):
    """While an operation runs: writes at s+1 and s+2 (certainly sampled BUSY=1: d >= s+2), then STATUS reads
    each followed at once by a write (the read at m-1 says what BUSY the write at m samples), and reads of the
    result registers while busy."""
    s = await bus.write(R.CONTROL, mode)              # accepted at edge s (the model is idle)
    assert bus.m.pending
    other = R.MODE_DEC if mode == R.MODE_ENC else R.MODE_ENC
    await bus.write(R.CONTROL, other, certain_busy=True)                     # edge s+1: BUSY=1, ignored
    await bus.write(R.IN_LEN, 0xFFFFFFFFFFFFFFFF, certain_busy=True)         # edge s+2: BUSY=1, ignored
    alt = []
    for i in range(n_alt):
        r = await bus.read(R.STATUS)                  # edge m-1: what the write at edge m samples
        if i % 2 == 0:
            a, v = R.IN_LEN, random.getrandbits(64) | 1 << 40
        else:
            a, v = R.IN_BUF + junk_words[i % len(junk_words)], random.getrandbits(64)
        alt.append((r, a, v))
        await bus.write(a, v, model=False)
    # result registers while busy (or finished): the model's candidates
    for a in (R.OUT_LEN, R.ERR_POS, R.OP_COUNT, R.OUT_BUF, R.OUT_BUF + 1):
        await bus.read(a)
    # last, a start: ignored when the read before it shows BUSY
    r = await bus.read(R.STATUS)
    s2 = bus.f
    alt.append((r, R.CONTROL, mode))
    await bus.write(R.CONTROL, mode, model=False)
    await bus.flush()
    # apply the writes to the model: each ignored where the read on the edge before showed BUSY=1
    applied = 0
    started = False
    for r, a, v in alt:
        if r.got & 1:
            continue
        bus.m.settle()
        applied += 1
        if bus.m.write(a, v) == "started":
            bus.pend_id += 1
            started = True
    if not started:
        await bus.wait_done(s)
    else:
        await bus.wait_done(s2)
    await bus.check_after()
    return applied


@cocotb.test()
async def test_enc__busy(dut):
    """ENC (spec section 4): while an encode runs, writes to CONTROL, IN_LEN and IN_BUF are ignored (OP_COUNT
    counts one start), the read at s+1 shows BUSY=1, DONE=0 for every operation, the results read 0 while busy;
    the same input encoded again gives the same text."""
    bus = await setup(dut)
    await check_reset_values(bus)
    data = bytes(random.getrandbits(8) for _ in range(R.ENC_MAX))
    await bus.load(data)
    await bus.write(R.IN_LEN, R.ENC_MAX)
    applied = await busy_writes(bus, R.MODE_ENC, junk_words=[0, 1, 100, 383, 200])
    if applied == 0:
        expect_state(bus, R.MODE_ENC, R.OK, 0, base64.b64encode(data), "encode with busy writes")
    # again on what IN_LEN and IN_BUF hold now, nothing rewritten: the same text when every write was ignored
    await bus.op(R.MODE_ENC)
    if applied == 0:
        expect_state(bus, R.MODE_ENC, R.OK, 0, base64.b64encode(data), "again after busy writes")
    # short operations: length 0 and a refused length, with the writes at s+1 and s+2
    for L in (0, 1, 3073):
        await bus.write(R.IN_LEN, L)
        await busy_writes(bus, R.MODE_ENC, junk_words=[0], n_alt=4)
        await bus.read_now(R.IN_LEN)
    # a long run of operations back to back, the start written on the edge after the check
    for L in (0, 0, 5, 0, 3073, 0):
        await bus.write(R.IN_LEN, L)
        s = await bus.start(R.MODE_ENC)
        await bus.wait_done(s)
        await bus.check_after(nwords=2)


# =====================================================================================================
# DEC
# =====================================================================================================

def noncanonical_texts():
    """Texts whose last group carries non-zero bits the padding drops (accepted, like Python)."""
    out = [b"QR==", b"QUJ=", b"QUK=", b"QUL=", b"Q/==", b"Qf==", b"AB==", b"AAB=", b"////", b"//8=", b"/w==", b"/x=="]
    for _ in range(12):
        body = base64.b64encode(bytes(random.getrandbits(8) for _ in range(random.randrange(0, 30) * 3)))
        a = random.choice(R.ALPHABET)
        b = random.choice([c for c in R.ALPHABET if R.ALPHABET.index(c) & 0xF])
        out.append(body + bytes([a, b]) + b"==")
        c = random.choice([c for c in R.ALPHABET if R.ALPHABET.index(c) & 0x3])
        out.append(body + bytes([a, random.choice(R.ALPHABET), c]) + b"=")
    return out


DEC_TEXT_LENGTHS = [0, 4, 8, 12, 16, 20, 24, 28, 32, 512, 1020, 1024, 2048, 4084, 4088, 4092, 4096]


@cocotb.test()
async def test_dec(dut):
    """DEC: RFC vectors, the accepted rows of spec section 7's table, texts with dropped non-zero bits,
    round trips of random data (text lengths 0..4096), every symbol at every position, characters past
    IN_LEN ignored; every output word, OUT_LEN and STATUS against b64decode(validate=True)."""
    bus = await setup(dut)
    await check_reset_values(bus)
    for data, text in R.RFC_VECTORS:
        await bus.op(R.MODE_DEC, text, filler=rand_text_tail)
        expect_state(bus, R.MODE_DEC, R.OK, 0, data, f"RFC {text!r}")
    for text, cls, pos, out in R.TABLE + R.EXTRA:
        if cls == R.OK:
            await bus.op(R.MODE_DEC, text, filler=rand_text_tail)
            expect_state(bus, R.MODE_DEC, R.OK, 0, out, f"table {text!r}")
    for text in noncanonical_texts():
        await bus.op(R.MODE_DEC, text, filler=rand_text_tail)
        expect_state(bus, R.MODE_DEC, R.OK, 0, base64.b64decode(text, validate=True), f"{text!r}")
    # every symbol at every position: permutations of the alphabet, with each kind of last group
    for k in range(4):
        perm = bytearray(R.ALPHABET * 4)
        random.shuffle(perm)
        text = bytes(perm)
        if k == 1:
            text = text[:-2] + b"=="
        elif k == 2:
            text = text[:-1] + b"="
        await bus.op(R.MODE_DEC, text, filler=rand_text_tail)
    # the four characters past each length, in the same word: illegal characters and padding, ignored
    for tail in (b"!", b"=", b"\x00", b"\xff", b"\n", b" ", b"Q"):
        for text in (b"QUJD", b"QUI=", b"QQ==", b"QUJDRUZH"[:4] + b"QQ=="):
            await bus.op(R.MODE_DEC, text, filler=lambda j, t=tail: t[0])
    # round trips: text lengths at the boundaries and random
    for L in DEC_TEXT_LENGTHS:
        nbytes = L // 4 * 3 - random.choice([0, 1, 2] if L else [0])
        data = bytes(random.getrandbits(8) for _ in range(nbytes))
        text = base64.b64encode(data)
        assert len(text) == L
        await bus.op(R.MODE_DEC, text, filler=rand_text_tail)
        expect_state(bus, R.MODE_DEC, R.OK, 0, data, f"round trip, text length {L}")
    for _ in range(20):
        data = bytes(random.getrandbits(8) for _ in range(random.randint(0, R.ENC_MAX)))
        await bus.op(R.MODE_DEC, base64.b64encode(data), filler=rand_text_tail)
        expect_state(bus, R.MODE_DEC, R.OK, 0, data, "random round trip")
    # a shorter text on what the buffer already holds (only IN_LEN changes)
    text = base64.b64encode(bytes(random.getrandbits(8) for _ in range(R.ENC_MAX)))
    await bus.op(R.MODE_DEC, text, all_words=True)
    for L in (4092, 2000, 4, 0, 4096):
        await bus.op(R.MODE_DEC, in_len=L)
        expect_state(bus, R.MODE_DEC, R.OK, 0, base64.b64decode(text[:L], validate=True), f"kept text, length {L}")
    # round trip in the role: encode, copy OUT_BUF into IN_BUF word by word, decode
    for L in (0, 1, 2, 3, 100, 3071, 3072):
        data = bytes(random.getrandbits(8) for _ in range(L))
        await bus.op(R.MODE_ENC, data, filler=lambda j: random.getrandbits(8))
        n = (len(bus.m.st.out) + 7) // 8
        words = []
        for w in range(n):
            words.append(await bus.read(R.OUT_BUF + w))
        await bus.flush()
        out_len = len(bus.m.st.out)
        for w, r in enumerate(words):
            await bus.write(R.IN_BUF + w, r.got)
        await bus.write(R.IN_LEN, out_len)
        await bus.op(R.MODE_DEC)
        expect_state(bus, R.MODE_DEC, R.OK, 0, data, f"role round trip of {L} bytes")


@cocotb.test()
async def test_dec__busy(dut):
    """DEC (spec section 4): while a decode runs, writes to CONTROL, IN_LEN and IN_BUF are ignored; the same
    text decoded again gives the same bytes; the read at s+1 shows BUSY for empty and refused decodes too."""
    bus = await setup(dut)
    await check_reset_values(bus)
    data = bytes(random.getrandbits(8) for _ in range(R.ENC_MAX))
    text = base64.b64encode(data)
    await bus.load(text)
    await bus.write(R.IN_LEN, len(text))
    applied = await busy_writes(bus, R.MODE_DEC, junk_words=[0, 1, 255, 511, 300])
    if applied == 0:
        expect_state(bus, R.MODE_DEC, R.OK, 0, data, "decode with busy writes")
    await bus.op(R.MODE_DEC)
    if applied == 0:
        expect_state(bus, R.MODE_DEC, R.OK, 0, data, "again after busy writes")
    for L in (0, 4, 4097):
        await bus.write(R.IN_LEN, L)
        await busy_writes(bus, R.MODE_DEC, junk_words=[0], n_alt=4)
        await bus.read_now(R.IN_LEN)


# =====================================================================================================
# DEC_ERR
# =====================================================================================================

ILLEGAL_PICKS = [0x00, 0x09, 0x0A, 0x0D, 0x20, 0x21, 0x22, 0x2A, 0x2C, 0x2D, 0x2E, 0x3A, 0x3B, 0x3C, 0x3E, 0x3F,
                 0x40, 0x5B, 0x5C, 0x5D, 0x5E, 0x5F, 0x60, 0x7B, 0x7C, 0x7D, 0x7E, 0x7F, 0x80, 0xAA, 0xC1, 0xFF]


def valid_text(nbytes):
    return bytearray(base64.b64encode(bytes(random.getrandbits(8) for _ in range(nbytes))))


async def dec_expect(bus, text, cls, pos, what, filler=rand_text_tail, nwords=None):
    """Decode text and hold the model to (cls, pos) computed apart from it (by the case's construction)."""
    await bus.op(R.MODE_DEC, bytes(text), filler=filler, nwords=nwords)
    st = bus.m.st
    assert (st.cls, st.err_pos) == (cls, pos), (
        f"test bug ({what}): rule gives {R.CLASS_NAME[st.cls]} at {st.err_pos}, the case was built as "
        f"{R.CLASS_NAME[cls]} at {pos}")


@cocotb.test()
async def test_dec_err(dut):
    """DEC_ERR: every error row of spec section 7's table; each class at the first, a middle and the last group
    of long texts; the first of several errors; lengths 1, 2, 3 mod 4; every byte value in each position of a
    group; random corruptions; refused inputs equal Python's; after an error OUT_LEN=0 and OUT_BUF reads 0."""
    assert SELFCHECK_N > 0
    bus = await setup(dut)
    await check_reset_values(bus)
    # the table, each preceded by a successful decode so OUT_LEN and OUT_BUF had something to clear
    for text, cls, pos, out in R.TABLE + R.EXTRA:
        if cls == R.OK:
            continue
        await bus.op(R.MODE_DEC, b"QUJDRUZHSElK", filler=rand_text_tail)
        await dec_expect(bus, text, cls, pos, f"table {text!r}", nwords=3)
    # every byte value at each position of the middle group of a 3-group text
    base = bytearray(b"QUJDRUZHSElK")
    for b in range(256):
        for p in range(4):
            t = bytearray(base)
            t[4 + p] = b
            await bus.op(R.MODE_DEC, bytes(t), filler=rand_text_tail, nwords=2)
    # each class at the first, a middle and the last group, in long texts
    for L in (4096, 4092, 2048, 12, 8):
        groups = L // 4
        for gi in sorted({0, groups // 2, groups - 1}):
            for p in range(4):
                # BAD_CHAR
                t = valid_text(L // 4 * 3)
                t[4 * gi + p] = random.choice(ILLEGAL_PICKS)
                await dec_expect(bus, t, R.BAD_CHAR, 4 * gi + p, "BAD_CHAR")
            # BAD_PAD: '=' at p=0 and p=1 (rule 3)
            for p in (0, 1):
                t = valid_text(L // 4 * 3)
                t[4 * gi + p] = R.PAD
                await dec_expect(bus, t, R.BAD_PAD, 4 * gi + p, "BAD_PAD rule 3")
            # BAD_PAD: '=' at p=2 then a symbol at p=3 (rule 4)
            t = valid_text(L // 4 * 3)
            t[4 * gi + 2] = R.PAD
            await dec_expect(bus, t, R.BAD_PAD, 4 * gi + 3, "BAD_PAD rule 4")
            # BAD_PAD: a padded group before the last (rule 2)
            if gi < groups - 1:
                t = valid_text(L // 4 * 3)
                t[4 * gi + 3] = R.PAD
                if random.random() < 0.5:
                    t[4 * gi + 2] = R.PAD
                await dec_expect(bus, t, R.BAD_PAD, 4 * gi + 4, "BAD_PAD rule 2")
    # BAD_LEN: lengths 1, 2, 3 mod 4, short and at the top of the range
    for L in (1, 2, 3, 5, 6, 7, 9, 10, 11, 101, 102, 103, 4089, 4090, 4091, 4093, 4094, 4095):
        t = valid_text(3 * ((L + 3) // 4))[:L]
        if random.random() < 0.3 and L % 4 >= 3:
            t[L - 1] = R.PAD                  # "xx=" then the end
        if L % 4 == 3 and random.random() < 0.3:
            t[L - 1] = R.PAD
        await dec_expect(bus, t, R.BAD_LEN, L, f"BAD_LEN length {L}")
    # BAD_LEN even with an illegal character just past the length (ignored)
    await dec_expect(bus, b"QQ=", R.BAD_LEN, 3, "QQ= with '!' after", filler=lambda j: 0x21)
    await dec_expect(bus, b"QUJDR", R.BAD_LEN, 5, "QUJDR with '=' after", filler=lambda j: R.PAD)
    # the first of several errors
    t = valid_text(3072)
    t[100] = R.PAD; t[2000] = 0x21                 # BAD_PAD at 100 before a BAD_CHAR
    await dec_expect(bus, t, R.BAD_PAD, 100, "first of two")
    t = valid_text(3072)
    t[101] = 0x2D; t[102] = R.PAD; t[4095] = 0x00   # BAD_CHAR first
    await dec_expect(bus, t, R.BAD_CHAR, 101, "first of three")
    t = valid_text(3072)[:4095]
    t[4000] = 0x5F                                 # BAD_CHAR before a BAD_LEN
    await dec_expect(bus, t, R.BAD_CHAR, 4000, "BAD_CHAR before BAD_LEN")
    t = valid_text(3)[:4] + b"=" + bytearray(b"!")  # "xxxx=!": BAD_PAD at 4 before '!' at 5
    await dec_expect(bus, t, R.BAD_PAD, 4, "pad then illegal")
    t = bytearray(b"QQ==") + bytearray(b"!") + bytearray(b"=")
    await dec_expect(bus, t, R.BAD_CHAR, 4, "illegal after padded group")
    # random corruptions of valid texts: expectations from the rule, refusal checked against Python
    kinds = {R.OK: 0, R.BAD_CHAR: 0, R.BAD_PAD: 0, R.BAD_LEN: 0}
    for _ in range(160):
        L = random.choice([random.randint(0, 64), random.randint(0, 4096)])
        t = valid_text(3 * ((L + 3) // 4))[:L]
        for _ in range(random.choice([1, 1, 2, 3])):
            if not t:
                break
            i = random.randrange(len(t))
            t[i] = random.choice([R.PAD, R.PAD, random.choice(ILLEGAL_PICKS), random.choice(R.ALPHABET)])
        cls, _ = R.judge(bytes(t))
        kinds[cls] += 1
        await bus.op(R.MODE_DEC, bytes(t), filler=rand_text_tail, nwords=2)
    cocotb.log.info(f"random corruptions by result: {kinds}")
    assert kinds[R.BAD_CHAR] and kinds[R.BAD_PAD] and kinds[R.BAD_LEN], f"test bug: corruption classes {kinds}"
    # an error after a long success: every word of the old output reads 0
    data = bytes(random.getrandbits(8) for _ in range(R.ENC_MAX))
    await bus.op(R.MODE_DEC, base64.b64encode(data))
    await dec_expect(bus, b"QUJD!", R.BAD_CHAR, 4, "after a long success", nwords=R.NWORDS)


# =====================================================================================================
# LEN_LIMIT
# =====================================================================================================

ENC_TOO_LONG = [3073, 3074, 3075, 3076, 4095, 4096, 4097, 0x2000, 0x2000 | 4, 0x1000 | 0xC00, 0x10000,
                0x10000 | 3, 1 << 32, (1 << 32) | 5, (1 << 32) | 3072, 1 << 63, (1 << 63) | 1, M64, M64 - 1]
DEC_TOO_LONG = [4097, 4098, 4099, 4100, 5000, 0x2000, 0x2000 | 4, 0x2000 | 0x1000, 0x10000, (1 << 16) | 8,
                1 << 32, (1 << 32) | 4, (1 << 32) | 4096, 1 << 63, (1 << 63) | 4, M64, M64 - 3]


@cocotb.test()
async def test_len_limit(dut):
    """LEN_LIMIT: IN_LEN above 3072 (encode) or 4096 (decode), whole 64-bit values, is refused: DONE, ERROR,
    ERR_CLASS 4, ERR_POS 0, OUT_LEN 0, output words 0 (after a success), OP_COUNT counts it; 3072 and 4096
    themselves are taken; 3073..4096 encode is refused while the same decode is taken."""
    bus = await setup(dut)
    await check_reset_values(bus)
    data = bytes(random.getrandbits(8) for _ in range(R.ENC_MAX))
    text = base64.b64encode(data)
    # fill the buffer with a valid 4096-character text (its first 3072 bytes are encode's input too)
    await bus.load(text)
    for L in ENC_TOO_LONG:
        await bus.op(R.MODE_ENC, in_len=R.ENC_MAX)          # a success first: OUT_LEN and OUT_BUF not 0
        await bus.op(R.MODE_ENC, in_len=L, nwords=4)
        expect_state(bus, R.MODE_ENC, R.TOO_LONG, 0, b"", f"encode IN_LEN={L:#x}")
        await bus.read_now(R.IN_LEN, note="IN_LEN keeps the value written")
    for L in DEC_TOO_LONG:
        await bus.op(R.MODE_DEC, in_len=R.DEC_MAX)
        await bus.op(R.MODE_DEC, in_len=L, nwords=4)
        expect_state(bus, R.MODE_DEC, R.TOO_LONG, 0, b"", f"decode IN_LEN={L:#x}")
    # the limits themselves are taken
    await bus.op(R.MODE_ENC, in_len=3072)
    expect_state(bus, R.MODE_ENC, R.OK, 0, base64.b64encode(text[:3072]), "encode 3072")
    await bus.op(R.MODE_DEC, in_len=4096)
    expect_state(bus, R.MODE_DEC, R.OK, 0, data, "decode 4096")
    # between the limits: decode takes what encode refuses (4096 is a valid text length)
    for L in (3073, 3076, 4000, 4096):
        await bus.op(R.MODE_ENC, in_len=L, nwords=2)
        expect_state(bus, R.MODE_ENC, R.TOO_LONG, 0, b"", f"encode {L}")
        await bus.op(R.MODE_DEC, in_len=L if L % 4 == 0 else L - L % 4)
        assert bus.m.st.cls == R.OK
    # refused even when the buffer holds illegal characters (the input is not read)
    await bus.load(b"!" * 4096)
    for L in (4097, M64):
        await bus.op(R.MODE_DEC, in_len=L, nwords=2)
        expect_state(bus, R.MODE_DEC, R.TOO_LONG, 0, b"", "refused over illegal characters")
    await bus.op(R.MODE_DEC, in_len=4096, nwords=2)
    expect_state(bus, R.MODE_DEC, R.BAD_CHAR, 0, b"", "4096 illegal characters")
    # a random sample of large values
    for _ in range(16):
        L = random.getrandbits(random.choice([13, 16, 32, 63, 64])) | (1 << 12)
        L = max(L, 4097)
        mode = random.choice([R.MODE_ENC, R.MODE_DEC])
        await bus.op(mode, in_len=L, nwords=1)
        expect_state(bus, mode, R.TOO_LONG, 0, b"", f"IN_LEN={L:#x}")
