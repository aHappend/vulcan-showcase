# Builder 自己的 bench（不作证据）：经 softreg 寄存器总线检查 isqrt32。
# 约定：在下降沿驱动输入、在下降沿采样输出。cycle() 的一次调用 = 一个上升沿 t：
# 它驱动的输入在沿 t 被采样，返回的是沿 t 之后的输出。读在沿 t 被采样，
# 应答就在 cycle() 返回的 (rvalid, rdata) 里（spec 第 4 节：沿 t 之后的那一拍）。
import math
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

TOP = "isqrt32"

ID_VALUE = 0x0069737172743332
A_ID, A_X, A_STATUS, A_RESULT, A_ACCEPT, A_IGNORE = range(6)
L = 17


def ref(x):
    r = math.isqrt(x)
    return ((x - r * r) << 32) | r


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.edge = 0

    async def cycle(self, read=0, write=0, addr=0, wdata=0, rst_n=1):
        d = self.dut
        d.rst_n.value = rst_n
        d.reg_read.value = read
        d.reg_write.value = write
        d.reg_addr.value = addr
        d.reg_wdata.value = wdata
        await FallingEdge(d.clk)
        self.edge += 1
        rv = int(d.reg_rvalid.value)
        rd = int(d.reg_rdata.value)
        if not rv:
            assert rd == 0, f"edge {self.edge}: rvalid=0 but rdata={rd:#x}"
        return rv, rd

    async def read(self, addr):
        rv, rd = await self.cycle(read=1, addr=addr)
        assert rv == 1, f"edge {self.edge}: read {addr:#x} not answered"
        return rd

    async def write(self, addr, wdata):
        rv, _ = await self.cycle(write=1, addr=addr, wdata=wdata)
        assert rv == 0, f"edge {self.edge}: stray rvalid on write"

    async def idle(self, n=1):
        for _ in range(n):
            rv, _ = await self.cycle()
            assert rv == 0, f"edge {self.edge}: stray rvalid on idle"


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    bus = Bus(dut)
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    await FallingEdge(dut.clk)
    for _ in range(3):
        await bus.cycle(rst_n=0)
    await bus.idle(2)
    return bus


async def check_reset_values(bus):
    assert await bus.read(A_ID) == ID_VALUE
    for a in (A_X, A_STATUS, A_RESULT, A_ACCEPT, A_IGNORE):
        v = await bus.read(a)
        assert v == 0, f"reset value of reg {a}: {v:#x}"


async def compute(bus, x, prev_result):
    """写 x（沿 t0），检查 t0+17 的读还是旧结果，t0+18 的读是新结果，然后 STATUS=done。"""
    await bus.write(A_X, x | (0xDEADBEEF << 32))   # 高 32 位应被忽略
    await bus.idle(16)                             # t0+1 .. t0+16
    r17 = await bus.read(A_RESULT)                 # t0+17：沿前 busy=1
    assert r17 == prev_result, f"x={x:#x}: RESULT at t0+17 {r17:#x}, want old {prev_result:#x}"
    r18 = await bus.read(A_RESULT)                 # t0+18
    want = ref(x)
    assert r18 == want, f"x={x:#x}: RESULT {r18:#x}, want {want:#x}"
    st = await bus.read(A_STATUS)
    assert st == 2, f"x={x:#x}: STATUS {st:#x} after done"
    return want


@cocotb.test()
async def test_values(dut):
    bus = await start(dut)
    await check_reset_values(bus)
    rng = random.Random(12345)
    vals = [0, 1, 2, 3, 4, 5, 8, 9, 15, 16, 17, 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFE0001,
            0xFFFE0000, 0x80000000, 0x7FFFFFFF, 0x40000000, 0x3FFFFFFF]
    ks = list(range(0, 300)) + [65535, 65534, 46340, 46341, 32768, 32767] + \
        [rng.randrange(2, 65535) for _ in range(1500)]
    for k in ks:
        for d in (-1, 0, 1):
            v = k * k + d
            if 0 <= v <= 0xFFFFFFFF:
                vals.append(v)
    for _ in range(6000):
        vals.append(rng.randrange(0, 1 << 32))
        w = rng.randint(1, 32)
        vals.append(rng.randrange(0, 1 << w))
    prev = 0
    acc = 0
    for x in vals:
        prev = await compute(bus, x, prev)
        acc += 1
    assert await bus.read(A_ACCEPT) == acc
    assert await bus.read(A_IGNORE) == 0
    assert await bus.read(A_X) == vals[-1]
    assert ref(0xFFFFFFFF) == 0x0001FFFE0000FFFF
    dut._log.info(f"checked {len(vals)} values")


@cocotb.test()
async def test_edge_timing(dut):
    """第 5 节逐沿：每拍读 STATUS / RESULT，看 busy、done、RESULT 的更新沿。"""
    bus = await start(dut)
    x1, x2 = 1000000, 0xFFFFFFFF
    # 第一次计算，每拍读 STATUS（连续读，rvalid 每拍为 1）
    await bus.write(A_X, x1)                      # t0
    for i in range(1, L + 1):                      # t0+1 .. t0+17
        st = await bus.read(A_STATUS)
        assert st == 1, f"t0+{i}: STATUS {st:#x}, want busy"
    st = await bus.read(A_STATUS)                  # t0+18
    assert st == 2, f"t0+18: STATUS {st:#x}, want done"
    for _ in range(5):
        assert await bus.read(A_STATUS) == 2       # 读不清 done
    assert await bus.read(A_RESULT) == ref(x1)
    # 第二次计算，每拍读 RESULT
    await bus.write(A_X, x2)
    for i in range(1, L + 1):
        r = await bus.read(A_RESULT)
        assert r == ref(x1), f"t0+{i}: RESULT {r:#x}, want old"
    r = await bus.read(A_RESULT)
    assert r == ref(x2) == 0x0001FFFE0000FFFF, f"t0+18: RESULT {r:#x}"
    # 写之后下一拍读 STATUS：busy=1，done 已清
    await bus.idle(3)
    await bus.write(A_X, 2)
    assert await bus.read(A_STATUS) == 1
    assert await bus.read(A_X) == 2
    await bus.idle(L - 2)                          # 到 t0+17
    assert await bus.read(A_STATUS) == 2           # t0+18
    assert await bus.read(A_RESULT) == 0x0000000100000001
    # 读写同拍（shell 不会这样做）：读返回沿前的值
    rv, rd = await bus.cycle(read=1, write=1, addr=A_X, wdata=77)
    assert rv == 1 and rd == 2, f"read+write same edge: {rv} {rd:#x}"
    assert await bus.read(A_X) == 77
    assert await bus.read(A_STATUS) == 1
    await bus.idle(20)
    assert await bus.read(A_RESULT) == ref(77)


@cocotb.test()
async def test_ignore(dut):
    bus = await start(dut)
    xa, xb = 123456789, 4000000000
    await bus.write(A_X, xa)                       # t0
    await bus.write(A_X, xb)                       # t0+1 忽略
    await bus.idle(14)                             # t0+2..t0+15
    await bus.write(A_X, xb + 1)                   # t0+16 忽略
    await bus.write(A_X, xb + 2)                   # t0+17 完成沿，忽略
    await bus.write(A_X, xb + 3)                   # t0+18 接受
    assert await bus.read(A_X) == xb + 3
    assert await bus.read(A_ACCEPT) == 2
    assert await bus.read(A_IGNORE) == 3
    assert await bus.read(A_STATUS) == 1
    await bus.idle(20)
    assert await bus.read(A_RESULT) == ref(xb + 3)
    # 另一次：被忽略的写不改 X、不改结果；忙时写别的地址不计入 IGNORE
    await bus.write(A_X, xa)
    for a in (0, 2, 3, 4, 5, 6, 0x20001, 0x3FFFF):
        await bus.write(a, 0x5555)
    await bus.write(A_X, 99)
    await bus.idle(20)
    assert await bus.read(A_X) == xa
    assert await bus.read(A_RESULT) == ref(xa)
    assert await bus.read(A_IGNORE) == 4
    assert await bus.read(A_ACCEPT) == 3
    assert await bus.read(A_STATUS) == 2


@cocotb.test()
async def test_regs(dut):
    bus = await start(dut)
    await check_reset_values(bus)
    # 表外地址读 0；别名地址不当作 0..5
    outs = [6, 7, 8, 0x100, 0x10001, 0x20000, 0x20001, 0x3FFFF, 0x3FFF8, 0x40 | 1, 0x10000]
    for a in outs:
        assert await bus.read(a) == 0, f"addr {a:#x}"
    # 表外/只读地址写无效，不启动计算
    for a in outs + [A_ID, A_STATUS, A_RESULT, A_ACCEPT, A_IGNORE]:
        await bus.write(a, 0xFFFFFFFFFFFFFFFF)
        await bus.idle(1)
    await check_reset_values(bus)
    # 每拍一个读，连续应答
    for a in [0, 1, 2, 3, 4, 5, 6] * 3:
        await bus.read(a)
    # 读后空闲：rvalid 只一拍
    rv, _ = await bus.cycle(read=1, addr=A_ID)
    assert rv == 1
    rv, rd = await bus.cycle()
    assert rv == 0 and rd == 0
    # 复位：计算中复位，复位沿上的读不应答；复位前一沿的读照常应答
    await bus.write(A_X, 0xFFFFFFFF)
    await bus.idle(5)
    rv, rd = await bus.cycle(read=1, addr=A_ID)          # 沿 t-1
    assert rv == 1 and rd == ID_VALUE
    rv, rd = await bus.cycle(read=1, addr=A_ID, rst_n=0)  # 沿 t：复位，读丢弃
    assert rv == 0 and rd == 0
    rv, rd = await bus.cycle(write=1, addr=A_X, wdata=5, rst_n=0)  # 复位中写无效
    assert rv == 0
    await bus.idle(25)
    await check_reset_values(bus)
    # 复位后正常工作
    r = await compute(bus, 4294967295, 0)
    assert r == 0x0001FFFE0000FFFF
    assert await bus.read(A_ACCEPT) == 1
