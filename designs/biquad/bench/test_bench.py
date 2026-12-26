# Builder 自己的 bench（不证明任何要求）：逐拍驱动 softreg 总线，检查 R=2、可见性、算术、清除、溢出。
import importlib.util
import json
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

TOP = "biquad"
READS = ["spec/streams.json", "spec/biquad_ref.py"]

_spec = importlib.util.spec_from_file_location("biquad_ref", "../spec/biquad_ref.py")
ref = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ref)

ID, CTRL, STATUS, SAMPLE, OUT, INC, POPC, DROPC, B0, B1, B2, A1, A2 = range(13)
MASK64 = (1 << 64) - 1


class Bus:
    """每次 step() 是一拍：在下降沿采样输出（本拍的值），再驱动本拍的访问。"""

    def __init__(self, dut):
        self.dut = dut
        self.cycle = 0
        self.pending = []        # (应答拍, tag)
        self.results = {}
        self.tag = 0
        self.rvalid_count = 0

    async def step(self, kind=None, addr=0, data=0, rst_n=1):
        """第 n 拍：上升沿 R_n 之后驱动本拍的输入，下降沿采样本拍的输出。"""
        d = self.dut
        await RisingEdge(d.clk)
        self.cycle += 1
        d.rst_n.value = rst_n
        d.reg_read.value = 1 if kind == "r" else 0
        d.reg_write.value = 1 if kind == "w" else 0
        d.reg_addr.value = addr
        d.reg_wdata.value = data & MASK64
        await FallingEdge(d.clk)
        rv = int(d.reg_rvalid.value)
        if not rst_n:
            assert rv == 0, "rvalid during reset at cycle %d" % self.cycle
            self.pending = []
            return None
        due = [p for p in self.pending if p[0] == self.cycle]
        if due:
            assert rv == 1, "missing rvalid at cycle %d" % self.cycle
            self.results[due[0][1]] = int(d.reg_rdata.value)
            self.pending.remove(due[0])
        else:
            assert rv == 0, "stray rvalid at cycle %d" % self.cycle
        t = None
        if kind == "r":
            self.tag += 1
            t = self.tag
            self.pending.append((self.cycle + 2, t))
        return t

    async def w(self, addr, data):
        await self.step("w", addr, data)

    async def r(self, addr):
        return await self.step("r", addr)

    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def rd(self, addr):
        t = await self.r(addr)
        await self.idle(2)
        return self.results[t]


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    bus = Bus(dut)
    for _ in range(4):
        await bus.step(rst_n=0)
    await bus.idle(1)
    return bus


async def set_coefs(bus, c):
    for i, v in enumerate(c):
        await bus.w(B0 + i, v & 0xFFFF)


async def run_stream(bus, coefs, xs, spacing=0):
    await bus.w(CTRL, 1)
    await set_coefs(bus, coefs)
    for x in xs:
        await bus.w(SAMPLE, x & 0xFFFF)
        await bus.idle(spacing)
    while ((await bus.rd(STATUS)) & 0x7FF) != len(xs):
        pass
    tags = []
    for _ in xs:
        tags.append(await bus.r(OUT))
        await bus.idle(spacing)
    await bus.idle(3)
    want = ref.run([ref.to_signed16(c) for c in coefs], xs)
    got = [bus.results[t] for t in tags]
    for i, (g, y) in enumerate(zip(got, want)):
        assert g == (0x10000 | (y & 0xFFFF)), "sample %d: got %x want %x" % (i, g, 0x10000 | (y & 0xFFFF))
    return got


@cocotb.test()
async def test_regs_and_hand(dut):
    bus = await setup(dut)
    assert await bus.rd(ID) == 0x4249515541440001
    assert await bus.rd(STATUS) == 0
    assert await bus.rd(OUT) == 0
    assert await bus.rd(12345) == 0
    for i, v in enumerate([0x1234, 0x8000, 0x7FFF, 0xE000, 0xFFFF]):
        await bus.w(B0 + i, v | 0xABCD0000)
    for i, v in enumerate([0x1234, 0x8000, 0x7FFF, 0xE000, 0xFFFF]):
        assert await bus.rd(B0 + i) == v
    hand = [((0x2000, 0, 0, 0, 0), [5], [3]), ((0x2000, 0, 0, 0, 0), [-5], [-2]),
            ((0x4000, 0, 0, 0xE000, 0), [16384, 0, 0], [16384, 8192, 4096]),
            ((0x7FFF, 0, 0, 0, 0), [32767], [32767]),
            ((0x8000,) * 5, [-32768] * 5, [32767] * 5)]
    for coefs, xs, ys in hand:
        got = await run_stream(bus, coefs, xs)
        assert [g & 0xFFFF for g in got] == [y & 0xFFFF for y in ys]
    # 计数器
    assert await bus.rd(INC) == 11
    assert await bus.rd(POPC) == 11
    assert await bus.rd(DROPC) == 0


@cocotb.test()
async def test_latency(dut):
    bus = await setup(dut)
    await set_coefs(bus, (0x4000, 0, 0, 0, 0))
    # 空闲时：w 拍写入，找第一个读到它的拍
    L = None
    for d in range(1, 20):
        await bus.w(CTRL, 1)
        await bus.w(SAMPLE, 77)
        await bus.idle(d - 1)
        t = await bus.r(OUT)
        await bus.idle(2)
        if bus.results[t] == 0x10000 | 77:
            L = d
            break
    dut._log.info("L = %s", L)
    assert L is not None and L <= 16
    # 连续 1024 个
    await bus.w(CTRL, 1)
    for i in range(1024):
        await bus.w(SAMPLE, i)
    start = bus.cycle - 1023
    while True:
        s = await bus.rd(STATUS)
        if (s & 0x7FF) == 1024:
            break
    dut._log.info("1024 back-to-back samples all out by cycle offset <= %d", bus.cycle - start)
    tags = [await bus.r(OUT) for _ in range(1024)]
    t2 = await bus.r(OUT)
    await bus.idle(3)
    assert [bus.results[t] for t in tags] == [0x10000 | i for i in range(1024)]
    assert bus.results[t2] == 0


@cocotb.test()
async def test_overflow_clear(dut):
    bus = await setup(dut)
    await set_coefs(bus, (0x4000, 0, 0, 0, 0))
    for i in range(1030):
        await bus.w(SAMPLE, i)
    await bus.idle(4200)
    s = await bus.rd(STATUS)
    assert s == (1 << 32) | (1024 << 16) | 1024, hex(s)
    assert await bus.rd(DROPC) == 6
    assert await bus.rd(INC) == 1024
    # 弹一个，再写一个可以接受
    assert await bus.rd(OUT) == 0x10000
    await bus.w(SAMPLE, 5000)
    assert await bus.rd(DROPC) == 6
    await bus.w(CTRL, 1)
    assert await bus.rd(STATUS) == 0
    # 零间隔：写采样后紧跟清除；清除后紧跟写采样
    await set_coefs(bus, (0x4000, 0x4000, 0, 0, 0))
    await bus.w(SAMPLE, 100)
    await bus.w(SAMPLE, 200)
    await bus.w(CTRL, 1)
    await bus.w(SAMPLE, 300)
    t0 = await bus.r(STATUS)
    await bus.idle(20)
    assert await bus.rd(OUT) == 0x10000 | 300      # x1 已清零
    assert await bus.rd(OUT) == 0
    assert bus.results[t0] == (1 << 16) | (1 << 33)
    # 清除紧跟读：c+1 拍读 OUT 为 0
    await bus.w(SAMPLE, 1)
    await bus.idle(20)
    await bus.w(CTRL, 1)
    t = await bus.r(OUT)
    t1 = await bus.r(STATUS)
    await bus.idle(3)
    assert bus.results[t] == 0 and bus.results[t1] == 0
    # 计算中清除：每个延迟下都不得写回状态
    for d in range(0, 8):
        await bus.w(CTRL, 1)
        await bus.w(SAMPLE, 1000)
        await bus.idle(d)
        await bus.w(CTRL, 1)
        await bus.idle(20)
        assert await bus.rd(STATUS) == 0
        await bus.w(SAMPLE, 7)
        await bus.idle(20)
        assert await bus.rd(OUT) == 0x10000 | 7, d


@cocotb.test()
async def test_coef_snapshot(dut):
    bus = await setup(dut)
    rng = random.Random(5)
    model_c = [0] * 5
    expect = []
    state = (0, 0, 0, 0)
    ops = []
    for _ in range(3000):
        if rng.random() < 0.3:
            i = rng.randrange(5)
            v = rng.randrange(65536)
            ops.append(("c", i, v))
        else:
            ops.append(("x", rng.randrange(-32768, 32768)))
    n = 0
    tags = []
    for op in ops:
        if op[0] == "c":
            await bus.w(B0 + op[1], op[2])
            model_c[op[1]] = ref.to_signed16(op[2])
        else:
            await bus.w(SAMPLE, op[1] & 0xFFFF)
            y, _, state = ref.step(tuple(model_c), state, op[1])
            expect.append(y)
            n += 1
            if n % 500 == 0:
                await bus.idle(2100)
                for _ in range(500):
                    tags.append(await bus.r(OUT))
    await bus.idle(2200)
    while len(tags) < len(expect):
        tags.append(await bus.r(OUT))
    await bus.idle(3)
    got = [bus.results[t] for t in tags]
    assert got == [0x10000 | (y & 0xFFFF) for y in expect]


@cocotb.test()
async def test_streams(dut):
    bus = await setup(dut)
    with open("../spec/streams.json") as f:
        streams = json.load(f)["streams"]
    for s in streams[::7]:
        await run_stream(bus, s["coef_words"], s["x"])
        dut._log.info("stream %s ok", s["id"])


@cocotb.test()
async def test_random_unstable(dut):
    bus = await setup(dut)
    rng = random.Random(11)
    for k in range(6):
        coefs = [rng.randrange(65536) for _ in range(5)]
        xs = [rng.choice([-32768, 32767, rng.randrange(-32768, 32768)]) for _ in range(200)]
        await run_stream(bus, coefs, xs, spacing=k % 3)


@cocotb.test()
async def test_reset_rvalid(dut):
    bus = await setup(dut)
    await set_coefs(bus, (0x4000, 0, 0, 0, 0))
    await bus.w(SAMPLE, 9)
    await bus.idle(10)
    # 读后 1 拍进入复位：应答不得出现
    await bus.r(ID)
    await bus.step(rst_n=0)
    await bus.step(rst_n=0)
    await bus.idle(3)
    # 读后 2 拍进入复位（应答拍 rst_n 低）
    await bus.r(ID)
    await bus.idle(1)
    await bus.step(rst_n=0)
    await bus.idle(3)
    assert await bus.rd(STATUS) == 0
    assert await bus.rd(B0) == 0
    assert await bus.rd(INC) == 0
