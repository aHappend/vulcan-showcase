"""The Builder's bench of cobs (spec/architecture.md): proves nothing, tries the RTL.

Bus: inputs are driven just after a rising edge, so the next edge samples them (edge t). A read's answer is counted
in k = the edge at which rvalid is sampled high, minus t: rvalid is looked at in ReadOnly after edge t+k-1.
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

TOP = "cobs"

ID, STATUS, MODE, SCLR, COMMIT, GO, RESCLR = 0, 1, 2, 3, 4, 5, 6
ENC_LEN, RES_COUNT, RES_LEN0 = 8, 9, 0xA
ENC_COUNT, GOOD, ERRC, ETRUNC, ELONG, EEMPTY, OVF, REJ, DECB = range(0x10, 0x19)
TX, DIN, ENCD, RESD, WAIT = 0x1000, 0x2000, 0x4000, 0x5000, 0x20000
CNTS = list(range(0x10, 0x19))
M64 = (1 << 64) - 1


def u(sig):
    v = sig.value
    return v.to_unsigned() if hasattr(v, "to_unsigned") else int(v)


# ---------------------------------------------------------------------------------------------------------------
# reference
# ---------------------------------------------------------------------------------------------------------------
def encode(pkt, short=False):
    out, blk = [], []
    data = list(pkt) + [0]
    after_ff = False
    for i, b in enumerate(data):
        if b == 0:
            if not (short and i == len(pkt) and after_ff and not blk):
                out += [len(blk) + 1] + blk
            blk, after_ff = [], False
        else:
            blk.append(b)
            after_ff = False
            if len(blk) == 254:
                out += [0xFF] + blk
                blk, after_ff = [], True
    return out + [0]


class DecModel:
    """D-2 .. D-6: the slots, the counters, last_err."""

    def __init__(self):
        self.cnt = 0
        self.ff = False
        self.zp = False
        self.infr = False
        self.cur = []
        self.slots = []
        self.c = {k: 0 for k in ("good", "err", "trunc", "long", "empty", "ovf", "bytes")}
        self.last_err = 0

    def frame_reset(self):
        self.cnt, self.ff, self.zp, self.infr, self.cur = 0, False, False, False, []

    def feed(self, b):
        self.c["bytes"] += 1
        if b == 0:
            if self.infr:
                n = len(self.cur)
                if self.cnt != 0:
                    kind = "trunc"
                elif n > 1024:
                    kind = "long"
                elif n == 0:
                    kind = "empty"
                else:
                    kind = "good"
                if kind == "good":
                    if len(self.slots) < 4:
                        self.slots.append(list(self.cur))
                        self.c["good"] += 1
                    else:
                        self.c["ovf"] += 1
                else:
                    self.c["err"] += 1
                    self.c[kind] += 1
                    self.last_err = {"trunc": 1, "long": 2, "empty": 3}[kind]
            self.frame_reset()
        elif self.cnt == 0:
            if not self.infr:
                self.infr, self.cur = True, []
            if self.zp:
                self.cur.append(0)
            self.cnt, self.ff = b - 1, b == 0xFF
            self.zp = self.cnt == 0 and not self.ff
        else:
            self.cur.append(b)
            self.cnt -= 1
            self.zp = self.cnt == 0 and not self.ff


def words(bs):
    bs = list(bs)
    return [sum(b << (8 * i) for i, b in enumerate(bs[w:w + 8])) for w in range(0, len(bs), 8)]


# ---------------------------------------------------------------------------------------------------------------
# bus
# ---------------------------------------------------------------------------------------------------------------
class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.cycle = 0
        self.rv_pulses = 0
        self.rv_err = None

    async def counter(self):
        prev = 0
        while True:
            await RisingEdge(self.dut.clk)
            self.cycle += 1
            await ReadOnly()
            rv = u(self.dut.reg_rvalid)
            if rv and prev and self.rv_err is None:
                self.rv_err = f"rvalid high two cycles at {self.cycle}"
            if rv and u(self.dut.rst_n) == 0 and self.rv_err is None:
                self.rv_err = f"rvalid while rst_n low at {self.cycle}"
            prev = rv

    async def edge(self, n=1):
        for _ in range(n):
            await RisingEdge(self.dut.clk)

    async def write(self, idx, val):
        d = self.dut
        d.reg_write.value = 1
        d.reg_addr.value = idx
        d.reg_wdata.value = val & M64
        await RisingEdge(d.clk)
        d.reg_write.value = 0

    async def read_k(self, idx, limit=1100):
        d = self.dut
        d.reg_read.value = 1
        d.reg_addr.value = idx
        await RisingEdge(d.clk)             # edge t
        d.reg_read.value = 0
        for k in range(1, limit):
            await ReadOnly()                # (t+k-1, t+k)
            if u(d.reg_rvalid):
                v = u(d.reg_rdata)
                await RisingEdge(d.clk)     # edge t+k
                return v, k
            await RisingEdge(d.clk)
        raise AssertionError(f"read {idx:#x} not answered")

    async def read(self, idx):
        v, k = await self.read_k(idx)
        if not idx & 0x20000:
            assert k == 2, f"read {idx:#x} answered at k={k}"
        return v

    async def wait_idle(self, bound):
        """WAIT reads until one answers busy=0; returns cycles from the call's start to that answer's edge."""
        c0 = self.cycle
        alias = 0
        while True:
            st, k = await self.read_k(WAIT + alias)
            alias = (alias + 1) & 0x1FFFF
            if not st & 1:
                return self.cycle - c0
            assert self.cycle - c0 <= bound, f"busy past {bound} cycles"

    async def counters(self):
        return [await self.read(i) for i in CNTS]


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    bus = Bus(dut)
    cocotb.start_soon(bus.counter())
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    await bus.edge(5)
    dut.rst_n.value = 1
    await bus.edge(2)
    return bus


def enc_bound(L):
    return 2 * L + -(-L // 254) + 64


async def put_tx(bus, pkt):
    for w, v in enumerate(words(pkt)):
        await bus.write(TX + w, v)


async def put_din(bus, stream):
    for w, v in enumerate(words(stream)):
        await bus.write(DIN + w, v)


async def read_masked(bus, base, nbytes, nwords):
    return [await bus.read(base + w) for w in range(nwords)]


def exp_words(bs, nwords):
    ws = words(bs) + [0] * nwords
    return ws[:nwords]


async def check_slots(bus, slots, tag=""):
    rc = await bus.read(RES_COUNT)
    assert rc == len(slots), f"{tag} RES_COUNT {rc} != {len(slots)}"
    for k in range(4):
        ln = await bus.read(RES_LEN0 + k)
        want = len(slots[k]) if k < len(slots) else 0
        assert ln == want, f"{tag} RES_LEN[{k}] {ln} != {want}"
    for k, s in enumerate(slots):
        nw = min(128, len(s) // 8 + 1)
        got = [await bus.read(RESD + 128 * k + w) for w in range(nw)]
        assert got == exp_words(s, nw), f"{tag} RES_DATA slot {k} differs"
    for k in range(len(slots), 4):
        v = await bus.read(RESD + 128 * k)
        assert v == 0, f"{tag} empty slot {k} reads {v:#x}"


async def loop_packet(bus, pkt, check_cycles=True):
    await bus.write(MODE, 1)
    await bus.write(RESCLR, 0)
    c0 = await bus.counters()
    await put_tx(bus, pkt)
    await bus.write(COMMIT, len(pkt))
    cyc = await bus.wait_idle(enc_bound(len(pkt)) + 2000)
    if check_cycles:
        assert cyc <= enc_bound(len(pkt)) + 4, f"encode took {cyc} > bound {enc_bound(len(pkt))}"
    st = await bus.read(STATUS)
    assert st & 1 == 0 and st & 2, f"STATUS {st:#x}"
    e = encode(pkt)
    el = await bus.read(ENC_LEN)
    assert el == len(e), f"ENC_LEN {el} != {len(e)}"
    nw = min(256, len(e) // 8 + 1)
    got = [await bus.read(ENCD + w) for w in range(nw)]
    assert got == exp_words(e, nw), "ENC_DATA differs"
    await check_slots(bus, [list(pkt)], "loop")
    c1 = await bus.counters()
    d = [(b - a) & M64 for a, b in zip(c0, c1)]
    assert d == [1, 1, 0, 0, 0, 0, 0, 0, len(e)], f"counter deltas {d}"
    return cyc


async def direct_stream(bus, stream, model, gos=None):
    """Feeds `stream` with DEC_GO (split at `gos` positions) and checks every result against the model."""
    c0 = await bus.counters()
    cuts = [0] + (gos or []) + [len(stream)]
    for a, b in zip(cuts, cuts[1:]):
        part = stream[a:b]
        await put_din(bus, part)
        await bus.write(GO, len(part))
        cyc = await bus.wait_idle(len(part) + 2000)
        assert cyc <= len(part) + 32 + 4, f"decode took {cyc} > {len(part) + 32}"
        for x in part:
            model.feed(x)
    c1 = await bus.counters()
    d = [(b - a) & M64 for a, b in zip(c0, c1)]
    return d


def model_deltas(m0, m1):
    keys = ("good", "err", "trunc", "long", "empty", "ovf")
    return [0] + [m1[k] - m0[k] for k in keys] + [0, m1["bytes"] - m0["bytes"]]


async def direct_check(bus, stream, gos=None, tag=""):
    await bus.write(MODE, 0)
    await bus.write(RESCLR, 0)
    m = DecModel()
    before = dict(m.c)
    d = await direct_stream(bus, stream, m, gos)
    assert d == model_deltas(before, m.c), f"{tag} counter deltas {d} != {model_deltas(before, m.c)}"
    await check_slots(bus, m.slots, tag)
    if m.c["err"]:
        st = await bus.read(STATUS)
        assert st & 8, f"{tag} STATUS.err not set"
        assert (st >> 16) & 3 == m.last_err, f"{tag} last_err {(st >> 16) & 3} != {m.last_err}"
        await bus.write(SCLR, 0)
    in_frame = await bus.read(STATUS) >> 5 & 1
    assert in_frame == int(m.infr), f"{tag} in_frame {in_frame}"
    return m


def rand_pkt(rng, n=None):
    n = n or rng.randint(1, 1024)
    p0 = rng.choice([0.0, 0.01, 0.1, 0.5, 0.9, 1.0])
    return [0 if rng.random() < p0 else rng.randint(1, 255) for _ in range(n)]


# ---------------------------------------------------------------------------------------------------------------
# tests
# ---------------------------------------------------------------------------------------------------------------
@cocotb.test()
async def test_basic(dut):
    bus = await setup(dut)
    assert await bus.read(ID) == 0x434F_4253_0001_0000
    for idx in [STATUS, MODE, ENC_LEN, RES_COUNT, 0xA, 0xB, 0xC, 0xD] + CNTS:
        assert await bus.read(idx) == 0, f"reset value of {idx:#x}"
    for idx in [3, 4, 5, 6, 7, 0xE, 0xF, 0x19, 0x1000, 0x107F, 0x1080, 0x2000, 0x4000, 0x40FF, 0x5000, 0x51FF,
                0x5200, 0x1FFFF]:
        assert await bus.read(idx) == 0, f"{idx:#x} reads non-zero"
    for a in [0x20000, 0x2ABCD, 0x3FFFF]:
        v, k = await bus.read_k(a)
        assert k == 2 and v == 0, f"WAIT idle k={k} v={v:#x}"
    # MODE: only bit 0
    await bus.write(MODE, M64)
    assert await bus.read(MODE) == 1
    assert await bus.read(STATUS) == 2
    await bus.write(MODE, 0)
    # back-to-back accesses (spacing 0) and undefined writes do nothing
    await bus.write(0x7, 123)
    await bus.write(0x1080, 123)
    await bus.write(0x10, 5)
    assert await bus.read(REJ) == 0 and await bus.read(ENC_COUNT) == 0
    assert bus.rv_err is None, bus.rv_err


@cocotb.test()
async def test_examples(dut):
    bus = await setup(dut)
    for pkt in [[0x11, 0x22, 0x00, 0x33], [0x00], [0x11] * 254, [0x11] * 255, [0x00] * 1024, [0x11] * 1024,
                [7]]:
        await loop_packet(bus, pkt)
    assert encode([0x11, 0x22, 0, 0x33]) == [3, 0x11, 0x22, 2, 0x33, 0]
    assert encode([0]) == [1, 1, 0]
    assert encode([0x11] * 254) == [0xFF] + [0x11] * 254 + [1, 0]
    assert encode([0x11] * 255) == [0xFF] + [0x11] * 254 + [2, 0x11, 0]
    assert bus.rv_err is None, bus.rv_err


@cocotb.test()
async def test_worst_cycles(dut):
    bus = await setup(dut)
    worst = ([0x11] * 254 + [0] * 3) * 3 + [0x22] * 253
    assert len(worst) == 1024
    cyc = await loop_packet(bus, worst)
    dut._log.info(f"worst arrangement L=1024: {cyc} cycles from COMMIT to busy=0 (bound {enc_bound(1024)})")
    # direct mode too: no decoder
    await bus.write(MODE, 0)
    await put_tx(bus, worst)
    await bus.write(COMMIT, 1024)
    cyc2 = await bus.wait_idle(5000)
    dut._log.info(f"worst arrangement L=1024 direct mode: {cyc2} cycles")
    assert cyc2 <= enc_bound(1024)


@cocotb.test()
async def test_loop_random(dut):
    bus = await setup(dut)
    rng = random.Random(1)
    cats = [[0] * n for n in (1, 254, 255, 1024)]
    cats += [[rng.randint(1, 255) for _ in range(n)] for n in (1, 253, 254, 255, 508, 509, 1024)]
    for m in (254, 508, 762):
        for off in (-2, -1, 0, 1, 2):
            n = min(1024, m + 10)
            p = [rng.randint(1, 255) for _ in range(n)]
            if 0 <= m + off < n:
                p[m + off] = 0
            cats.append(p)
    pk = cats + [rand_pkt(rng) for _ in range(150)] + [rand_pkt(rng, rng.randint(1, 20)) for _ in range(50)]
    for i, p in enumerate(pk):
        await loop_packet(bus, p)
    dut._log.info(f"{len(pk)} loop packets")
    assert bus.rv_err is None, bus.rv_err


@cocotb.test()
async def test_direct(dut):
    bus = await setup(dut)
    rng = random.Random(2)
    a = [0x11] * 254
    b = [rng.randint(1, 255) for _ in range(508)]
    await direct_check(bus, encode(a), tag="254 long")
    await direct_check(bus, encode(a, short=True), tag="254 short")
    await direct_check(bus, encode(b, short=True), tag="508 short")
    await direct_check(bus, [0, 0] + encode([5, 0, 6]) + [0, 0, 0] + encode(a, True) + encode([0]) + [0],
                       tag="extra 00")
    pk = [rand_pkt(rng, rng.randint(1, 300)) for _ in range(4)]
    s = sum((encode(p) for p in pk), [])
    await direct_check(bus, s, tag="4 packets")
    # a packet over two GOs, and over three
    s = encode(rand_pkt(rng, 700)) + encode([1, 2, 3])
    await direct_check(bus, s, gos=[100], tag="2 GOs")
    await direct_check(bus, s, gos=[1, 400], tag="3 GOs")
    # overflow: 6 good packets
    pk = [rand_pkt(rng, rng.randint(1, 100)) for _ in range(6)]
    s = sum((encode(p) for p in pk), [])
    m = await direct_check(bus, s, tag="overflow")
    assert m.c["ovf"] == 2
    st = await bus.read(STATUS)
    assert st & 0x10 and st & 0x40 and (st >> 8) & 7 == 4, f"STATUS {st:#x}"
    # a full 8192-byte GO
    pk = [rand_pkt(rng, 1024) for _ in range(9)]
    s = sum((encode(p) for p in pk), [])[:8192]
    await direct_check(bus, s, tag="8192")
    assert bus.rv_err is None, bus.rv_err


@cocotb.test()
async def test_err(dut):
    bus = await setup(dut)
    rng = random.Random(3)
    ff = [0xFF] + [0x11] * 254
    good = encode([0x22])
    cases = [
        ([3, 0x11, 0, 2, 0x22, 0], "trunc then good"),
        ([3, 0x11, 0, 0x22, 0], "user example +2"),
        ([0, 0, 1, 0, 2, 0x33, 0], "empty"),
        (ff * 5 + [0] + good, "long 5 FF"),
        (ff * 4 + [2, 0x33, 0] + good, "long 1021+1+1=1023? no"),
        (ff * 4 + [6, 1, 2, 3, 4, 5, 0] + good, "long 1025"),
        (ff * 4 + [5, 1, 2, 3, 4, 0] + good, "exactly 1024 via 01? (1016+4+..)"),
        (ff * 5 + [3, 1, 0] + good, "long ending mid-block -> trunc"),
        ([0xFF] + [0x11] * 100 + [0] + good, "FF truncated"),
        ([1, 0], "lone empty"),
        ([1, 1, 0], "one zero byte: good"),
    ]
    for s, tag in cases:
        await direct_check(bus, s, tag=tag)
    # an over-long packet at RES_COUNT 1, 2, 3, and a truncated one that wrote part of its slot
    for k in (1, 2, 3):
        pre = sum((encode(rand_pkt(rng, rng.randint(1, 1024))) for _ in range(k)), [])
        await direct_check(bus, pre + ff * 6 + [0] + good, tag=f"long at {k}")
        await direct_check(bus, pre + [0x80] + [0x44] * 50 + [0] + good, tag=f"trunc at {k}")
    # with all 4 full
    pre = sum((encode([9] * 1024) for _ in range(4)), [])
    await direct_check(bus, pre + ff * 6 + [0] + good, tag="long at 4")
    # random bad streams
    for i in range(120):
        parts = []
        for _ in range(rng.randint(1, 5)):
            kind = rng.choice(["good", "trunc", "long", "empty", "extra"])
            if kind == "good":
                parts += encode(rand_pkt(rng, rng.randint(1, 400)))
            elif kind == "trunc":
                e = encode(rand_pkt(rng, rng.randint(2, 400)))
                cut = rng.randint(1, len(e) - 2)
                parts += e[:cut] + [0]
            elif kind == "long":
                parts += encode(rand_pkt(rng, rng.randint(1025, 1100)))
            elif kind == "empty":
                parts += [1, 0]
            else:
                parts += [0] * rng.randint(1, 3)
        await direct_check(bus, parts[:8192], tag=f"random {i}")
    assert bus.rv_err is None, bus.rv_err


@cocotb.test()
async def test_reject(dut):
    bus = await setup(dut)
    rej = 0

    async def expect_rej(n, tag):
        nonlocal rej
        rej += n
        r = await bus.read(REJ)
        assert r == rej, f"{tag}: REJ_COUNT {r} != {rej}"
        st = await bus.read(STATUS)
        assert st & 4, f"{tag}: rej not set"

    await bus.write(MODE, 1)
    await put_tx(bus, [5, 6, 7])
    for L in (0, 1025, (1 << 32) + 1, M64):
        await bus.write(COMMIT, L)
        assert await bus.read(STATUS) & 1 == 0
        await expect_rej(1, f"COMMIT {L:#x}")
    assert await bus.read(ENC_COUNT) == 0 and await bus.read(ENC_LEN) == 0
    await bus.write(GO, 10)                     # loop mode
    await expect_rej(1, "GO in loop")
    await bus.write(SCLR, 0)
    assert await bus.read(STATUS) & 4 == 0
    await bus.write(MODE, 0)
    for N in (0, 8193, (1 << 40) + 5):
        await bus.write(GO, N)
        await expect_rej(1, f"GO {N:#x}")
    # writes while busy
    await bus.write(MODE, 1)
    await bus.write(RESCLR, 0)
    pkt = [0x11] * 1024
    await put_tx(bus, pkt)
    await bus.write(COMMIT, 1024)
    assert await bus.read(STATUS) & 1
    for idx, v in [(TX, 0), (TX + 5, 0), (DIN, 1), (MODE, 0), (COMMIT, 5), (GO, 5), (RESCLR, 0)]:
        await bus.write(idx, v)
    await bus.write(SCLR, 0)                    # accepted while busy
    await bus.write(0x7, 1)                     # undefined: not counted
    assert await bus.read(STATUS) & 0x7 == 0x3, "busy, loop, rej cleared"
    rej += 7
    assert await bus.read(REJ) == rej
    await bus.wait_idle(enc_bound(1024) + 100)
    await check_slots(bus, [pkt], "after busy writes")
    assert await bus.read(MODE) == 1
    # TXBUF kept its bytes: commit again
    await loop_packet(bus, pkt)
    assert bus.rv_err is None, bus.rv_err


@cocotb.test()
async def test_wait(dut):
    bus = await setup(dut)
    await bus.write(MODE, 0)
    await put_tx(bus, [0x11] * 1024)
    await bus.write(COMMIT, 1024)
    v, k = await bus.read_k(WAIT + 7)
    assert k == 960 and v & 1, f"busy WAIT k={k} v={v:#x}"
    v, k = await bus.read_k(WAIT + 8)
    assert v & 1 == 0 and 2 <= k < 960, f"second WAIT k={k} v={v:#x}"
    v, k = await bus.read_k(WAIT + 9)
    assert k == 2 and v & 1 == 0
    # exact: k is the first with busy 0 in (t+k-1, t+k): poll STATUS in the same run to compare
    await bus.write(COMMIT, 20)
    v, k = await bus.read_k(WAIT)
    dut._log.info(f"WAIT after COMMIT 20: k={k}")
    assert v & 1 == 0 and 2 <= k <= enc_bound(20)
    assert bus.rv_err is None, bus.rv_err


@cocotb.test()
async def test_reset_inflight(dut):
    bus = await setup(dut)
    d = dut
    # a normal read, reset at the edge after it
    d.reg_read.value = 1
    d.reg_addr.value = ID
    await RisingEdge(d.clk)
    d.reg_read.value = 0
    d.rst_n.value = 0
    for _ in range(4):
        await ReadOnly()
        assert u(d.reg_rvalid) == 0
        await RisingEdge(d.clk)
    d.rst_n.value = 1
    for _ in range(4):
        await ReadOnly()
        assert u(d.reg_rvalid) == 0, "read before reset answered"
        await RisingEdge(d.clk)
    # a WAIT pending through a reset
    await put_tx(bus, [0x11] * 1024)
    await bus.write(COMMIT, 1024)
    d.reg_read.value = 1
    d.reg_addr.value = WAIT
    await RisingEdge(d.clk)
    d.reg_read.value = 0
    await bus.edge(100)
    d.rst_n.value = 0
    await bus.edge(3)
    d.rst_n.value = 1
    for _ in range(1000):
        await ReadOnly()
        assert u(d.reg_rvalid) == 0, "WAIT before reset answered"
        await RisingEdge(d.clk)
    assert await bus.read(STATUS) == 0
    assert await bus.read(ENC_LEN) == 0
    assert bus.rv_err is None, bus.rv_err
