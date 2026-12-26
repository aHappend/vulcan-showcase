# Builder's bench for wrr_arb (proves nothing; the Verifier's tests/ do). Python reference model of spec §6,
# a cycle-exact bus driver (one access per cycle, reads pipelined), and checks of §2-§5.
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, Timer
from cocotb.utils import get_sim_time

TOP = "wrr_arb"

PERIOD = 10
ID_VALUE = 0x5752524152420001
O_EXPECT = 3


def ref_arb(reqs, w):
    has, h, c, s = False, 0, 0, 0
    out = []
    for r in reqs:
        valid = [((r >> i) & 1) == 1 and w[i] != 0 for i in range(8)]
        if has and valid[h] and c < w[h]:
            g = h
            c += 1
        else:
            st = (h + 1) % 8 if has else s
            g = None
            for p in range(8):
                j = (st + p) % 8
                if valid[j]:
                    g = j
                    break
            if g is not None:
                has, h, c = True, g, 1
            elif has:
                has = False
                s = (h + 1) % 8
        out.append(0 if g is None else (1 << g))
    return out


def pack_words(beats, n_words):
    words = []
    for k in range(n_words):
        v = 0
        for j in range(8):
            i = 8 * k + j
            if i < len(beats):
                v |= (beats[i] & 0xFF) << (8 * j)
        words.append(v)
    return words


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.resp = []
        dut.reg_read.value = 0
        dut.reg_write.value = 0
        dut.reg_addr.value = 0
        dut.reg_wdata.value = 0
        cocotb.start_soon(self._mon())

    @staticmethod
    def edge_now():
        return int(round(get_sim_time("ns") / PERIOD))

    async def _mon(self):
        while True:
            await RisingEdge(self.dut.clk)
            await ReadOnly()
            if int(self.dut.reg_rvalid.value):
                self.resp.append((self.edge_now(), int(self.dut.reg_rdata.value)))

    async def run(self, ops, tail=4):
        """ops: list of ('w', addr, data) | ('r', addr) | None, one per cycle. Returns
        (sample edge of each op, list of (sample edge, rvalid edge, data) per read)."""
        dut = self.dut
        n0 = len(self.resp)
        edges = []
        reads = []
        for op in ops:
            if op is None:
                dut.reg_read.value = 0
                dut.reg_write.value = 0
            elif op[0] == "w":
                dut.reg_read.value = 0
                dut.reg_write.value = 1
                dut.reg_addr.value = op[1]
                dut.reg_wdata.value = op[2]
            else:
                dut.reg_write.value = 0
                dut.reg_read.value = 1
                dut.reg_addr.value = op[1]
            await RisingEdge(dut.clk)
            e = self.edge_now()
            edges.append(e)
            if op is not None and op[0] == "r":
                reads.append(e)
        dut.reg_read.value = 0
        dut.reg_write.value = 0
        for _ in range(tail):
            await RisingEdge(dut.clk)
        got = self.resp[n0:]
        assert len(got) == len(reads), f"{len(reads)} reads, {len(got)} answers"
        out = []
        for t, (er, d) in zip(reads, got):
            assert er == t + 2, f"read sampled at edge {t} answered at edge {er} (L must be 2)"
            out.append((t, er, d))
        return edges, out

    async def write(self, a, d):
        await self.run([("w", a, d)], tail=0)

    async def read(self, a):
        _, r = await self.run([("r", a)])
        return r[0][2]


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, PERIOD, unit="ns").start())
    bus = Bus(dut)
    dut.rst_n.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)
    return bus


async def do_run(bus, w, reqs, length=None, extra_busy_ops=True):
    """Full run: program, START, STATUS every cycle until DONE, read back. Returns (grants, O)."""
    if length is None:
        length = len(reqs)
    if length < 16:
        extra_busy_ops = False
    nw = (length + 7) // 8
    wv = sum((w[i] & 0xF) << (4 * i) for i in range(8))
    rc0 = await bus.read(5)
    ops = [("w", 4, wv), ("w", 3, length)]
    ops += [("w", 0x1000 + k, v) for k, v in enumerate(pack_words(reqs, nw))]
    ops += [("w", 1, 1)]
    i_start = len(ops) - 1
    busy_ops = []
    if extra_busy_ops:
        # BUSY-period writes are ignored; REQ/GRANT read 0
        busy_ops = [("w", 3, 7), ("w", 4, 0x12345678), ("w", 0x1000, 0xFFFFFFFFFFFFFFFF), ("w", 1, 1),
                    ("r", 0x1000), ("r", 0x2000), ("r", 3), ("r", 4)]
    ops += busy_ops
    n_poll = length + 24 - len(busy_ops)
    ops += [("r", 2)] * n_poll
    edges, rd = await bus.run(ops)
    S = edges[i_start]
    busy_reads = rd[:4] if extra_busy_ops else []
    if extra_busy_ops:
        assert busy_reads[0][2] == 0 and busy_reads[1][2] == 0, f"REQ/GRANT during BUSY: {busy_reads[:2]}"
        assert busy_reads[2][2] == length and busy_reads[3][2] == wv, "LEN/WEIGHTS written during BUSY"
    st = rd[4:] if extra_busy_ops else rd
    first_done = None
    for t, _, d in st:
        if t == S + 1:
            assert d & 0x3 == 0x1, f"STATUS right after START: {d:#x}"
        if d & 0x2:
            first_done = t
            assert d == 0x2, f"STATUS at done {d:#x}"
            break
        assert d == 0x1, f"STATUS while running {d:#x} at edge {t} (S={S})"
    assert first_done is not None, "no DONE"
    D = first_done - 1
    O = D - S - length
    # read back
    ops = [("r", 0x2000 + k) for k in range(nw)] + [("r", 6), ("r", 5), ("r", 2)]
    _, rd = await bus.run(ops)
    words = [d for _, _, d in rd[:nw]]
    grants = []
    for k in range(length):
        grants.append((words[k // 8] >> (8 * (k % 8))) & 0xFF)
    # bytes past LEN in the last word are 0
    last = words[-1]
    jlast = (length - 1) % 8
    assert last >> (8 * (jlast + 1)) == 0 if jlast < 7 else True, f"last word padding {last:#x}"
    lastg, rc1, st2 = rd[nw][2], rd[nw + 1][2], rd[nw + 2][2]
    assert rc1 == (rc0 + 1) % (1 << 64), "RUN_COUNT"
    assert st2 == 0x2
    assert lastg == sum(1 for g in grants if g), f"LAST_GRANTS {lastg}"
    return grants, O


def rand_reqs(rng, n):
    p = [rng.choice([0.05, 0.2, 0.5, 0.8, 0.95]) for _ in range(8)]
    return [sum((1 << i) for i in range(8) if rng.random() < p[i]) for _ in range(n)]


async def check_run(bus, w, reqs, tag):
    exp = ref_arb(reqs, w)
    got, O = await do_run(bus, w, reqs)
    for k, (g, e) in enumerate(zip(got, exp)):
        assert g == e, f"{tag}: beat {k}: grant {g:#04x}, expected {e:#04x} (w={w})"
    assert O == O_EXPECT, f"{tag}: O={O}"
    return O


@cocotb.test()
async def test_reset_and_regs(dut):
    bus = await setup(dut)
    edges, rd = await bus.run([("r", a) for a in [0, 1, 2, 3, 4, 5, 6, 7, 8, 0xFFF, 0x3FFFF, 0x2200, 0x1200]])
    vals = [d for _, _, d in rd]
    assert vals[0] == ID_VALUE
    assert vals[1:] == [0] * 12, [hex(v) for v in vals]
    # truncation
    await bus.write(3, 0xFFFF_FFFF_FFFF_E001)
    await bus.write(4, 0xAAAA_BBBB_8765_4321)
    _, rd = await bus.run([("r", 3), ("r", 4)])
    assert rd[0][2] == 0x0001 and rd[1][2] == 0x8765_4321
    # writes to read-only / undefined are ignored
    await bus.run([("w", 0, 1), ("w", 2, 7), ("w", 5, 9), ("w", 6, 9), ("w", 7, 5), ("w", 0x2000, 5)])
    _, rd = await bus.run([("r", 0), ("r", 2), ("r", 5), ("r", 6), ("r", 7)])
    assert [d for _, _, d in rd] == [ID_VALUE, 0, 0, 0, 0]
    # REQ write, read back next cycle (snapshot: a read one edge after the write sees it)
    _, rd = await bus.run([("w", 0x1005, 0x0123456789ABCDEF), ("r", 0x1005), ("w", 0x11FF, 0xFEDC), ("r", 0x11FF)])
    assert rd[0][2] == 0x0123456789ABCDEF and rd[1][2] == 0xFEDC
    # snapshot: a read at the same edge as... next edge after LEN write
    _, rd = await bus.run([("w", 3, 77), ("r", 3)])
    assert rd[0][2] == 77
    # reject LEN=0 and LEN>4096
    for bad in [0, 4097, 8191]:
        await bus.write(3, bad)
        _, rd = await bus.run([("w", 1, 1), ("r", 2), ("r", 5)])
        assert rd[0][2] == 0x4 and rd[1][2] == 0, f"reject LEN={bad}: {rd}"
    # CTRL bit0=0 does nothing
    await bus.write(3, 8)
    _, rd = await bus.run([("w", 1, 0xFFFE), ("r", 2)])
    assert rd[0][2] == 0x4
    # user example; ERR cleared by an accepted START
    w = [3, 3, 0, 0, 0, 0, 0, 0]
    reqs = [0b11, 0b10, 0b11, 0b11, 0b11]
    got, O = await do_run(bus, w, reqs)
    assert got == [1, 2, 2, 2, 1], got
    assert O == O_EXPECT
    # reject after DONE -> 0x6, DONE and LAST_GRANTS kept
    await bus.write(3, 0)
    _, rd = await bus.run([("w", 1, 1), ("r", 2), ("r", 6), ("r", 5)])
    assert rd[0][2] == 0x6 and rd[1][2] == 5 and rd[2][2] == 1, rd
    # second example
    got, O = await do_run(bus, w, [0b01, 0b00, 0b11])
    assert got == [1, 0, 2], got
    # reset in the middle of a run: abandoned, nothing answered
    reqs = [0xFF] * 4096
    await bus.write(3, 4096)
    await bus.write(4, 0x11111111)
    await bus.run([("w", 1, 1)] + [None] * 100, tail=0)
    n0 = len(bus.resp)
    dut.reg_read.value = 1
    dut.reg_addr.value = 2
    await RisingEdge(dut.clk)          # read sampled at edge E
    dut.reg_read.value = 0
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)          # reset sampled at E+1
    dut.rst_n.value = 1
    for _ in range(4):
        await RisingEdge(dut.clk)
    assert len(bus.resp) == n0, "a read pending across reset was answered"
    _, rd = await bus.run([("r", 2), ("r", 5), ("r", 3), ("r", 4)])
    assert [d for _, _, d in rd] == [0, 0, 0, 0]


@cocotb.test()
async def test_random(dut):
    bus = await setup(dut)
    rng = random.Random(12345)
    for n in range(30):
        w = [rng.choice([0, 1, 2, 3, 7, 15, rng.randrange(16)]) for _ in range(8)]
        length = rng.choice([4096, 4096, 1, 2, 7, 8, 9, 1024, rng.randrange(1, 4097)])
        await check_run(bus, w, rand_reqs(rng, length), f"run {n}")
    # same inputs twice -> same grants
    w = [rng.randrange(16) for _ in range(8)]
    reqs = rand_reqs(rng, 4096)
    a, _ = await do_run(bus, w, reqs)
    b, _ = await do_run(bus, w, reqs)
    assert a == b == ref_arb(reqs, w)


@cocotb.test()
async def test_corners(dut):
    bus = await setup(dut)
    rng = random.Random(7)
    await check_run(bus, [rng.randrange(1, 16) for _ in range(8)], [0xFF] * 4096, "allreq")
    single = []
    for i in range(8):
        for ln in [1, 2, 5, 16, 30]:
            single += [1 << i] * ln + [0] * rng.randrange(0, 3)
    single = (single * 10)[:4096]
    await check_run(bus, [rng.randrange(1, 16) for _ in range(8)], single, "single")
    await check_run(bus, [0] * 8, rand_reqs(rng, 4096), "zero")
    await check_run(bus, [1] * 8, rand_reqs(rng, 4096), "ones")
    await check_run(bus, [15] * 8, rand_reqs(rng, 4096), "fifteens")
    await check_run(bus, [0, 5, 0, 15, 1, 0, 3, 0], rand_reqs(rng, 1024), "mixed")
    await check_run(bus, [3, 15, 2, 1, 4, 9, 8, 7], [0xFF if (k % 13) else 0 for k in range(4096)], "gaps")
    await check_run(bus, [4] * 8, [0x80], "len1")
