# Builder 的自测（不证明任何需求）：alu32 经 softreg 总线的功能、快照语义、背靠背读、复位与在途读。
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, ReadOnly

TOP = "alu32"
M32 = 0xFFFFFFFF
ID = 0x414C553332000001
L_EXPECT = 1


def sx(v):
    return v - (1 << 32) if v & 0x80000000 else v


def alu_ref(a, b, op):
    sh = b & 31
    if op == 0x0:
        r = (a + b) & M32
    elif op == 0x8:
        r = (a - b) & M32
    elif op == 0x1:
        r = (a << sh) & M32
    elif op == 0x5:
        r = a >> sh
    elif op == 0xD:
        r = (sx(a) >> sh) & M32
    elif op == 0x2:
        r = int(sx(a) < sx(b))
    elif op == 0x3:
        r = int(a < b)
    elif op == 0x4:
        r = a ^ b
    elif op == 0x6:
        r = a | b
    elif op == 0x7:
        r = a & b
    else:
        r = 0
    return r | (int(a == b) << 32) | (int(sx(a) < sx(b)) << 33) | (int(a < b) << 34)


class Bus:
    """在下降沿驱动；每个上升沿记录 rvalid，按序与发出的读配对。"""

    def __init__(self, dut):
        self.dut = dut
        self.state = {"a": 0, "b": 0, "op": 0}
        self.pending = []   # (issue_cycle, expected, tag)
        self.cycle = 0
        self.errors = 0
        self.checked = 0
        self.lat = set()

    def snap(self, addr):
        s = self.state
        if addr == 0:
            return s["a"]
        if addr == 1:
            return s["b"]
        if addr == 2:
            return s["op"]
        if addr == 3:
            return alu_ref(s["a"], s["b"], s["op"])
        if addr == 4:
            return ID
        return 0

    async def monitor(self):
        while True:
            await RisingEdge(self.dut.clk)
            self.cycle += 1
            await ReadOnly()
            if int(self.dut.reg_rvalid.value):
                got = int(self.dut.reg_rdata.value)
                if not self.pending:
                    self.errors += 1
                    self.dut._log.error("stray rvalid at cycle %d", self.cycle)
                    continue
                c, exp, tag = self.pending.pop(0)
                self.lat.add(self.cycle - c - 1)
                self.checked += 1
                if got != exp:
                    self.errors += 1
                    if self.errors < 10:
                        self.dut._log.error("%s: got %016x exp %016x", tag, got, exp)

    async def idle(self):
        await FallingEdge(self.dut.clk)
        self.dut.reg_read.value = 0
        self.dut.reg_write.value = 0

    async def write(self, addr, data):
        await FallingEdge(self.dut.clk)
        self.dut.reg_read.value = 0
        self.dut.reg_write.value = 1
        self.dut.reg_addr.value = addr
        self.dut.reg_wdata.value = data
        # 在下一个上升沿生效（模型在 read() 里取快照前更新）
        self._apply_after = (addr, data)
        self._commit()

    def _commit(self):
        addr, data = self._apply_after
        if addr == 0:
            self.state["a"] = data & M32
        elif addr == 1:
            self.state["b"] = data & M32
        elif addr == 2:
            self.state["op"] = data & 0xF

    async def read(self, addr, tag=""):
        await FallingEdge(self.dut.clk)
        self.dut.reg_write.value = 0
        self.dut.reg_read.value = 1
        self.dut.reg_addr.value = addr
        # 这次读将在下一个上升沿被接受；此前所有写已在模型里
        self.pending.append((self.cycle, self.snap(addr), tag or f"rd{addr:x}"))


async def reset(dut, n=2):
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(n):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1


@cocotb.test()
async def test_bench(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    await reset(dut)
    bus = Bus(dut)
    cocotb.start_soon(bus.monitor())
    rng = random.Random(1)

    # 复位后第一个沿就读（A-2），背靠背
    for a in (3, 0, 1, 2, 4, 5, 0x10000, 0x20003, 0x3FFFF):
        await bus.read(a, f"reset-{a:x}")
    await bus.idle()

    # 只读/未定义地址写入无效，高位忽略
    await bus.write(3, 0xFFFFFFFFFFFFFFFF); bus.state.update()  # RESULT 写无效（模型不变）
    await bus.write(4, 0x1234)
    await bus.write(0x10000, 0xDEAD)
    await bus.write(0x20001, 0xBEEF)
    await bus.write(0, 0xFFFFFFFF_12345678)
    await bus.write(1, 0xAAAAAAAA_00000021)
    await bus.write(2, 0xFFFFFFFF_FFFFFFF5)
    for a in (0, 1, 2, 3, 4, 5):
        await bus.read(a, f"hi-{a:x}")

    edges = [0, 1, M32, 0x7FFFFFFF, 0x80000000, 31, 32, 0xFFFFFFE0, 0x1F, 0x12345678]
    ops = [0, 1, 2, 3, 4, 5, 6, 7, 8, 0xD, 9, 0xA, 0xB, 0xC, 0xE, 0xF]
    for a in edges:
        for b in edges:
            for op in ops:
                await bus.write(0, a)
                await bus.write(1, b)
                await bus.write(2, op)
                await bus.read(3, f"edge a={a:x} b={b:x} op={op:x}")

    # 随机：读与写任意交错，包括读之后立刻写（快照）
    for i in range(30000):
        k = rng.random()
        if k < 0.45:
            addr = rng.choice([0, 1, 2, 0, 1, 2, 3, 0x10000 | rng.randrange(3)])
            v = rng.getrandbits(64)
            if rng.random() < 0.2:
                v = rng.choice(edges) | (rng.getrandbits(32) << 32)
            await bus.write(addr, v)
        elif k < 0.95:
            await bus.read(rng.choice([3, 3, 3, 3, 0, 1, 2, 4, 7]), f"rnd{i}")
        else:
            await bus.idle()

    await bus.idle()
    for _ in range(6):
        await RisingEdge(dut.clk)
    assert not bus.pending, f"未应答的读 {len(bus.pending)}"

    # 复位丢弃在途读（A-3）：读后下一沿复位
    await bus.read(3, "dropped")
    await FallingEdge(dut.clk)
    dut.reg_read.value = 1           # 复位沿上的读也被忽略
    dut.rst_n.value = 0
    bus.pending.clear()
    await FallingEdge(dut.clk)
    dut.reg_read.value = 0
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    bus.state = {"a": 0, "b": 0, "op": 0}
    await bus.read(3, "after-reset")
    await bus.read(0, "after-reset-a")
    await bus.idle()
    for _ in range(6):
        await RisingEdge(dut.clk)
    assert not bus.pending
    dut._log.info("checked %d reads, latencies %s, errors %d", bus.checked, bus.lat, bus.errors)
    assert bus.errors == 0
    assert bus.lat == {L_EXPECT}, bus.lat
