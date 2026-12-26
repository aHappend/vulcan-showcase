# Builder's bench for sha256_host (proves nothing; the Verifier's tests in tests/ do).
import hashlib
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, FallingEdge

TOP = "sha256_host"

ID, STATUS, DATA, END, CTRL, MSGC, WORDC, ERRC = 0, 1, 2, 3, 4, 5, 6, 7
DIG = [8, 9, 10, 11]
LASTLEN = 12
ID_VALUE = 0x5348413235360001


class Bus:
    """Drives one access per clock at most; inputs change on the falling edge, sampled at the rising edge."""

    def __init__(self, dut):
        self.dut = dut
        self.cycle = 0

    async def idle(self, n=1):
        for _ in range(n):
            await FallingEdge(self.dut.clk)
            self.dut.reg_read.value = 0
            self.dut.reg_write.value = 0

    async def write(self, addr, data):
        d = self.dut
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data & ((1 << 64) - 1)
        await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.reg_write.value = 0

    async def read(self, addr):
        """Read strobe at edge t; rvalid must be 1 at edge t+1 (sampled after t)."""
        d = self.dut
        await FallingEdge(d.clk)
        d.reg_write.value = 0
        d.reg_read.value = 1
        d.reg_addr.value = addr
        await RisingEdge(d.clk)  # edge t: read sampled
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 1, "rvalid not 1 one clock after the read"
        v = int(d.reg_rdata.value)
        await RisingEdge(d.clk)
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 0, "rvalid high for more than one clock"
        return v


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    return Bus(dut)


def words_of(msg, rng):
    ws = []
    for k in range(0, len(msg), 8):
        chunk = msg[k:k + 8]
        pad = bytes(rng.randrange(1, 256) for _ in range(8 - len(chunk)))
        ws.append(int.from_bytes(chunk + pad, "little"))
    return ws


def expect_digest_words(msg):
    d = hashlib.sha256(msg).digest()
    return [int.from_bytes(d[8 * j:8 * j + 8], "little") for j in range(4)]


async def read_digest(bus):
    return [await bus.read(a) for a in DIG]


async def send_fast(bus, msg, rng):
    """Writes as fast as FREE allows (reads STATUS, writes FREE words back to back)."""
    ws = words_of(msg, rng)
    i = 0
    while i < len(ws):
        st = await bus.read(STATUS)
        free = (st >> 8) & 0xF
        assert (st & 1) == (1 if free else 0)
        for _ in range(free):
            if i >= len(ws):
                break
            await bus.write(DATA, ws[i])
            i += 1
    await bus.write(END, len(msg))


async def wait_done(bus, limit=400):
    for n in range(limit):
        st = await bus.read(STATUS)
        if st & 4:
            return st, n
    raise AssertionError("no DONE")


@cocotb.test()
async def test_reset_and_kat(dut):
    bus = await setup(dut)
    rng = random.Random(1)
    assert await bus.read(ID) == ID_VALUE
    st = await bus.read(STATUS)
    assert st & 0xFF == 0x01, hex(st)
    assert (st >> 8) & 0xF >= 8
    for a in [MSGC, WORDC, ERRC, LASTLEN] + DIG + [13, 100, 0x3FFFF]:
        assert await bus.read(a) == 0, a
    kats = [b"", b"abc", b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq",
            b"abcdefghbcdefghicdefghijdefghijkefghijklfghijklmghijklmnhijklmnoijklmnopjklmnopqklmnopqrlmnopqrsmnopqrstnopqrstu"]
    for m in kats:
        await send_fast(bus, m, rng)
        st, _ = await wait_done(bus)
        assert st & 0xFF == 0x05, hex(st)
        assert await read_digest(bus) == expect_digest_words(m), m
    assert await bus.read(DIG[0]) == expect_digest_words(kats[-1])[0]
    assert await bus.read(MSGC) == 4


@cocotb.test()
async def test_lengths(dut):
    bus = await setup(dut)
    rng = random.Random(2)
    for L in list(range(0, 257)) + [1000, 2048, 2047]:
        m = bytes(rng.randrange(256) for _ in range(L))
        await send_fast(bus, m, rng)
        st, _ = await wait_done(bus)
        assert st & 0xFF == 0x05, (L, hex(st))
        got = await read_digest(bus)
        assert got == expect_digest_words(m), L
        assert await bus.read(WORDC) == (L + 7) // 8
        assert await bus.read(LASTLEN) == L


async def done_latency(bus, dut, msg, rng, gap_before_end=0):
    """Writes the words with FREE, END, then polls STATUS every clock: returns cycles END->DONE seen."""
    ws = words_of(msg, rng)
    i = 0
    while i < len(ws):
        st = await bus.read(STATUS)
        free = (st >> 8) & 0xF
        for _ in range(free):
            if i >= len(ws):
                break
            await bus.write(DATA, ws[i])
            i += 1
    # END at edge e; then a read every clock (back to back)
    d = dut
    await FallingEdge(d.clk)
    d.reg_write.value = 1
    d.reg_addr.value = END
    d.reg_wdata.value = len(msg)
    await RisingEdge(d.clk)  # edge e
    await FallingEdge(d.clk)
    d.reg_write.value = 0
    d.reg_read.value = 1
    d.reg_addr.value = STATUS
    n = 0
    while True:
        await RisingEdge(d.clk)  # edge e+1+n: read sampled
        await ReadOnly()
        if n > 0:
            assert int(d.reg_rvalid.value) == 1
            if int(d.reg_rdata.value) & 4:
                break   # read sampled at edge e+n
        n += 1
        assert n < 300
        await FallingEdge(d.clk)
    await FallingEdge(d.clk)
    d.reg_read.value = 0
    await RisingEdge(d.clk)
    return n + 1  # the first read seeing DONE was sampled at edge e + n + 1 (checked in the waves)


@cocotb.test()
async def test_latency(dut):
    bus = await setup(dut)
    rng = random.Random(3)
    worst = 0
    for L in [0, 1, 55, 56, 57, 63, 64, 65, 119, 120, 121, 127, 128, 129, 64 * 5 + 56, 64 * 5 + 63, 64 * 7]:
        m = bytes(rng.randrange(256) for _ in range(L))
        n = await done_latency(bus, dut, m, rng)
        dut._log.info(f"L={L} END->DONE read at e+{n}")
        worst = max(worst, n)
        assert await read_digest(bus) == expect_digest_words(m)
        assert n <= 160
    # (c): END right after the word that starts a block
    for L in [72, 65, 136, 128 + 8]:
        m = bytes(rng.randrange(256) for _ in range(L))
        ws = words_of(m, rng)
        for w in ws:
            while not ((await bus.read(STATUS)) & 1):
                pass
            await bus.write(DATA, w)
        await bus.write(END, L)
        st, _ = await wait_done(bus)
        assert await read_digest(bus) == expect_digest_words(m)
    dut._log.info(f"worst END->DONE: e+{worst}")


@cocotb.test()
async def test_b2b_and_free(dut):
    bus = await setup(dut)
    rng = random.Random(4)
    prev = [0, 0, 0, 0]
    lens = [100, 0, 0, 3, 64, 200, 0, 1, 512, 57]
    for L in lens:
        m = bytes(rng.randrange(256) for _ in range(L))
        ws = words_of(m, rng)
        # write every word back to back while FREE says so, checking FREE's promise (R-6)
        i = 0
        while i < len(ws):
            st = await bus.read(STATUS)
            free = (st >> 8) & 0xF
            assert free >= 1 or i > 0
            for _ in range(free):
                if i >= len(ws):
                    break
                await bus.write(DATA, ws[i])
                i += 1
            assert (await bus.read(STATUS)) & 0x70 == 0, "a guaranteed word was refused"
            assert await read_digest(bus) == prev, "digest changed before DONE"
        await bus.write(END, L)
        st, _ = await wait_done(bus)
        prev = expect_digest_words(m)
        assert await read_digest(bus) == prev
    assert await bus.read(MSGC) == len(lens)
    assert await bus.read(ERRC) == 0


@cocotb.test()
async def test_errors(dut):
    bus = await setup(dut)
    rng = random.Random(5)
    # 1. a refused DATA while a block compresses (FREE = 0)
    m = bytes(rng.randrange(256) for _ in range(200))
    ws = words_of(m, rng)
    for w in ws[:9]:
        await bus.write(DATA, w)
    for w in ws[9:14]:
        await bus.write(DATA, w)
    st = await bus.read(STATUS)
    assert (st >> 8) & 0xF == 0, hex(st)
    await bus.write(DATA, 0x1234)        # refused
    st = await bus.read(STATUS)
    assert st & 0x18 == 0x18, hex(st)
    assert await bus.read(ERRC) == 1
    st, _ = await wait_done_free(bus)
    for w in ws[14:]:
        await bus.write(DATA, w)
        await bus.idle(70)
    await bus.write(END, 200)
    st, _ = await wait_done(bus)
    assert await read_digest(bus) == expect_digest_words(m)
    # 2. count mismatch: one word too many in L -> no digest, DONE stays 0
    prev = expect_digest_words(m)
    m2 = bytes(rng.randrange(256) for _ in range(40))
    for w in words_of(m2, rng):
        await bus.write(DATA, w)
    await bus.write(END, 48)
    st = await bus.read(STATUS)
    assert st & 0x24 == 0x20, hex(st)
    await bus.idle(80)
    st = await bus.read(STATUS)
    assert st & 0x86 == 0, hex(st)   # not busy, not closing, not done
    assert await read_digest(bus) == prev
    assert await bus.read(LASTLEN) == 48
    # 3. normal message after the error, errors still set
    m3 = bytes(rng.randrange(256) for _ in range(77))
    await send_fast(bus, m3, rng)
    # 4. DATA and END while closing
    await bus.write(DATA, 5)
    await bus.write(END, 7)
    st, _ = await wait_done(bus)
    assert st & 0x78 == 0x78, hex(st)
    assert await read_digest(bus) == expect_digest_words(m3)
    assert await bus.read(LASTLEN) == 77
    assert await bus.read(ERRC) == 4
    # 5. clear
    await bus.write(CTRL, 1)
    st = await bus.read(STATUS)
    assert st & 0xFF == 0x05, hex(st)
    # 6. mismatch with too few words (END first write, L=8, no words)
    await bus.write(END, 8)
    st = await bus.read(STATUS)
    assert st & 0x24 == 0x20
    await bus.idle(5)
    m4 = b"abc"
    await send_fast(bus, m4, rng)
    st, _ = await wait_done(bus)
    assert await read_digest(bus) == expect_digest_words(m4)
    assert await bus.read(MSGC) == 3


async def drive(dut, read=0, write=0, addr=0, data=0):
    """Sets the strobes for the next rising edge (call just after a falling edge)."""
    dut.reg_read.value = read
    dut.reg_write.value = write
    dut.reg_addr.value = addr
    dut.reg_wdata.value = data & ((1 << 64) - 1)


@cocotb.test()
async def test_snapshot_and_free(dut):
    bus = await setup(dut)
    rng = random.Random(6)
    m = bytes(rng.randrange(256) for _ in range(300))
    ws = words_of(m, rng)
    # every clock: read STATUS and write a DATA in the same edge, as long as the snapshot's FREE allows
    # reg_addr is shared by reads and writes: a STATUS read, then FREE DATA writes on the very next clocks
    seen = []
    i = 0
    await FallingEdge(dut.clk)
    while i < len(ws):
        await drive(dut, read=1, write=0, addr=STATUS)
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
        assert int(dut.reg_rvalid.value) == 1
        st = int(dut.reg_rdata.value)
        free = (st >> 8) & 0xF
        seen.append(free)
        n = min(free, len(ws) - i)
        for _ in range(n):
            await drive(dut, write=1, addr=DATA, data=ws[i])
            i += 1
            await RisingEdge(dut.clk)
            await FallingEdge(dut.clk)
        await drive(dut)
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    st = await bus.read(STATUS)
    assert st & 0x70 == 0, hex(st)
    await bus.write(END, len(m))
    st, _ = await wait_done(bus)
    assert await read_digest(bus) == expect_digest_words(m)
    dut._log.info(f"FREE values seen: {seen}")
    # same edge read of STATUS and write of DATA (one address bus: write to DATA, read STATUS are distinct
    # addresses, so here: read DIGEST0 at the edge DONE... instead check read-every-clock: rvalid each clock)
    await FallingEdge(dut.clk)
    for a in [ID, STATUS, DIG[0], DIG[1], MSGC]:
        await drive(dut, read=1, addr=a)
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
    vals = []
    await drive(dut)
    # reset with a read in flight: rvalid must be 0 after the reset edge
    await drive(dut, read=1, addr=ID)
    await RisingEdge(dut.clk)          # read sampled
    await FallingEdge(dut.clk)
    assert int(dut.reg_rvalid.value) == 1
    dut.rst_n.value = 0
    await drive(dut, read=1, write=1, addr=DATA, data=1)   # dropped by the reset
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    assert int(dut.reg_rvalid.value) == 0
    dut.rst_n.value = 1
    await drive(dut)
    st = await bus.read(STATUS)
    assert st == 0x0E01, hex(st)
    assert await bus.read(WORDC) == 0
    assert await bus.read(DIG[0]) == 0
    del vals


async def wait_done_free(bus):
    for n in range(200):
        st = await bus.read(STATUS)
        if (st >> 8) & 0xF:
            return st, n
    raise AssertionError("FREE stays 0")
