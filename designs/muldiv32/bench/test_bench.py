# Builder 的 bench：经寄存器总线试 muldiv32（不作为任何需求的证据）。
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

TOP = "muldiv32"
M32 = 0xFFFFFFFF
ID_VALUE = 0x4D554C4449563332
A_ID, A_OPA, A_OPB, A_CMD, A_STATUS, A_RESULT, A_DONE, A_REF = range(8)


def s32(x):
    return x - (1 << 32) if x & 0x80000000 else x


def ref(op, a, b):
    sa, sb = s32(a), s32(b)
    if op == 0:
        return (a * b) & M32
    if op == 1:
        return ((sa * sb) >> 32) & M32
    if op == 2:
        return ((sa * b) >> 32) & M32
    if op == 3:
        return ((a * b) >> 32) & M32
    if op == 4:
        if b == 0:
            return M32
        if sa == -(2 ** 31) and sb == -1:
            return 0x80000000
        q = abs(sa) // abs(sb)
        return (-q if (sa < 0) != (sb < 0) else q) & M32
    if op == 5:
        return M32 if b == 0 else a // b
    if op == 6:
        if b == 0:
            return a
        if sa == -(2 ** 31) and sb == -1:
            return 0
        r = abs(sa) % abs(sb)
        return (-r if sa < 0 else r) & M32
    return a if b == 0 else a % b


def expected_latency(op, a):
    if op < 4:
        return 6
    mag = abs(s32(a)) if op in (4, 6) else a
    return 5 + mag.bit_length()


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.edge = 0
        self.lat = {}

    async def tick(self):
        await RisingEdge(self.dut.clk)
        self.edge += 1

    async def idle(self, n=1):
        for _ in range(n):
            await self.tick()

    async def write(self, addr, data):
        d = self.dut
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        await self.tick()
        t = self.edge
        d.reg_write.value = 0
        d.reg_wdata.value = 0
        return t

    async def read(self, addr):
        d = self.dut
        d.reg_read.value = 1
        d.reg_addr.value = addr
        await self.tick()
        d.reg_read.value = 0
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 1, f"no rvalid for read of {addr:#x}"
        v = int(d.reg_rdata.value)
        await self.tick()
        return v

    async def op(self, op, a, b):
        d = self.dut
        await self.write(A_OPA, a)
        await self.write(A_OPB, b)
        done0 = await self.read(A_DONE)
        t0 = await self.write(A_CMD, op | (random.getrandbits(61) << 3))
        d.reg_read.value = 1
        d.reg_addr.value = A_STATUS
        first = True
        while True:
            await self.tick()
            await ReadOnly()
            assert int(d.reg_rvalid.value) == 1
            st = int(d.reg_rdata.value)
            if first:
                assert st == 1, f"STATUS right after CMD = {st:#x}"
                first = False
            if st == 2:
                break
            assert st == 1, f"STATUS = {st:#x} while busy"
            assert self.edge - t0 < 100, "no DONE"
        tr = self.edge
        lat = tr - 1 - t0
        await self.tick()
        d.reg_read.value = 0
        await self.tick()
        want = ref(op, a, b)
        got = await self.read(A_RESULT)
        assert got == want, f"op {op} a {a:#x} b {b:#x}: {got:#x} != {want:#x}"
        assert await self.read(A_CMD) == op
        assert await self.read(A_DONE) == (done0 + 1) & ((1 << 64) - 1)
        el = expected_latency(op, a)
        assert lat == el, f"op {op} a {a:#x}: latency {lat} != {el}"
        self.lat[(op >= 4, lat)] = self.lat.get((op >= 4, lat), 0) + 1
        return lat


async def monitor(dut):
    # R-2：无应答时 rdata = 0
    while True:
        await RisingEdge(dut.clk)
        await ReadOnly()
        if int(dut.rst_n.value) and not int(dut.reg_rvalid.value):
            assert int(dut.reg_rdata.value) == 0, "rdata != 0 without rvalid"


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    bus = Bus(dut)
    await bus.idle(3)
    dut.rst_n.value = 1
    cocotb.start_soon(monitor(dut))
    return bus


CORNERS = [0, 1, 2, 3, 0xFFFFFFFF, 0xFFFFFFFE, 0x7FFFFFFF, 0x7FFFFFFE, 0x80000000, 0x80000001,
           0x10000, 0xFFFF, 0x55555555, 0xAAAAAAAA, 7, 0xFFFFFFF9]


@cocotb.test()
async def test_regs_and_reset(dut):
    bus = await setup(dut)
    # 复位值
    assert await bus.read(A_ID) == ID_VALUE
    for a in range(1, 8):
        assert await bus.read(a) == 0, f"reset value of {a}"
    for a in (8, 9, 0x10, 0x10003, 0x20005, 0x3FFF8, 0x3FFFF):
        assert await bus.read(a) == 0
    # 读写 OPA/OPB，高位忽略
    await bus.write(A_OPA, 0xDEADBEEF_12345678)
    await bus.write(A_OPB, 0xCAFEF00D_9ABCDEF0)
    assert await bus.read(A_OPA) == 0x12345678
    assert await bus.read(A_OPB) == 0x9ABCDEF0
    # 写后下一拍读能看到（R-3）
    d = dut
    d.reg_write.value = 1
    d.reg_addr.value = A_OPA
    d.reg_wdata.value = 0x11112222
    await bus.tick()
    d.reg_write.value = 0
    d.reg_read.value = 1
    d.reg_addr.value = A_OPA
    await bus.tick()
    d.reg_read.value = 0
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 1 and int(d.reg_rdata.value) == 0x11112222
    await bus.tick()
    # 未定义地址和只读寄存器的写入无效（别名：0x10001 不是 OPA）
    for a in (A_ID, A_STATUS, A_RESULT, A_DONE, A_REF, 8, 0x10001, 0x3FFFF, 0x20003):
        await bus.write(a, 0xFFFFFFFF_FFFFFFFF)
    assert await bus.read(A_ID) == ID_VALUE
    assert await bus.read(A_OPA) == 0x11112222
    assert await bus.read(A_STATUS) == 0
    assert await bus.read(A_RESULT) == 0
    assert await bus.read(A_DONE) == 0
    assert await bus.read(A_REF) == 0
    assert await bus.read(A_CMD) == 0
    assert await bus.read(8) == 0
    # 一次运算
    await bus.op(0, 6, 7)
    assert await bus.read(A_RESULT) == 42
    # 背靠背读：每拍一次，顺序不变
    seq = [A_ID, A_RESULT, A_DONE, A_STATUS, 8, A_OPB]
    got = []
    d.reg_read.value = 1
    d.reg_addr.value = seq[0]
    for i in range(len(seq)):
        await bus.tick()
        if i + 1 < len(seq):
            d.reg_addr.value = seq[i + 1]
        else:
            d.reg_read.value = 0
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 1
        got.append(int(d.reg_rdata.value))
    await bus.tick()
    await ReadOnly()
    assert int(d.reg_rvalid.value) == 0
    assert got == [ID_VALUE, 42, 1, 2, 0, 7], [hex(x) for x in got]
    await bus.tick()
    # 复位放弃进行中的运算
    await bus.write(A_OPA, 0x80000000)
    await bus.write(A_OPB, 3)
    await bus.write(A_CMD, 4)
    await bus.idle(10)
    assert await bus.read(A_STATUS) == 1
    d.rst_n.value = 0
    await bus.idle(2)
    d.rst_n.value = 1
    await bus.idle(40)
    for a in range(1, 8):
        assert await bus.read(a) == 0, f"after reset, reg {a}"
    # 复位释放后第一拍就能写
    await bus.op(5, 100, 7)
    assert await bus.read(A_DONE) == 1


@cocotb.test()
async def test_handshake(dut):
    bus = await setup(dut)
    d = dut
    await bus.write(A_OPA, 0x80000000)
    await bus.write(A_OPB, 7)
    t0 = await bus.write(A_CMD, 5)           # DIVU 0x80000000/7，37 拍
    # 忙时改写 OPA/OPB，读回新值
    await bus.write(A_OPA, 1)
    await bus.write(A_OPB, 1)
    assert await bus.read(A_OPA) == 1
    # 忙时 CMD 被拒绝
    await bus.write(A_CMD, 0)
    await bus.write(A_CMD, 3)
    assert await bus.read(A_REF) == 2
    assert await bus.read(A_CMD) == 5
    assert await bus.read(A_STATUS) == 1
    # 一直写 CMD 直到完成那一拍：完成沿上的 CMD 写也算拒绝
    refused = 2
    while True:
        await bus.write(A_CMD, 0)
        refused += 1
        st = await bus.read(A_STATUS)
        if st == 2:
            break
    assert await bus.read(A_REF) == refused
    assert await bus.read(A_RESULT) == 0x80000000 // 7
    assert await bus.read(A_DONE) == 1
    # 完成沿恰好有 CMD 写：逐拍写 CMD，第一个看到 BUSY=0 之后的写才被接受
    await bus.write(A_OPA, 0xFFFFFFFF)
    await bus.write(A_OPB, 3)
    t0 = await bus.write(A_CMD, 5)            # 5 + 32 = 37
    n = 0
    while bus.edge - t0 < 36:
        await bus.write(A_CMD, 0)
        n += 1
    tc_write = await bus.write(A_CMD, 1)      # 在 t0+37 沿：完成沿，仍被拒绝
    assert tc_write == t0 + 37
    n += 1
    assert await bus.read(A_STATUS) == 2
    assert await bus.read(A_RESULT) == 0xFFFFFFFF // 3
    assert await bus.read(A_REF) == refused + n
    assert await bus.read(A_CMD) == 5
    # 下一次用新 OPA/OPB，DONE 保持到下一次启动
    await bus.op(1, 0x80000000, 0x80000000)
    assert await bus.read(A_RESULT) == 0x40000000


@cocotb.test()
async def test_func(dut):
    bus = await setup(dut)
    rnd = random.Random(1234)
    n = 0
    for op in range(8):
        for a in CORNERS:
            for b in CORNERS:
                await bus.op(op, a, b)
                n += 1
    for _ in range(4000):
        op = rnd.randrange(8)
        k = rnd.randrange(33)
        a = rnd.getrandbits(k) if k else 0
        if rnd.random() < 0.3:
            a = (-a) & M32
        kb = rnd.randrange(33)
        b = rnd.getrandbits(kb) if kb else 0
        if rnd.random() < 0.3:
            b = (-b) & M32
        await bus.op(op, a, b)
        n += 1
    # 每一个除法延迟类别 5..37
    for s in range(33):
        for op in (4, 5, 6, 7):
            a = (1 << s) - 1 if s else 0
            if op in (4, 6) and s == 32:
                a = 0x80000000
            await bus.op(op, a, rnd.getrandbits(32) | 1)
            n += 1
    dut._log.info(f"ops {n}, latencies {sorted(bus.lat.items())}")
    assert max(l for (_, l) in bus.lat) == 37
