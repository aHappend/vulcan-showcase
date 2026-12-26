# Builder's bench for idct8x8_host (proves nothing; the Verifier's tests/ do).
# Cycle convention: each loop step is one rising edge E_n. At the falling edge before E_n we read the outputs (the
# values E_n samples) and set the inputs (sampled at E_n).
import math
import random

import numpy as np
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

TOP = "idct8x8_host"

A = np.array([
    [23170, 32138, 30274, 27246, 23170, 18205, 12540, 6393],
    [23170, 27246, 12540, -6393, -23170, -32138, -30274, -18205],
    [23170, 18205, -12540, -32138, -23170, 6393, 30274, 27246],
    [23170, 6393, -30274, -18205, 23170, 27246, -12540, -32138],
    [23170, -6393, -30274, 18205, 23170, -27246, -12540, 32138],
    [23170, -18205, -12540, 32138, -23170, -6393, 30274, -27246],
    [23170, -27246, 12540, 6393, -23170, 32138, -30274, 18205],
    [23170, -32138, 30274, -27246, 23170, -18205, 12540, -6393],
], dtype=np.int64)

ID_VALUE = 0x4944_4354_3838_0001
M64 = (1 << 64) - 1


def model(F):
    F = np.asarray(F, dtype=np.int64).reshape(8, 8)          # F[v][u]
    G = (F @ A.T + (1 << 10)) >> 11                          # G[v][x]
    P = (A @ G + (1 << 20)) >> 21                            # P[y][x]
    return np.clip(P, -256, 255).reshape(64)


def exact(F):
    F = np.asarray(F, dtype=np.float64).reshape(8, 8)
    C = np.array([[(math.sqrt(0.5) if k == 0 else 1.0) * math.cos((2 * n + 1) * k * math.pi / 16) / 2
                   for k in range(8)] for n in range(8)])
    f = C @ F @ C.T
    return np.clip(np.floor(f + 0.5), -256, 255).reshape(64)


def pack(vals, hi_junk=None):
    words = []
    for i in range(16):
        w = 0
        for s in range(4):
            v = int(vals[4 * i + s]) & 0xFFF
            if hi_junk is not None:
                v |= hi_junk[4 * i + s] << 12
            w |= v << (16 * s)
        words.append(w)
    return words


def unpack_res(words):
    out = []
    for w in words:
        for s in range(4):
            v = (w >> (16 * s)) & 0xFFFF
            assert (v >> 8) in (0, 0xFF), f"slot not a sign-extended 9-bit value: {v:#x}"
            out.append(v - 0x10000 if v & 0x8000 else v)
    return np.array(out, dtype=np.int64)


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.edge = 0
        self.pending = []           # edges of accepted reads not yet answered (FIFO)
        self.answers = []           # (edge sampled, data)

    async def step(self, read=None, write=None, rst=False):
        """One rising edge: drive what it samples; record the reg_rvalid it samples."""
        await FallingEdge(self.dut.clk)
        self.edge += 1
        d = self.dut
        d.rst_n.value = 0 if rst else 1
        d.reg_read.value = 1 if read is not None else 0
        d.reg_write.value = 1 if write is not None else 0
        addr, data = (write if write is not None else (read if read is not None else 0, 0))
        if write is None and read is not None:
            addr, data = read, 0
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        await Timer(1, unit="ns")       # inputs settled (reg_rvalid is ANDed with rst_n), still before the edge
        if int(d.reg_rvalid.value):
            self.answers.append((self.edge, int(d.reg_rdata.value)))
        return self.edge

    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def write(self, addr, data):
        return await self.step(write=(addr, data))

    async def read(self, addr, limit=1023):
        """Read and wait for the answer; returns (edge t sampled, edge a answered, data)."""
        n0 = len(self.answers)
        t = await self.step(read=addr)
        for _ in range(limit + 1):
            await self.step()
            if len(self.answers) > n0:
                assert len(self.answers) == n0 + 1
                a, data = self.answers[-1]
                return t, a, data
        raise AssertionError(f"read of {addr} at edge {t} not answered")


async def setup(dut):
    Clock(dut.clk, 10, unit="ns").start()
    bus = Bus(dut)
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    await bus.step(rst=True)
    await bus.step(rst=True)
    return bus


async def write_block(bus, F, gap=0, hi_junk=None):
    words = pack(F, hi_junk)
    s = None
    for i, w in enumerate(words):
        s = await bus.write(i, w)
        if gap:
            await bus.idle(gap)
    return s


async def read_res(bus, gap=0):
    words = []
    for j in range(16):
        _, _, d = await bus.read(16 + j)
        words.append(d)
        if gap:
            await bus.idle(gap)
    return unpack_res(words)


def rand_block(rng, kind):
    if kind == "full":
        return [rng.randint(-2048, 2047) for _ in range(64)]
    if kind == "sparse":
        F = [0] * 64
        for _ in range(rng.randint(1, 6)):
            F[rng.randrange(64)] = rng.randint(-2048, 2047)
        return F
    if kind == "ext":
        return [rng.choice([-2048, 2047, 0, -1, 1]) for _ in range(64)]
    return [rng.randint(-300, 300) for _ in range(64)]


@cocotb.test()
async def t_reset_values_and_map(dut):
    bus = await setup(dut)
    for addr, want in [(0, 0), (15, 0), (16, 0), (31, 0), (32, 0), (33, 0), (34, 0), (35, 0),
                       (36, ID_VALUE), (37, 0), (0x3FFFF, 0), (0x10, 0)]:
        t, a, d = await bus.read(addr)
        assert a == t + 1, f"latency {a - t} at addr {addr}"
        assert d == want, f"addr {addr}: {d:#x} != {want:#x}"
    # COEF readback: low 12 bits sign-extended
    await bus.write(3, 0xF7FF_0800_A123_5FFF)
    _, _, d = await bus.read(3)
    assert d == 0x07FF_F800_0123_FFFF, f"{d:#x}"
    # write to read-only is ignored
    await bus.write(32, 123)
    await bus.write(36, 0)
    _, _, d = await bus.read(32)
    assert d == 0
    _, _, d = await bus.read(36)
    assert d == ID_VALUE
    # read and write on the same edge: write executes, no answer
    n0 = len(bus.answers)
    await bus.step(read=5, write=(5, 0x0000_0000_0000_0123))
    await bus.idle(5)
    assert len(bus.answers) == n0
    _, _, d = await bus.read(5)
    assert d == 0x123


@cocotb.test()
async def t_latency(dut):
    bus = await setup(dut)
    rng = random.Random(1)
    F = rand_block(rng, "full")
    s = await write_block(bus, F)
    # poll BLOCK_COUNT every edge (each read takes 2 edges with the bus master waiting): use STATUS instead
    prev = 0
    c = None
    for _ in range(80):
        t, a, d = await bus.read(32)
        if d != prev:
            c = t - 1   # changed before t; the earlier read at t-2 saw the old value -> c in {t-2, t-1}
            break
    dut._log.info(f"start at {s}, BLOCK_COUNT seen at edge {t}")
    # exact c: start another block and read RES0 right after COEF15 -> a = c + 2
    F2 = rand_block(rng, "full")
    s2 = await write_block(bus, F2)
    t, a, d = await bus.read(16)
    dut._log.info(f"start {s2}, held read at {t}, answered {a}: a - s = {a - s2}")
    assert t == s2 + 1
    assert a - s2 == 34, f"a - s = {a - s2}"
    want = model(F2)
    got = unpack_res([d] + [0] * 15)[:4]
    assert list(got) == list(want[:4])


@cocotb.test()
async def t_completion_edge(dut):
    """c - s by STATUS: read STATUS at every other edge; the busy bit's fall pins c."""
    bus = await setup(dut)
    rng = random.Random(2)
    s = await write_block(bus, rand_block(rng, "full"))
    seen = []
    for _ in range(40):
        t, a, d = await bus.read(35)
        seen.append((t, d))
    # in flight at t iff s <= t-1 and c >= t
    last_busy = max(t for t, d in seen if d & 0x100)
    first_idle = min(t for t, d in seen if not d & 0x100 and t > s)
    dut._log.info(f"s={s} last busy read at {last_busy}, first idle at {first_idle}")
    assert all((d & 0xFF) == (1 if d & 0x100 else 0) for _, d in seen)
    # c >= last_busy, c < first_idle
    assert last_busy - s <= 32 < first_idle - s
    # the same at the other parity: reads at s + 2, s + 4, ...
    s = await write_block(bus, rand_block(rng, "full"))
    await bus.idle(1)
    seen = []
    for _ in range(40):
        t, a, d = await bus.read(35)
        seen.append((t, d))
    last_busy = max(t for t, d in seen if d & 0x100)
    first_idle = min(t for t, d in seen if not d & 0x100 and t > s)
    dut._log.info(f"s={s} last busy read at {last_busy}, first idle at {first_idle}")
    assert last_busy - s == 32 and first_idle - s == 34, (last_busy - s, first_idle - s)


@cocotb.test()
async def t_random_blocks(dut):
    bus = await setup(dut)
    rng = random.Random(3)
    worst = 0
    n = 0
    for b in range(240):
        kind = ["full", "sparse", "ext", "small"][b % 4]
        F = rand_block(rng, kind)
        junk = [rng.randrange(16) for _ in range(64)] if b % 3 == 0 else None
        gap = rng.choice([0, 0, 0, 1, 3])
        await write_block(bus, F, gap=gap, hi_junk=junk)
        if rng.random() < 0.1:
            await bus.idle(rng.choice([1, 20, 250]))
        got = await read_res(bus, gap=rng.choice([0, 0, 2]))
        want = model(F)
        assert np.array_equal(got, want), f"block {b}: {got} != {want}"
        worst = max(worst, int(np.max(np.abs(got - exact(F)))))
        n += 1
        _, _, d = await bus.read(32)
        assert d == n
        _, _, d = await bus.read(33)
        assert d == n
    _, _, d = await bus.read(34)
    assert d == 0
    dut._log.info(f"{n} blocks, worst |err| vs exact = {worst}")
    assert worst <= 1


@cocotb.test()
async def t_overlap_and_ignore(dut):
    """Starts every 8 edges (only COEF15 rewritten), COEF15 writes too close are ignored."""
    bus = await setup(dut)
    rng = random.Random(4)
    F = rand_block(rng, "full")
    await write_block(bus, F)
    _ = await read_res(bus)
    base = list(F)
    blocks = []
    for i in range(6):
        Fi = base[:60] + [rng.randint(-2048, 2047) for _ in range(4)]
        w = pack(Fi)[15]
        await bus.write(15, w)
        blocks.append(Fi)
        await bus.idle(7)          # next write 8 edges later
    # STATUS now: blocks within 32 edges in flight
    _, _, st = await bus.read(35)
    dut._log.info(f"STATUS {st:#x}")
    assert (st & 0xFF) >= 3
    got = await read_res(bus)
    assert np.array_equal(got, model(blocks[-1]))
    _, _, d = await bus.read(32)
    assert d == 7
    # too close: write COEF15 at e and e+1..e+7 -> 1 start, 7 ignored
    for k in range(8):
        await bus.write(15, pack(blocks[0])[15] if k == 0 else 0)
    _, _, d = await bus.read(34)
    assert d == 7, f"ignored {d}"
    _, _, d = await bus.read(33)
    assert d == 8
    got = await read_res(bus)
    assert np.array_equal(got, model(blocks[0]))
    _, _, d = await bus.read(15)
    assert d == 0       # COEF15 still written by the ignored writes
    _, _, d = await bus.read(32)
    assert d == 8


@cocotb.test()
async def t_window_and_reset(dut):
    bus = await setup(dut)
    rng = random.Random(5)
    F = rand_block(rng, "full")
    s = await write_block(bus, F)
    # held read; in its window another read (ignored) and a write
    n0 = len(bus.answers)
    t = await bus.step(read=17)
    await bus.step(read=32)                   # ignored
    await bus.step(write=(0, 0x5))            # executed
    for _ in range(60):
        await bus.step()
    assert len(bus.answers) == n0 + 1, f"answers {bus.answers[n0:]}"
    a, d = bus.answers[-1]
    assert a == s + 34
    assert unpack_res([d] + [0] * 15)[:4].tolist() == model(F)[4:8].tolist()
    _, _, d = await bus.read(0)
    assert d == 5
    # reset while a read is held: no answer, everything back to 0
    s = await write_block(bus, F)
    n0 = len(bus.answers)
    await bus.step(read=16)
    await bus.idle(3)
    await bus.step(rst=True)
    for _ in range(60):
        await bus.step()
    assert len(bus.answers) == n0
    for addr in [0, 16, 31, 32, 33, 34, 35]:
        _, _, d = await bus.read(addr)
        assert d == 0, f"{addr}: {d:#x}"
    # reset on the edge an answer would be sampled: no rvalid
    n0 = len(bus.answers)
    await bus.step(read=36)
    await bus.step(rst=True)
    await bus.idle(3)
    assert len(bus.answers) == n0
    # COEF15 written on the first valid edge after reset: a start
    await bus.step(rst=True)
    s = await bus.write(15, pack(F)[15])
    t, a, d = await bus.read(16)
    assert a - s == 34, f"a - s = {a - s}"
    assert unpack_res([d] + [0] * 15)[:4].tolist() == model([0] * 60 + list(F[60:]))[:4].tolist()
    _, _, d = await bus.read(33)
    assert d == 1
    # start right after reset
    await bus.step(rst=True)
    s = await write_block(bus, F)
    t, a, d = await bus.read(16)
    assert a - s == 34
    got = await read_res(bus)
    assert np.array_equal(got, model(F))
