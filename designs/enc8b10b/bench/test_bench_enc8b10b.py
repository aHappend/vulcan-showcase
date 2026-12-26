"""Builder's bench for enc8b10b (proves nothing; the Verifier's tests do). Model: code8b10b.py, copied from the IP
library's codec_8b10b tests (IEEE 802.3 clause 36 tables)."""

from __future__ import annotations

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

from code8b10b import DECODE, K, Encoder, rd_after, to_str

TOP = "enc8b10b"

ID, TX, RX, RD, STATUS, POP, CLEAR, CC, CD, CK, TOTAL = range(11)


def dec_model(code, rd):
    g = to_str(code)
    hit = DECODE.get(g)
    cerr = hit is None
    derr = (not cerr) and rd not in hit[2]
    drd = rd_after(g, rd)
    b, k = (0, 0) if cerr else hit[:2]
    return b, k, int(cerr), int(derr), drd


def entry(code, b, k, cerr, derr, kerr, erd, drd, src):
    return (code | b << 10 | k << 18 | cerr << 19 | derr << 20 | kerr << 21 | erd << 22 | drd << 23 | src << 24
            | 1 << 31)


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.got = []
        cocotb.start_soon(self._mon())

    async def _mon(self):
        while True:
            await RisingEdge(self.dut.clk)
            await ReadOnly()
            if int(self.dut.reg_rvalid.value):
                self.got.append(int(self.dut.reg_rdata.value))

    async def run(self, ops):
        """ops: ('w', addr, data) | ('r', addr) | ('i',), one per cycle, back to back; returns the reads."""
        d = self.dut
        self.got = []
        n = 0
        for op in ops:
            d.reg_write.value = int(op[0] == "w")
            d.reg_read.value = int(op[0] == "r")
            d.reg_addr.value = op[1] if op[0] != "i" else 0
            d.reg_wdata.value = op[2] if op[0] == "w" else 0
            n += op[0] == "r"
            await RisingEdge(d.clk)
        d.reg_write.value = 0
        d.reg_read.value = 0
        for _ in range(3):
            await RisingEdge(d.clk)
        assert len(self.got) == n, f"{len(self.got)} rvalid for {n} reads"
        return self.got


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(4):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    return Bus(dut)


@cocotb.test()
async def test_reset_values(dut):
    bus = await setup(dut)
    r = await bus.run([("r", a) for a in range(12)] + [("r", 0x3FFFF)])
    assert r[0] == 0x454E433842313042, hex(r[0])
    assert r[1:] == [0] * 12, [hex(x) for x in r]
    # writes to read-only registers are ignored, write POP does not pop
    r = await bus.run([("w", TX, 0x00), ("i",), ("w", POP, 0), ("w", STATUS, 0xFF), ("w", TOTAL, 5),
                       ("w", ID, 1), ("r", STATUS), ("r", TOTAL), ("r", ID)])
    assert r == [1, 1, 0x454E433842313042], [hex(x) for x in r]


async def enc_batch(bus, cases):
    """cases: (byte, k, rd); RD set on both sides before each TX write; check each entry."""
    ops = []
    want = []
    for b, k, rd in cases:
        ops += [("w", RD, 0x300 | rd * 3), ("w", TX, b | k << 8)]
        e = Encoder(rd)
        code, kerr = e.lane(b, k)
        db, dk, ce, de, drd = dec_model(code, rd)
        want.append(entry(code, db, dk, ce, de, kerr, e.rd, drd, 0))
    ops += [("w", CLEAR, 0)] + [("r", POP)] * len(cases) + [("r", STATUS), ("r", POP)]
    got = await bus.run([("w", CLEAR, 0xF)] + ops)
    for i, (c, g, w) in enumerate(zip(cases, got, want)):
        assert g == w, f"case {c}: got {g:#x} want {w:#x}"
    assert got[len(cases)] == 0 and got[len(cases) + 1] == 0
    return sum((k and b not in K) for b, k, _ in cases)


@cocotb.test()
async def test_enc_all(dut):
    bus = await setup(dut)
    cases = [(b, k, rd) for rd in (0, 1) for k in (0, 1) for b in range(256)]
    nk = 0
    for i in range(0, len(cases), 32):
        nk += await enc_batch(bus, cases[i:i + 32])
    # KERR counter: one batch of all illegal K at once without clearing
    ill = [(b, 1, 0) for b in range(256) if b not in K][:40]
    r = await bus.run([("w", CLEAR, 0xF)] + [("w", TX, b | 0x100) for b, _, _ in ill] + [("i",), ("r", CK), ("r", CC),
                                                                                           ("r", CD)])
    assert r[0] == 40, r


@cocotb.test()
async def test_dec_all(dut):
    bus = await setup(dut)
    cases = [(c, rd) for rd in (0, 1) for c in range(1024)]
    for i in range(0, len(cases), 32):
        chunk = cases[i:i + 32]
        ops = [("w", CLEAR, 0xF)]
        want = []
        nce = nde = 0
        for c, rd in chunk:
            ops += [("w", RD, 0x200 | rd << 1), ("w", RX, c)]
            db, dk, ce, de, drd = dec_model(c, rd)
            nce += ce
            nde += de
            want.append(entry(c, db, dk, ce, de, 0, 0, drd, 1))
        ops += [("r", POP)] * len(chunk) + [("r", CC), ("r", CD), ("r", CK)]
        got = await bus.run(ops)
        for (c, rd), g, w in zip(chunk, got, want):
            assert g == w, f"code {c:#05x} rd {rd}: got {g:#x} want {w:#x}"
        assert got[len(chunk):] == [nce, nde, 0], (got[len(chunk):], nce, nde)


@cocotb.test()
async def test_loopback(dut):
    bus = await setup(dut)
    rng = random.Random(7)
    enc = Encoder(0)
    drd = 0
    kl = list(K)
    nk = 0
    total = 0
    await bus.run([("w", RD, 0x300), ("w", CLEAR, 0xF)])
    for burst in range(40):
        bs = []
        for _ in range(64):
            p = rng.random()
            if p < 0.1:
                bs.append((rng.choice(kl), 1))
            elif p < 0.12:
                bs.append((rng.choice([b for b in range(256) if b not in K]), 1))
            else:
                bs.append((rng.randrange(256), 0))
        want = []
        for b, k in bs:
            erd0 = enc.rd
            code, kerr = enc.lane(b, k)
            db, dk, ce, de, drd = dec_model(code, drd)
            assert ce == 0 and de == 0
            assert (db, dk) == ((b, k) if not kerr else (b, 0))
            nk += kerr
            want.append(entry(code, db, dk, 0, 0, kerr, enc.rd, drd, 0))
        total += 64
        got = await bus.run([("w", TX, b | k << 8) for b, k in bs] + [("r", STATUS), ("r", STATUS)]
                            + [("r", POP)] * 64 + [("r", CC), ("r", CD), ("r", CK), ("r", RD), ("r", TOTAL)])
        assert got[0] == 63 and got[1] == 64, got[:2]
        for i, (g, w) in enumerate(zip(got[2:66], want)):
            assert g == w, f"burst {burst} item {i}: got {g:#x} want {w:#x}"
        assert got[66:] == [0, 0, nk, enc.rd | drd << 1, total], got[66:]


@cocotb.test()
async def test_overflow_and_conflicts(dut):
    bus = await setup(dut)
    d0 = 0x0B9  # D0.0 RD-
    # 65 back-to-back pushes: the 65th dropped, OVF set, TOTAL counts it
    got = await bus.run([("w", RD, 0x300), ("w", CLEAR, 0xF)] + [("w", RX, d0)] * 65
                        + [("i",), ("r", STATUS), ("r", TOTAL)])
    assert got == [0x140, 65], [hex(x) for x in got]
    # full: POP on the edge of a push -> push dropped (level judged before the edge), 63 left
    got = await bus.run([("w", RX, d0), ("r", POP), ("i",), ("r", STATUS)])
    assert got[0] >> 31 == 1 and got[1] == 0x13F, [hex(x) for x in got]
    # empty FIFO: POP on the push's edge reads 0, the push stays
    got = await bus.run([("w", CLEAR, 0xF), ("w", RX, d0), ("r", POP), ("i",), ("r", STATUS)])
    assert got == [0, 1], [hex(x) for x in got]
    # CLEAR bitwise: CLEAR 0x2 at the push's edge of an illegal code -> pushed, CERR not counted
    got = await bus.run([("w", CLEAR, 0xF), ("w", RX, 0x000), ("w", CLEAR, 0x2), ("i",), ("r", STATUS),
                         ("r", CC), ("r", POP)])
    assert got[0] == 1 and got[1] == 0 and (got[2] >> 19) & 1, [hex(x) for x in got]
    # CLEAR 0x1 at the push's edge: dropped, CERR counted
    got = await bus.run([("w", CLEAR, 0xF), ("w", RX, 0x000), ("w", CLEAR, 0x1), ("i",), ("r", STATUS),
                         ("r", CC)])
    assert got == [0, 1], got
    # RD write at the decode's edge wins; the entry's DRD is still the decode's
    # D0.0 RD- (100111 0100): disparity 0 after, RD stays -; set dec RD + on the same edge
    got = await bus.run([("w", CLEAR, 0xF), ("w", RD, 0x300), ("w", RX, d0), ("w", RD, 0x202), ("i",),
                         ("r", RD), ("r", POP)])
    assert got[0] == 0x2, hex(got[0])
    assert (got[1] >> 23) & 1 == 0 and (got[1] >> 20) & 1 == 0, hex(got[1])
    # read latency exactly one cycle: back-to-back reads return in order
    got = await bus.run([("r", ID), ("r", RD), ("r", ID)])
    assert got == [0x454E433842313042, 2, 0x454E433842313042]
