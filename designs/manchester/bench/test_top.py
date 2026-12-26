"""Builder's bench for the top manchester: register bus (Lrd = 2, back-to-back and posted accesses), loopback with
flips against the per-edge model, rejects, overflow, underflow, receive drop.  Proves nothing (bench/)."""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

import model as M

TOP = "manchester"

ID, VERSION, CTRL, DIV, TX_DATA, TX_START, CLEAR = 0x00, 0x01, 0x20, 0x21, 0x22, 0x23, 0x24
FLIP0, STATUS, TX_LEVEL, RX_DATA, RX_LEN, RX_LEVEL, LAST_REJ, TX_DIVA = 0x28, 0x30, 0x31, 0x32, 0x33, 0x34, 0x35, 0x36
CNT = {n: 0x40 + i for i, n in enumerate(
    ["TX_FRAMES", "RX_FRAMES", "INVALID", "START_REJ", "TX_OVF", "RX_DROP", "RXD_UNDER", "RXL_UNDER", "RESID",
     "RX_BYTES"])}


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.reads = 0
        self.rvalids = 0
        cocotb.start_soon(self._mon())

    async def _mon(self):
        while True:
            await FallingEdge(self.dut.clk)
            if int(self.dut.reg_rvalid.value):
                self.rvalids += 1

    async def write(self, addr, data):
        d = self.dut
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data & ((1 << 64) - 1)
        await FallingEdge(d.clk)
        d.reg_write.value = 0

    async def read(self, addr):
        d = self.dut
        d.reg_read.value = 1
        d.reg_addr.value = addr
        self.reads += 1
        await FallingEdge(d.clk)          # sampled at edge r
        d.reg_read.value = 0
        assert int(d.reg_rvalid.value) == 0
        await FallingEdge(d.clk)          # after edge r + 1: Lrd = 2
        assert int(d.reg_rvalid.value) == 1, "no rvalid 2 cycles after the read"
        return int(d.reg_rdata.value)


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(4):
        await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    await FallingEdge(dut.clk)
    return Bus(dut)


async def counters(bus):
    return {n: await bus.read(a) for n, a in CNT.items()}


async def send_frame(bus, data, D, flips, loop=1):
    await bus.write(CLEAR, 1)
    await bus.write(CTRL, loop)
    await bus.write(DIV, D)
    for k, (en, pos) in enumerate(flips):
        await bus.write(FLIP0 + k, (int(en) << 16) | pos)
    for b in data:
        await bus.write(TX_DATA, b)
    await bus.write(TX_START, len(data))
    st = await bus.read(STATUS)            # posted write, read at w + 1
    assert st & 1, f"TX_BUSY not set right after TX_START: {st:#x}"
    for _ in range(100000):
        st = await bus.read(STATUS)
        if st & 0x80:
            return st
    raise AssertionError("never idle")


async def read_frames(bus, nframes):
    out = []
    for _ in range(nframes):
        v = await bus.read(RX_LEN)
        assert v & (1 << 16), f"RX_LEN empty: {v:#x}"
        n, r = v & 0x7FF, (v >> 12) & 7
        bs = []
        for _ in range(n):
            d = await bus.read(RX_DATA)
            assert d & 0x100
            bs.append(d & 0xFF)
        out.append((bs, n, r))
    return out


@cocotb.test()
async def test_loop(dut):
    rng = random.Random(5)
    bus = await setup(dut)
    assert await bus.read(ID) == 0x4D414E43
    assert await bus.read(VERSION) == 2
    assert await bus.read(STATUS) == 0xB4
    assert await bus.read(DIV) == 100
    assert await bus.read(TX_DIVA) == 100
    assert await bus.read(0x12345) == 0
    for t in range(70):
        D = rng.choice([16, 17, 18, 20, 33, 100])
        N = rng.choice([1, 1024]) if t % 10 == 9 and D <= 20 else rng.randint(1, 24)
        data = [rng.randrange(256) for _ in range(N)]
        B2 = 2 * (8 * N + 1)
        flips = [(0, rng.randrange(65536)) for _ in range(8)]
        if t % 3 == 0:
            flips = [(rng.random() < 0.8, rng.randrange(B2 + 4)) for _ in range(8)]
        c0 = await counters(bus)
        st = await send_frame(bus, data, D, flips)
        want, inv = M.loop_frame(data, D, flips)
        lvl = await bus.read(RX_LEVEL)
        assert lvl & 0x7FF == sum(len(f[0]) for f in want) and (lvl >> 32) == len(want), \
            f"t={t} RX_LEVEL {lvl:#x}, model {want}"
        got = await read_frames(bus, len(want))
        assert got == want, f"t={t} D={D} N={N} flips={flips}: got {got} want {want}"
        c1 = await counters(bus)
        dl = {k: (c1[k] - c0[k]) % (1 << 32) for k in c0}
        assert dl["TX_FRAMES"] == 1
        assert dl["RX_FRAMES"] == len(want)
        assert dl["INVALID"] == inv
        assert dl["RESID"] == sum(1 for f in want if f[2])
        assert dl["RX_BYTES"] == sum(f[1] for f in want)
        assert dl["RX_DROP"] == 0
        st = await bus.read(STATUS)
        assert st == 0xF4, f"STATUS {st:#x}"
        if not any(en for en, _ in flips):
            assert want == [(data, N, 0)] and inv == 0


@cocotb.test()
async def test_buf(dut):
    rng = random.Random(6)
    bus = await setup(dut)
    # rejects
    await bus.write(TX_START, 0)
    assert await bus.read(LAST_REJ) == 0x2 | 0x0
    await bus.write(TX_DATA, 0x11)
    await bus.write(TX_START, 2)
    assert await bus.read(LAST_REJ) == 0x4
    await bus.write(DIV, 15)
    await bus.write(TX_START, 1)
    assert await bus.read(LAST_REJ) == 0x8
    await bus.write(DIV, 0x10000)
    await bus.write(TX_START, 1 << 40)
    assert await bus.read(LAST_REJ) == 0x8 | 0x4 | 0x2
    assert await bus.read(CNT["START_REJ"]) == 4
    assert (await bus.read(STATUS)) & (1 << 9)
    await bus.write(DIV, 16)
    await bus.write(CTRL, 1)
    await bus.write(TX_START, 1)
    await bus.write(TX_START, 1)                # busy
    assert await bus.read(LAST_REJ) == 0x1
    while not (await bus.read(STATUS)) & 0x80:
        pass
    assert await bus.read(CNT["START_REJ"]) == 5
    assert await bus.read(TX_DIVA) == 16
    got = await read_frames(bus, 1)
    assert got == [([0x11], 1, 0)]
    # sticky clear
    await bus.write(CLEAR, 1)
    assert await bus.read(STATUS) == 0xF4
    # underflow
    assert await bus.read(RX_DATA) == 0
    assert await bus.read(RX_LEN) == 0
    assert await bus.read(CNT["RXD_UNDER"]) == 1
    assert await bus.read(CNT["RXL_UNDER"]) == 1
    assert await bus.read(STATUS) == 0xF4 | (1 << 11) | (1 << 12)
    # TX overflow
    tx = [rng.randrange(256) for _ in range(1024)]
    for b in tx:
        await bus.write(TX_DATA, b)
    assert await bus.read(TX_LEVEL) == 1024
    await bus.write(TX_DATA, 0x99)
    assert await bus.read(CNT["TX_OVF"]) == 1
    st = await bus.read(STATUS)
    assert st & (1 << 3) and st & (1 << 8)
    # send the full buffer: the data was not touched
    await bus.write(TX_START, 1024)
    while not (await bus.read(STATUS)) & 0x80:
        pass
    assert await bus.read(RX_LEVEL) == (1 << 32) | 1024
    # receive drop: another frame while 1024 committed bytes wait
    await bus.write(TX_DATA, 0x5A)
    await bus.write(TX_DATA, 0x5B)
    await bus.write(TX_START, 2)
    while not (await bus.read(STATUS)) & 0x80:
        pass
    assert await bus.read(CNT["RX_DROP"]) == 1
    assert await bus.read(RX_LEVEL) == (1 << 32) | 1024
    assert (await bus.read(STATUS)) & (1 << 10)
    got = await read_frames(bus, 1)
    assert got == [(tx, 1024, 0)]
    assert await bus.read(RX_LEN) == 0
    # flush TX FIFO
    for b in range(5):
        await bus.write(TX_DATA, b)
    await bus.write(CLEAR, 2)
    assert await bus.read(TX_LEVEL) == 0
    # record FIFO full: 1025 one-byte frames at D = 16, nothing read
    await bus.write(CLEAR, 1)
    c0 = await bus.read(CNT["RX_DROP"])
    for i in range(1025):
        await bus.write(TX_DATA, i & 0xFF)
        await bus.write(TX_START, 1)
        while not (await bus.read(STATUS)) & 0x80:
            pass
    assert await bus.read(RX_LEVEL) == (1024 << 32) | 1024
    assert await bus.read(CNT["RX_DROP"]) == c0 + 1
    got = await read_frames(bus, 1024)
    assert got == [([i & 0xFF], 1, 0) for i in range(1024)]
    # flush RX (idle)
    await bus.write(TX_DATA, 7)
    await bus.write(TX_START, 1)
    while not (await bus.read(STATUS)) & 0x80:
        pass
    await bus.write(CLEAR, 4)
    assert await bus.read(RX_LEVEL) == 0
    for _ in range(4):
        await FallingEdge(dut.clk)      # let the rvalid monitor see the last edge
    assert bus.reads == bus.rvalids, f"{bus.reads} reads, {bus.rvalids} rvalids"
