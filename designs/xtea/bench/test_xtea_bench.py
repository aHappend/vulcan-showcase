# Builder's bench for rtl/xtea.sv (proves nothing; the Verifier's tests/ do).
import json
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, ClockCycles

TOP = "xtea"
READS = ["spec/kat.json"]

M32 = 0xFFFFFFFF
DELTA = 0x9E3779B9


def xtea_enc(key, v):
    k = [(key >> (96 - 32 * i)) & M32 for i in range(4)]
    v0, v1 = v >> 32, v & M32
    s = 0
    for _ in range(32):
        v0 = (v0 + ((((v1 << 4) ^ (v1 >> 5)) + v1) ^ (s + k[s & 3]))) & M32
        s = (s + DELTA) & M32
        v1 = (v1 + ((((v0 << 4) ^ (v0 >> 5)) + v0) ^ (s + k[(s >> 11) & 3]))) & M32
    return (v0 << 32) | v1


def xtea_dec(key, v):
    k = [(key >> (96 - 32 * i)) & M32 for i in range(4)]
    v0, v1 = v >> 32, v & M32
    s = (DELTA * 32) & M32
    for _ in range(32):
        v1 = (v1 - ((((v0 << 4) ^ (v0 >> 5)) + v0) ^ (s + k[(s >> 11) & 3]))) & M32
        s = (s - DELTA) & M32
        v0 = (v0 - ((((v1 << 4) ^ (v1 >> 5)) + v1) ^ (s + k[s & 3]))) & M32
    return (v0 << 32) | v1


def load_kat():
    for p in ("../spec/kat.json", "spec/kat.json"):
        if os.path.exists(p):
            with open(p) as f:
                return json.load(f)["vectors"]
    raise FileNotFoundError("spec/kat.json")


KAT = load_kat()
for _v in KAT:
    _k, _p, _c = int(_v["key"], 16), int(_v["plain"], 16), int(_v["cipher"], 16)
    assert xtea_enc(_k, _p) == _c, _v
    assert xtea_dec(_k, _c) == _p, _v


class Bus:
    def __init__(self, dut):
        self.dut = dut
        dut.reg_read.value = 0
        dut.reg_write.value = 0
        dut.reg_addr.value = 0
        dut.reg_wdata.value = 0

    async def reset(self):
        d = self.dut
        d.rst_n.value = 0
        await ClockCycles(d.clk, 3)
        await FallingEdge(d.clk)
        d.rst_n.value = 1
        await FallingEdge(d.clk)

    async def write(self, addr, data):
        """Write sampled at the next rising edge; returns just after that edge."""
        d = self.dut
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        await RisingEdge(d.clk)
        d.reg_write.value = 0
        await FallingEdge(d.clk)

    async def read(self, addr):
        """Read sampled at the next rising edge t; checks rvalid in the cycle after."""
        d = self.dut
        d.reg_read.value = 1
        d.reg_addr.value = addr
        await RisingEdge(d.clk)
        d.reg_read.value = 0
        await FallingEdge(d.clk)
        assert int(d.reg_rvalid.value) == 1, f"no rvalid for read of {addr:#x}"
        val = int(d.reg_rdata.value)
        await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        assert int(d.reg_rvalid.value) == 0, "rvalid longer than one cycle"
        return val

    async def read_fast(self, addr):
        """Back-to-back read: one per cycle; returns at the next falling edge."""
        d = self.dut
        d.reg_read.value = 1
        d.reg_addr.value = addr
        await RisingEdge(d.clk)
        d.reg_read.value = 0
        await FallingEdge(d.clk)
        assert int(d.reg_rvalid.value) == 1
        return int(d.reg_rdata.value)

    async def op(self, key, data, mode):
        await self.write(0, key >> 64)
        await self.write(1, key & ((1 << 64) - 1))
        await self.write(2, data)
        await self.write(3, 0x1 | (mode << 1))
        await ClockCycles(self.dut.clk, 66)
        await FallingEdge(self.dut.clk)
        st = await self.read(4)
        assert st == 0x2, f"STATUS {st:#x}"
        return await self.read(5)


async def setup(dut):
    Clock(dut.clk, 10, unit="ns").start()
    bus = Bus(dut)
    await bus.reset()
    return bus


@cocotb.test()
async def bench_reset_and_kat(dut):
    bus = await setup(dut)
    for a in (0, 1, 2, 3, 4, 5, 6, 0x10000, 0x20004, 0x3FFFF):
        assert await bus.read(a) == 0, f"reset value of {a:#x}"
    for v in KAT:
        k, p, c = int(v["key"], 16), int(v["plain"], 16), int(v["cipher"], 16)
        assert await bus.op(k, p, 0) == c, f"KAT {v['id']} enc"
        assert await bus.op(k, c, 1) == p, f"KAT {v['id']} dec"
        assert await bus.read(0) == k >> 64
        assert await bus.read(1) == k & ((1 << 64) - 1)
        assert await bus.read(2) == c


@cocotb.test()
async def bench_timing(dut):
    bus = await setup(dut)
    rng = random.Random(7)
    prev = 0
    for mode in (0, 1, 0, 1):
        k = rng.getrandbits(128)
        p = rng.getrandbits(64)
        await bus.write(0, k >> 64)
        await bus.write(1, k & ((1 << 64) - 1))
        await bus.write(2, p)
        # start: sampled at edge t0 (inside write's RisingEdge)
        d = dut
        d.reg_write.value = 1
        d.reg_addr.value = 3
        d.reg_wdata.value = 0xFFFF_FFFF_FFFF_FFF0 | 0x1 | (mode << 1)  # high bits ignored
        await RisingEdge(d.clk)  # edge t0
        d.reg_write.value = 0
        # clobber KEY/DATA during the op; must not affect it
        await FallingEdge(d.clk)
        n = 0
        res_seen = None
        while True:
            # alternate: odd reads STATUS, check RESULT held old
            n += 1
            st = await bus.read_fast(4)
            if st == 0x2:
                break
            assert st == 0x1, f"STATUS {st:#x} at n={n}"
            if n == 3:
                # write DATA_IN at edge t0+4 (still busy): must not affect
                d.reg_write.value = 1
                d.reg_addr.value = 2
                d.reg_wdata.value = 0x1234
                d.reg_read.value = 0
                await RisingEdge(d.clk)
                d.reg_write.value = 0
                await FallingEdge(d.clk)
                n += 1
                assert int(d.reg_rvalid.value) == 0
            if n == 10:
                # START while busy: ignored
                d.reg_write.value = 1
                d.reg_addr.value = 3
                d.reg_wdata.value = 0x3 ^ (mode << 1)
                await RisingEdge(d.clk)
                d.reg_write.value = 0
                await FallingEdge(d.clk)
                n += 1
            if n == 20:
                r = await bus.read_fast(5)
                n += 1
                assert r == prev, "RESULT changed during op"
            assert n < 200
        assert n == 65, f"N = {n}"
        want = xtea_enc(k, p) if mode == 0 else xtea_dec(k, p)
        r = await bus.read(5)
        assert r == want, f"result {r:#x} want {want:#x}"
        assert await bus.read(2) == 0x1234
        prev = r


@cocotb.test()
async def bench_start_on_done_edge(dut):
    bus = await setup(dut)
    k, p = 0x000102030405060708090A0B0C0D0E0F, 0x4142434445464748
    await bus.write(0, k >> 64)
    await bus.write(1, k & ((1 << 64) - 1))
    await bus.write(2, p)
    d = dut
    d.reg_write.value = 1
    d.reg_addr.value = 3
    d.reg_wdata.value = 1
    await RisingEdge(d.clk)  # t0
    d.reg_write.value = 0
    # edges t0+1 .. t0+63: idle; START at t0+64 (the done edge): ignored
    for _ in range(63):
        await RisingEdge(d.clk)
    await FallingEdge(d.clk)
    d.reg_write.value = 1
    d.reg_wdata.value = 3
    await RisingEdge(d.clk)  # t0+64
    d.reg_write.value = 0
    await FallingEdge(d.clk)
    assert await bus.read(4) == 0x2
    assert await bus.read(5) == 0x497DF3D072612CB5
    # START=0 write does nothing
    await bus.write(3, 0x2)
    assert await bus.read(4) == 0x2
    # immediate restart right after done
    await bus.write(3, 0x3)
    assert await bus.read_fast(4) == 0x1
    # reset mid-operation
    await bus.reset()
    for a in (0, 1, 2, 4, 5):
        assert await bus.read(a) == 0
    # writes to read-only / unused indexes ignored
    for a in (4, 5, 6, 0x10000, 0x20004):
        await bus.write(a, 0xDEADBEEFDEADBEEF)
    for a in (0, 1, 2, 3, 4, 5, 6, 0x10000, 0x20004):
        assert await bus.read(a) == 0


@cocotb.test()
async def bench_random(dut):
    bus = await setup(dut)
    rng = random.Random(12345)
    edge = [0, (1 << 128) - 1] + [1 << i for i in range(0, 128, 9)]
    for i in range(1500):
        k = edge[i] if i < len(edge) else rng.getrandbits(128)
        p = rng.getrandbits(64) if i % 3 else rng.choice([0, (1 << 64) - 1, 1 << rng.randrange(64)])
        c = await bus.op(k, p, 0)
        assert c == xtea_enc(k, p), f"enc {i}"
        assert await bus.op(k, c, 1) == p, f"dec {i}"
