# Builder 自用 bench：rv32_exu 的基本功能、拍级延迟、非法字、忙时写忽略、复位。不作为任何要求的证据。
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

TOP = "rv32_exu"

A_INSTR, A_STATUS, A_COUNT, A_ILLCNT, A_RESULT, A_ID = 32, 33, 34, 35, 36, 37
M32 = 0xFFFFFFFF


def s32(v):
    v &= M32
    return v - (1 << 32) if v & 0x80000000 else v


# ---------------- 参考模型（只按 spec §5） ----------------
def legal(ins):
    opc, f3, f7 = ins & 0x7F, (ins >> 12) & 7, ins >> 25
    if opc == 0b0110011:
        return f7 in (0, 1) or (f7 == 0x20 and f3 in (0, 5))
    if opc == 0b0010011:
        if f3 == 1:
            return f7 == 0
        if f3 == 5:
            return f7 in (0, 0x20)
        return True
    return False


def execute(ins, x):
    """返回 (legal, result)。"""
    if not legal(ins):
        return False, None
    opc, f3, f7 = ins & 0x7F, (ins >> 12) & 7, ins >> 25
    a = x[(ins >> 15) & 31]
    if opc == 0b0110011:
        b = x[(ins >> 20) & 31]
    else:
        b = (s32(ins) >> 20) & M32
    sh = b & 31
    if opc == 0b0110011 and f7 == 1:
        if f3 == 0:
            r = a * b
        elif f3 == 1:
            r = (s32(a) * s32(b)) >> 32
        elif f3 == 2:
            r = (s32(a) * b) >> 32
        elif f3 == 3:
            r = (a * b) >> 32
        elif f3 == 4:
            if b == 0:
                r = M32
            elif a == 0x80000000 and b == M32:
                r = a
            else:
                q = abs(s32(a)) // abs(s32(b))
                r = -q if (s32(a) < 0) != (s32(b) < 0) else q
        elif f3 == 5:
            r = M32 if b == 0 else a // b
        elif f3 == 6:
            if b == 0:
                r = a
            elif a == 0x80000000 and b == M32:
                r = 0
            else:
                rm = abs(s32(a)) % abs(s32(b))
                r = -rm if s32(a) < 0 else rm
        else:
            r = a if b == 0 else a % b
        return True, r & M32
    alt = (ins >> 30) & 1
    if f3 == 0:
        r = a - b if (opc == 0b0110011 and alt) else a + b
    elif f3 == 1:
        r = a << sh
    elif f3 == 2:
        r = int(s32(a) < s32(b))
    elif f3 == 3:
        r = int(a < b)
    elif f3 == 4:
        r = a ^ b
    elif f3 == 5:
        r = (s32(a) >> sh) if alt else (a >> sh)
    elif f3 == 6:
        r = a | b
    else:
        r = a & b
    return True, r & M32


def latency(ins, x):
    """设计的确切延迟（notes/design.md）。"""
    if not legal(ins):
        return 1
    opc, f3, f7 = ins & 0x7F, (ins >> 12) & 7, ins >> 25
    if opc == 0b0110011 and f7 == 1:
        if f3 < 4:
            return 7
        a = x[(ins >> 15) & 31]
        mag = abs(s32(a)) if f3 in (4, 6) else a
        return 6 + mag.bit_length()
    return 1


def r_type(f7, rs2, rs1, f3, rd, opc=0b0110011):
    return (f7 << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | opc


def i_type(imm, rs1, f3, rd):
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | 0b0010011


LEGAL_R = [(0, f3) for f3 in range(8)] + [(0x20, 0), (0x20, 5)] + [(1, f3) for f3 in range(8)]


def rand_instr(rng):
    k = rng.random()
    rd, rs1, rs2 = rng.randrange(32), rng.randrange(32), rng.randrange(32)
    if k < 0.05:
        while True:
            w = rng.getrandbits(32)
            if rng.random() < 0.5:   # 近合法的非法字
                w = (w & ~0x7F) | rng.choice([0b0110011, 0b0010011, 0b0110111, 0b0010111, 0b1100011, 0b0000011])
            if not legal(w):
                return w
    if k < 0.55:
        f7, f3 = rng.choice(LEGAL_R)
        return r_type(f7, rs2, rs1, f3, rd)
    f3 = rng.choice([0, 1, 2, 3, 4, 5, 6, 7])
    if f3 == 1:
        return i_type(rng.randrange(32), rs1, 1, rd)
    if f3 == 5:
        return i_type(rng.randrange(32) | (0x400 if rng.random() < 0.5 else 0), rs1, 5, rd)
    return i_type(rng.getrandbits(12), rs1, f3, rd)


EDGE = [0, 1, M32, 0x7FFFFFFF, 0x80000000, 2, 31, 32, 0xFFFFFFFE, 0x80000001]


class Bus:
    def __init__(self, dut):
        self.dut = dut
        dut.reg_read.value = 0
        dut.reg_write.value = 0
        dut.reg_addr.value = 0
        dut.reg_wdata.value = 0

    async def write(self, addr, data):
        d = self.dut
        await FallingEdge(d.clk)
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        await FallingEdge(d.clk)
        d.reg_write.value = 0
        assert int(d.reg_rvalid.value) == 0

    async def read(self, addr):
        d = self.dut
        await FallingEdge(d.clk)
        d.reg_read.value = 1
        d.reg_addr.value = addr
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        assert int(d.reg_rvalid.value) == 1, f"no rvalid for read of {addr}"
        v = int(d.reg_rdata.value)
        await FallingEdge(d.clk)
        assert int(d.reg_rvalid.value) == 0, "rvalid longer than 1 cycle"
        assert v >> 32 == 0, f"high word not 0: {v:#x}"
        return v

    async def run(self, ins):
        """写 INSTR，然后每拍读 STATUS（连续读），返回 (L, status)。"""
        d = self.dut
        await FallingEdge(d.clk)
        d.reg_write.value = 1
        d.reg_addr.value = A_INSTR
        d.reg_wdata.value = ins | (0xDEADBEEF << 32)
        await FallingEdge(d.clk)          # 写已在 t0 采样
        d.reg_write.value = 0
        d.reg_read.value = 1
        d.reg_addr.value = A_STATUS
        k = 0
        while True:
            await FallingEdge(d.clk)
            k += 1
            assert int(d.reg_rvalid.value) == 1
            st = int(d.reg_rdata.value)
            if k == 1:
                assert st == 1, f"t0+1 read not BUSY: {st:#x}"
            if st & 2:
                d.reg_read.value = 0
                await FallingEdge(d.clk)
                return k - 1, st
            assert st == 1, f"status {st:#x}"
            assert k < 80, "no completion"


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    bus = Bus(dut)
    dut.rst_n.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    return bus


async def check_reset_state(bus):
    for a, want in [(A_STATUS, 0), (A_COUNT, 0), (A_ILLCNT, 0), (A_INSTR, 0), (A_RESULT, 0), (A_ID, 0x52563332)]:
        v = await bus.read(a)
        assert v == want, f"reset value of {a}: {v:#x} != {want:#x}"


@cocotb.test()
async def test_basic_and_latency(dut):
    bus = await setup(dut)
    await check_reset_state(bus)
    rng = random.Random(1)
    x = [0] + [rng.choice(EDGE + [rng.getrandbits(32)]) for _ in range(31)]
    for i in range(1, 32):
        await bus.write(i, x[i] | (0xABCD << 48))
    await bus.write(0, 0x12345678)
    assert await bus.read(0) == 0
    for a in (38, 64, 96, 0x10020, 0x3FFFF, 0x20 | 0x20000):
        await bus.write(a, 0x55)
        assert await bus.read(a) == 0, f"alias {a:#x}"
    for i in range(32):
        assert await bus.read(i) == x[i]
    count = ill = 0
    result = 0
    # 每种合法指令 x 边界操作数，测延迟与结果
    for f7, f3 in LEGAL_R:
        for va in EDGE[:5] + [0x1234]:
            for vb in EDGE[:5] + [7]:
                await bus.write(5, va)
                await bus.write(6, vb)
                x[5], x[6] = va, vb
                ins = r_type(f7, 6, 5, f3, 7)
                want_l = latency(ins, x)
                ok, r = execute(ins, x)
                L, st = await bus.run(ins)
                count += 1
                result = r
                x[7] = r
                assert st == 2
                assert L == want_l, f"{ins:#010x} a={va:#x} b={vb:#x}: L={L} want {want_l}"
                got = await bus.read(7)
                assert got == r, f"{ins:#010x} a={va:#x} b={vb:#x}: {got:#x} != {r:#x}"
                assert await bus.read(A_RESULT) == r
    assert await bus.read(A_COUNT) == count
    # 非法字：L=1，寄存器不变
    for ins in [0x123452B7, 0x00000017, 0x0000006F, 0x00000067, 0x00000063, 0x00000003, 0x00000023, 0x0000000F,
                0x00000073, 0x00100073, 0x0000001B, 0x0000003B, 0x00000032, 0xFFFFFFFF, 0x00000000,
                r_type(0x20, 1, 2, 1, 3), r_type(0x02, 1, 2, 0, 3), r_type(0x40, 1, 2, 0, 3),
                i_type(0x420, 1, 1, 3), i_type(0x020, 1, 5, 3), i_type(0x600, 1, 5, 3)]:
        L, st = await bus.run(ins)
        count += 1
        ill += 1
        assert (L, st) == (1, 6), f"illegal {ins:#010x}: L={L} st={st:#x}"
        assert await bus.read(A_RESULT) == result
    for i in range(32):
        assert await bus.read(i) == x[i], f"x{i} changed by illegal"
    assert await bus.read(A_COUNT) == count
    assert await bus.read(A_ILLCNT) == ill
    # rd = x0：RESULT 更新，x0 仍为 0
    L, st = await bus.run(i_type(0x7FF, 5, 0, 0))
    assert st == 2 and L == 1
    assert await bus.read(0) == 0
    assert await bus.read(A_RESULT) == (x[5] + 0x7FF) & M32


@cocotb.test()
async def test_busy_writes_ignored_and_reset(dut):
    bus = await setup(dut)
    d = dut
    await bus.write(3, 100)
    await bus.write(4, 7)
    await bus.write(9, 0xAAAA)
    # DIVU x5 = x3/x4，执行中写 x9 与 INSTR，应被忽略
    ins = r_type(1, 4, 3, 5, 5)
    await FallingEdge(d.clk)
    d.reg_write.value = 1
    d.reg_addr.value = A_INSTR
    d.reg_wdata.value = ins
    await FallingEdge(d.clk)
    d.reg_addr.value = 9
    d.reg_wdata.value = 0x1111
    await FallingEdge(d.clk)
    d.reg_addr.value = A_INSTR
    d.reg_wdata.value = i_type(1, 0, 0, 9)
    await FallingEdge(d.clk)
    d.reg_write.value = 0
    for _ in range(60):
        await FallingEdge(d.clk)
    assert await bus.read(A_STATUS) == 2
    assert await bus.read(5) == 100 // 7
    assert await bus.read(9) == 0xAAAA
    assert await bus.read(A_INSTR) == ins
    assert await bus.read(A_COUNT) == 1
    # 完成沿上的写被忽略：ADDI 的 tc = t0+1，在 t0+1 采样一次写 x9
    await FallingEdge(d.clk)
    d.reg_write.value = 1
    d.reg_addr.value = A_INSTR
    d.reg_wdata.value = i_type(5, 0, 0, 10)
    await FallingEdge(d.clk)
    d.reg_addr.value = 9
    d.reg_wdata.value = 0x2222
    await FallingEdge(d.clk)
    d.reg_addr.value = 9
    d.reg_wdata.value = 0x3333     # t0+2：正常执行
    await FallingEdge(d.clk)
    d.reg_write.value = 0
    assert await bus.read(9) == 0x3333
    assert await bus.read(10) == 5
    # 执行中复位：MUL 被放弃，不写 rd，状态清 0
    await bus.write(11, 0x5555)
    await bus.write(12, 0x1234)
    await bus.write(3, 3)
    await FallingEdge(d.clk)
    d.reg_write.value = 1
    d.reg_addr.value = A_INSTR
    d.reg_wdata.value = r_type(1, 3, 3, 0, 11)
    await FallingEdge(d.clk)
    d.reg_write.value = 0
    await FallingEdge(d.clk)
    d.rst_n.value = 0
    d.reg_write.value = 1          # 复位沿上的写 x12 不执行
    d.reg_addr.value = 12
    d.reg_wdata.value = 0x7777
    await FallingEdge(d.clk)
    d.reg_write.value = 0
    d.reg_read.value = 1           # 复位沿上的读不应答
    d.reg_addr.value = A_ID
    await FallingEdge(d.clk)
    assert int(d.reg_rvalid.value) == 0
    d.reg_read.value = 0
    for _ in range(10):
        await FallingEdge(d.clk)
    d.rst_n.value = 1
    await check_reset_state(bus)
    assert await bus.read(11) == 0x5555
    assert await bus.read(12) == 0x1234
    # 复位后照常工作
    L, st = await bus.run(r_type(1, 3, 3, 0, 11))
    assert (L, st) == (7, 2)
    assert await bus.read(11) == 9


@cocotb.test()
async def test_random_sequence(dut):
    bus = await setup(dut)
    rng = random.Random(12345)
    x = [0] + [rng.choice(EDGE + [rng.getrandbits(32)] * 3) for _ in range(31)]
    for i in range(1, 32):
        await bus.write(i, x[i])
    count = ill = 0
    result = 0
    N = 3000
    for n in range(N):
        ins = rand_instr(rng)
        ok, r = execute(ins, x)
        want_l = latency(ins, x)
        L, st = await bus.run(ins)
        count += 1
        rd = (ins >> 7) & 31
        if ok:
            result = r
            if rd:
                x[rd] = r
            assert st == 2, f"#{n} {ins:#010x} st={st:#x}"
        else:
            ill += 1
            assert st == 6, f"#{n} {ins:#010x} st={st:#x}"
        assert L == want_l, f"#{n} {ins:#010x}: L={L} want {want_l}"
        got = await bus.read(rd)
        assert got == x[rd], f"#{n} {ins:#010x}: x{rd}={got:#x} want {x[rd]:#x}"
        assert await bus.read(A_RESULT) == result
    for i in range(32):
        assert await bus.read(i) == x[i], f"final x{i}"
    assert await bus.read(A_COUNT) == count
    assert await bus.read(A_ILLCNT) == ill
