"""Builder's bench for murmur3 (proves nothing; the Verifier's tests/ do).

Reference: MurmurHash3_x86_32 written line by line from the author's MurmurHash3.cpp
(https://raw.githubusercontent.com/aappleby/smhasher/master/src/MurmurHash3.cpp,
web/30f121ed155ebf336af398aabb7d8d157afdfafc8d981e7b48d2a1ceb4b63e4e.txt).
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

TOP = "murmur3"

M32 = 0xFFFFFFFF


def rotl32(x, r):
    return ((x << r) | (x >> (32 - r))) & M32


def fmix32(h):
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & M32
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & M32
    h ^= h >> 16
    return h


def murmur3_x86_32(data: bytes, seed: int) -> int:
    n = len(data)
    nblocks = n // 4
    h1 = seed & M32
    c1, c2 = 0xCC9E2D51, 0x1B873593
    for i in range(nblocks):
        k1 = int.from_bytes(data[4 * i:4 * i + 4], "little")
        k1 = (k1 * c1) & M32
        k1 = rotl32(k1, 15)
        k1 = (k1 * c2) & M32
        h1 ^= k1
        h1 = rotl32(h1, 13)
        h1 = (h1 * 5 + 0xE6546B64) & M32
    tail = data[nblocks * 4:]
    k1 = 0
    t = n & 3
    if t >= 3:
        k1 ^= tail[2] << 16
    if t >= 2:
        k1 ^= tail[1] << 8
    if t >= 1:
        k1 ^= tail[0]
        k1 = (k1 * c1) & M32
        k1 = rotl32(k1, 15)
        k1 = (k1 * c2) & M32
        h1 ^= k1
    h1 ^= n & M32
    return fmix32(h1)


def kat_model():
    hashes = b""
    for i in range(256):
        key = bytes(range(i))
        hashes += murmur3_x86_32(key, 256 - i).to_bytes(4, "little")
    return murmur3_x86_32(hashes, 0)


assert murmur3_x86_32(b"test", 0) == 0xBA6BD213
assert murmur3_x86_32(b"", 0) == 0
assert kat_model() == 0xB0F57EE3


class Bus:
    def __init__(self, dut):
        self.dut = dut

    async def write(self, a, d):
        dut = self.dut
        dut.reg_write.value = 1
        dut.reg_addr.value = a
        dut.reg_wdata.value = d & ((1 << 64) - 1)
        await RisingEdge(dut.clk)
        dut.reg_write.value = 0

    async def read(self, a):
        dut = self.dut
        dut.reg_read.value = 1
        dut.reg_addr.value = a
        await RisingEdge(dut.clk)
        dut.reg_read.value = 0
        await ReadOnly()
        assert int(dut.reg_rvalid.value) == 1, "no rvalid one cycle after read"
        v = int(dut.reg_rdata.value)
        await RisingEdge(dut.clk)
        return v


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    for _ in range(4):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    return Bus(dut)


def words_of(data: bytes, rng):
    """64-bit data words; bytes past len in the last word are random garbage (nonzero)."""
    nw = (len(data) + 7) // 8
    padded = bytearray(data)
    while len(padded) < nw * 8:
        padded.append(rng.randrange(1, 256))
    return [int.from_bytes(padded[8 * i:8 * i + 8], "little") for i in range(nw)]


async def run_segment(bus, data, seed, rng, check_cycles=True):
    await bus.write(3, seed)
    await bus.write(4, len(data))
    for i, w in enumerate(words_of(data, rng)):
        await bus.write(0x200 + i, w)
    await bus.write(1, 1)  # START right after the last data write
    st = await bus.read(2)
    assert st & 3 == 1, f"STATUS right after START = {st:#x}, want BUSY=1 DONE=0"
    for _ in range(3000):
        st = await bus.read(2)
        if st & 2:
            break
    assert st & 3 == 2, f"STATUS = {st:#x}"
    h = await bus.read(5)
    want = murmur3_x86_32(data, seed)
    assert h == want, f"len {len(data)} seed {seed:#x}: hash {h:#010x} want {want:#010x}"
    if check_cycles:
        cyc = await bus.read(9)
        nbt = (len(data) + 3) // 4
        want_c = 6 if nbt == 0 else 12 + nbt
        assert cyc == want_c, f"len {len(data)}: CYCLES {cyc} want {want_c}"
        assert cyc <= len(data) + 64
    return h


async def fill_garbage(bus, rng):
    for i in range(512):
        await bus.write(0x200 + i, rng.getrandbits(64))


@cocotb.test()
async def test_basic(dut):
    bus = await setup(dut)
    rng = random.Random(1)
    assert await bus.read(0) == 0x4D4D4833
    for a in (1, 2, 3, 4, 5, 6, 7, 8, 9, 0x200, 0x3FF, 0x400, 0x3FFFF, 0x10):
        v = await bus.read(a)
        assert v == 0, f"reset read {a:#x} = {v:#x}"
    await run_segment(bus, b"test", 0, rng)
    assert await bus.read(6) == 1
    await run_segment(bus, b"", 0, rng)
    assert await bus.read(6) == 2
    # LEN reads back the full 64-bit value, SEED the low 32
    await bus.write(4, 0x123456789ABCDEF0)
    assert await bus.read(4) == 0x123456789ABCDEF0
    await bus.write(3, 0xFFFFFFFF_87654321)
    assert await bus.read(3) == 0x87654321


@cocotb.test()
async def test_lengths(dut):
    bus = await setup(dut)
    rng = random.Random(2)
    await fill_garbage(bus, rng)
    lens = list(range(0, 9)) + list(range(4093, 4097)) + [63, 64, 65, 4033]
    seeds = [0, 1, 0xFFFFFFFF]
    for i, n in enumerate(lens):
        data = bytes(rng.randrange(256) for _ in range(n))
        await run_segment(bus, data, seeds[i % 3] if i < 3 else rng.getrandbits(32), rng)


@cocotb.test()
async def test_random(dut):
    bus = await setup(dut)
    rng = random.Random(3)
    await fill_garbage(bus, rng)
    for _ in range(40):
        n = rng.randrange(0, 4097)
        data = bytes(rng.randrange(256) for _ in range(n))
        await run_segment(bus, data, rng.getrandbits(32), rng)
    # long segment, then a short one: old bytes must not matter
    await run_segment(bus, bytes(rng.randrange(256) for _ in range(4096)), 7, rng)
    for n in (1, 5, 9, 13):
        await run_segment(bus, bytes(rng.randrange(256) for _ in range(n)), rng.getrandbits(32), rng)


@cocotb.test()
async def test_kat(dut):
    bus = await setup(dut)
    rng = random.Random(4)
    await fill_garbage(bus, rng)
    hashes = b""
    for i in range(256):
        h = await run_segment(bus, bytes(range(i)), 256 - i, rng)
        hashes += h.to_bytes(4, "little")
    final = await run_segment(bus, hashes, 0, rng)
    assert final == 0xB0F57EE3, f"KAT {final:#010x}"


@cocotb.test()
async def test_err(dut):
    bus = await setup(dut)
    rng = random.Random(5)
    await run_segment(bus, b"abcdefg", 9, rng)
    h_prev = await bus.read(5)
    # over-length starts
    for ln in (4097, 0x0000000100000005, (1 << 64) - 1):
        await bus.write(4, ln)
        await bus.write(1, 1)
        st = await bus.read(2)
        assert st == 0b110, f"after reject STATUS {st:#x}"  # ERR, DONE kept, not busy
    assert await bus.read(7) == 3
    assert await bus.read(6) == 1
    assert await bus.read(5) == h_prev
    # CLR_ERR + START with over-length: ERR stays 1
    await bus.write(1, 3)
    assert await bus.read(2) == 0b110
    assert await bus.read(7) == 4
    await bus.write(1, 2)
    assert await bus.read(2) == 0b010
    # busy start / busy writes
    data = bytes(rng.randrange(256) for _ in range(4000))
    await bus.write(3, 0x55)
    await bus.write(4, len(data))
    for i, w in enumerate(words_of(data, rng)):
        await bus.write(0x200 + i, w)
    await bus.write(1, 1)
    await bus.write(1, 1)              # busy: ignored
    await bus.write(3, 0xDEAD)         # dropped
    await bus.write(4, 5000)           # dropped
    await bus.write(0x200, 0)          # dropped
    await bus.write(1, 1)              # busy: ignored
    st = await bus.read(2)
    assert st & 1, "should still be busy"
    for _ in range(3000):
        st = await bus.read(2)
        if st & 2:
            break
    assert await bus.read(5) == murmur3_x86_32(data, 0x55)
    assert await bus.read(8) == 2
    assert await bus.read(3) == 0x55
    assert await bus.read(4) == 4000
    # buffer kept: same segment again with only START
    await bus.write(1, 1)
    for _ in range(3000):
        st = await bus.read(2)
        if st & 2:
            break
    assert await bus.read(5) == murmur3_x86_32(data, 0x55)
    assert await bus.read(6) == 3
    # legal short segment after all this
    await run_segment(bus, b"xyz", 0xFFFFFFFF, rng)
