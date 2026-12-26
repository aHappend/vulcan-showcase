"""EDGE：合同列出的边界用例，每个都从复位开始，所有读数由台架逐拍与参考模型比较；
关键的期望值另用 expect_read 写成字面值（先自查模型确实到了这个角落）。
"""
import random

import cocotb

import cam_model as cm
from cam_bench import Bus

TOP = "cam16"

RES_HIT = 1 << 40


def res(value, idx, count):
    return (value & cm.M32) | (idx << 32) | RES_HIT | (count << 48)


async def wr_entry(bus, i, key, mask, value, junk=0):
    await bus.write(cm.KEY_MASK, (mask << 32) | key)
    await bus.write(cm.VALUE, value | (junk << 32 & cm.M64))
    await bus.write(cm.CMD, cm.cmd_word(i, cm.OP_WRITE, junk))


async def inv_entry(bus, i, junk=0):
    await bus.write(cm.CMD, cm.cmd_word(i, cm.OP_INV, junk))


async def lookup(bus, key, want):
    await bus.write(cm.LOOKUP, key)
    await bus.expect_read(cm.RESULT, want)


async def start(dut):
    bus = Bus(dut)
    await bus.start()
    return bus


async def finish(bus):
    await bus.drain()
    assert bus.reads_checked == bus.reads_issued


@cocotb.test()
async def test_edge__reset_values(dut):
    """复位后的值；做过操作之后再复位，一切回到复位值。"""
    bus = await start(dut)
    bus.ctx = "after initial reset"
    await bus.expect_read(cm.ID, 0x00000043414D3136)
    for a in range(1, cm.NREG):
        await bus.expect_read(a, 0)
    for i in range(16):
        await bus.read_entry(i)
    rng = random.Random(1)
    for i in range(16):
        await wr_entry(bus, i, rng.getrandbits(32), rng.getrandbits(32) | 1, rng.getrandbits(32) | 1)
    await bus.write(cm.SEL, 5)
    await lookup(bus, bus.m.entries[3][1], cm.result_of(bus.m.entries, bus.m.entries[3][1]))
    await inv_entry(bus, 2)
    bus.ctx = "before second reset"
    await bus.read_all_regs()
    await bus.drain()
    assert bus.m.wr == 16 and bus.m.lk == 1 and bus.m.inv == 1
    await bus.reset(3)
    bus.ctx = "after second reset (state had been non-zero)"
    await bus.expect_read(cm.ID, 0x00000043414D3136)
    for a in range(1, cm.NREG):
        await bus.expect_read(a, 0)
    for i in range(16):
        await bus.read_entry(i)
        await bus.expect_read(cm.ENTRY_KM, 0)
        await bus.expect_read(cm.ENTRY_V, 0)
    # 复位后表里没有残留：掩码全 0 的查找应全不命中（旧表的项若残留且有效就会命中）
    await lookup(bus, 0, 0)
    await finish(bus)


@cocotb.test()
async def test_edge__mask_zero_and_full(dut):
    """掩码全 0 的有效项匹配任意键；掩码全 1 只匹配原键，翻转任何一位都不命中。"""
    bus = await start(dut)
    rng = random.Random(2)
    k = 0xA5C3_1E7B
    await wr_entry(bus, 6, k, cm.M32, 0x6666_0006)
    bus.ctx = "mask all ones"
    await lookup(bus, k, res(0x6666_0006, 6, 1))
    for b in range(32):
        bus.ctx = f"mask all ones, key bit {b} flipped"
        await lookup(bus, k ^ (1 << b), 0)
    await wr_entry(bus, 9, 0x1234_5678, 0, 0x9999_0009)
    for t in range(40):
        key = rng.getrandbits(32) if t else k ^ 1
        bus.ctx = f"mask zero entry 9 with entry 6 exact; key {key:#x}"
        await lookup(bus, key, res(0x9999_0009, 9, 1))
    for key in (0, cm.M32, 0x1234_5678):
        await lookup(bus, key, res(0x9999_0009, 9, 1))
    bus.ctx = "exact key hits both 6 and 9"
    await lookup(bus, k, res(0x6666_0006, 6, 2))
    # 部分掩码：只比较掩码为 1 的位
    await inv_entry(bus, 9)
    await wr_entry(bus, 3, 0x1234_0000, 0xFFFF_0000, 0x3333_0003)
    bus.ctx = "contract example: key 0x12340000 mask 0xffff0000"
    await lookup(bus, 0x1234_ABCD, res(0x3333_0003, 3, 1))
    await lookup(bus, 0x1235_ABCD, 0)
    await finish(bus)


@cocotb.test()
async def test_edge__entry0_and_15(dut):
    """第 0 项和第 15 项：各自单独命中、读回，以及同时命中时取第 0 项。"""
    bus = await start(dut)
    await wr_entry(bus, 15, 0xF00D_000F, cm.M32, 0x1515_1515)
    bus.ctx = "only entry 15"
    await lookup(bus, 0xF00D_000F, res(0x1515_1515, 15, 1))
    await bus.read_entry(15)
    await bus.expect_read(cm.ENTRY_KM, (cm.M32 << 32) | 0xF00D_000F)
    await bus.expect_read(cm.ENTRY_V, (1 << 32) | 0x1515_1515)
    await bus.expect_read(cm.VALID, 1 << 15)
    await wr_entry(bus, 0, 0xF00D_0000, 0xFFFF_0000, 0x0000_0A0A)
    bus.ctx = "entries 0 and 15 both hit"
    await lookup(bus, 0xF00D_000F, res(0x0A0A, 0, 2))
    bus.ctx = "only entry 0 hits"
    await lookup(bus, 0xF00D_0001, res(0x0A0A, 0, 1))
    await bus.read_entry(0)
    await bus.expect_read(cm.VALID, (1 << 15) | 1)
    await inv_entry(bus, 0)
    bus.ctx = "entry 0 invalidated, 15 hits"
    await lookup(bus, 0xF00D_000F, res(0x1515_1515, 15, 1))
    await inv_entry(bus, 15)
    await lookup(bus, 0xF00D_000F, 0)
    await bus.expect_read(cm.VALID, 0)
    await finish(bus)


@cocotb.test()
async def test_edge__all16_hit(dut):
    """16 项全部命中（命中数 16），然后从第 0 项起逐个失效，命中数 15..1，最小项号随之后移；再从第 15 项倒着来。"""
    bus = await start(dut)
    key = 0x0BAD_CAFE
    for i in range(16):
        mask = [0, cm.M32, 0xFFFF_0000, 0x0000_FFFF][i % 4]
        await wr_entry(bus, i, key if mask else 0x5555_5555, mask, 0x1000_0000 + i * 0x0101)
    await bus.expect_read(cm.VALID, 0xFFFF)
    bus.ctx = "all 16 valid, all match"
    await lookup(bus, key, res(0x1000_0000, 0, 16))
    for i in range(15):
        await inv_entry(bus, i)
        bus.ctx = f"entries 0..{i} invalidated"
        await lookup(bus, key, res(0x1000_0000 + (i + 1) * 0x0101, i + 1, 15 - i))
    for i in range(15):
        await wr_entry(bus, i, key, cm.M32, 0x2000_0000 + i)
    await lookup(bus, key, res(0x2000_0000, 0, 16))
    for i in range(15, 0, -1):
        await inv_entry(bus, i)
        bus.ctx = f"entries {i}..15 invalidated"
        await lookup(bus, key, res(0x2000_0000, 0, i))
    await finish(bus)


@cocotb.test()
async def test_edge__overwrite_valid(dut):
    """覆盖一个有效项：旧键不再命中，新键命中，读回新内容，WR_COUNT 每次 +1。"""
    bus = await start(dut)
    await wr_entry(bus, 7, 0x1111_1111, cm.M32, 0xAAAA_0001)
    await lookup(bus, 0x1111_1111, res(0xAAAA_0001, 7, 1))
    await wr_entry(bus, 7, 0x2222_2222, 0xFFFF_FF00, 0xBBBB_0002)
    bus.ctx = "entry 7 overwritten"
    await lookup(bus, 0x1111_1111, 0)
    await lookup(bus, 0x2222_22FF, res(0xBBBB_0002, 7, 1))
    await bus.read_entry(7)
    await bus.expect_read(cm.ENTRY_KM, (0xFFFF_FF00 << 32) | 0x2222_2222)
    await bus.expect_read(cm.ENTRY_V, (1 << 32) | 0xBBBB_0002)
    await bus.expect_read(cm.WR_COUNT, 2)
    # 覆盖一个已失效的项也会让它重新有效
    await inv_entry(bus, 7)
    await wr_entry(bus, 7, 0x3333_3333, cm.M32, 0xCCCC_0003)
    await lookup(bus, 0x3333_3333, res(0xCCCC_0003, 7, 1))
    await bus.expect_read(cm.WR_COUNT, 3)
    await finish(bus)


@cocotb.test()
async def test_edge__invalidate_invalid(dut):
    """让无效项失效：INV_COUNT 照样 +1、表不变；让有效项失效：键、掩码、值保留，只清有效位。"""
    bus = await start(dut)
    await inv_entry(bus, 4)
    bus.ctx = "invalidate never-written entry 4"
    await bus.expect_read(cm.INV_COUNT, 1)
    await bus.expect_read(cm.VALID, 0)
    await bus.read_entry(4)
    await bus.expect_read(cm.ENTRY_V, 0)
    await wr_entry(bus, 4, 0x4444_4444, 0xF0F0_F0F0, 0x0404_0404)
    await inv_entry(bus, 4)
    bus.ctx = "entry 4 written then invalidated: contents kept"
    await bus.read_entry(4)
    await bus.expect_read(cm.ENTRY_KM, (0xF0F0_F0F0 << 32) | 0x4444_4444)
    await bus.expect_read(cm.ENTRY_V, 0x0404_0404)
    await lookup(bus, 0x4444_4444, 0)
    await inv_entry(bus, 4)
    bus.ctx = "entry 4 invalidated again"
    await bus.expect_read(cm.INV_COUNT, 3)
    await bus.read_entry(4)
    await bus.expect_read(cm.ENTRY_KM, (0xF0F0_F0F0 << 32) | 0x4444_4444)
    await bus.expect_read(cm.WR_COUNT, 1)
    await finish(bus)


@cocotb.test()
async def test_edge__result_holds(dut):
    """查找之后再改表（写入、覆盖、失效），RESULT 保持不变，直到下一次 LOOKUP 写。"""
    bus = await start(dut)
    await wr_entry(bus, 5, 0xCAFE_0000, 0xFFFF_0000, 0x5050_5050)
    await lookup(bus, 0xCAFE_1234, res(0x5050_5050, 5, 1))
    await wr_entry(bus, 1, 0xCAFE_1234, cm.M32, 0x0101_0101)
    bus.ctx = "after write of entry 1 that would hit"
    await bus.expect_read(cm.RESULT, res(0x5050_5050, 5, 1))
    await inv_entry(bus, 5)
    await wr_entry(bus, 5, 0, 0, 0x7777_7777)
    await inv_entry(bus, 1)
    bus.ctx = "after invalidate/overwrite"
    await bus.expect_read(cm.RESULT, res(0x5050_5050, 5, 1))
    await bus.idle(20)
    await bus.expect_read(cm.RESULT, res(0x5050_5050, 5, 1))
    await bus.write(cm.SEL, 5)
    await bus.write(cm.KEY_MASK, 0x1234)
    await bus.write(cm.VALUE, 0x1234)
    await bus.expect_read(cm.RESULT, res(0x5050_5050, 5, 1))
    await lookup(bus, 0xCAFE_1234, res(0x7777_7777, 5, 1))
    # 一次全不命中之后改表，RESULT 保持 0
    await inv_entry(bus, 5)
    await lookup(bus, 0xCAFE_1234, 0)
    await wr_entry(bus, 0, 0, 0, 0x0F0F_0F0F)
    await bus.expect_read(cm.RESULT, 0)
    await finish(bus)


@cocotb.test()
async def test_edge__cmd_then_lookup(dut):
    """CMD 写之后紧接下一拍写 LOOKUP：查找看到新表（写入和失效两个方向）；KEY_MASK/VALUE 写后下一拍的 CMD 用新值；
    SEL 写后下一拍的 ENTRY 读是新项。"""
    bus = await start(dut)
    rng = random.Random(8)
    for t in range(200):
        i = rng.randrange(16)
        key = rng.getrandbits(32)
        val = rng.getrandbits(32)
        bus.ctx = f"iter {t}: write entry {i} then LOOKUP next cycle"
        await bus.write(cm.KEY_MASK, (cm.M32 << 32) | key)
        await bus.write(cm.VALUE, val)
        await bus.write(cm.CMD, cm.cmd_word(i, cm.OP_WRITE))
        await bus.write(cm.LOOKUP, key)
        await bus.read(cm.RESULT)
        assert bus.m.result & RES_HIT, "bench self-check: the lookup right after the write must hit"
        bus.ctx = f"iter {t}: invalidate entry {i} then LOOKUP next cycle"
        await bus.write(cm.CMD, cm.cmd_word(i, cm.OP_INV))
        await bus.write(cm.LOOKUP, key)
        await bus.read(cm.RESULT)
        bus.ctx = f"iter {t}: rewrite entry {i}, SEL then ENTRY reads next cycle"
        await bus.write(cm.CMD, cm.cmd_word(i, cm.OP_WRITE))
        await bus.write(cm.SEL, i)
        await bus.read(cm.ENTRY_KM)
        await bus.read(cm.ENTRY_V)
        await bus.read(cm.VALID)
        # VALUE 写后下一拍 CMD 用新值
        await bus.write(cm.VALUE, val ^ 0xFFFF_FFFF)
        await bus.write(cm.CMD, cm.cmd_word(i, cm.OP_WRITE))
        await bus.write(cm.LOOKUP, key)
        await bus.read(cm.RESULT)
        await bus.write(cm.KEY_MASK, (cm.M32 << 32) | (key ^ 1))
        await bus.write(cm.CMD, cm.cmd_word(i, cm.OP_WRITE))
        await bus.write(cm.LOOKUP, key ^ 1)
        await bus.read(cm.RESULT)
        await bus.read(cm.LOOKUP)
    # 失效紧跟查找：唯一命中的项失效后，下一拍的查找全不命中
    await bus.write(cm.KEY_MASK, (cm.M32 << 32) | 0x7E57)
    for i in range(16):
        await bus.write(cm.CMD, cm.cmd_word(i, cm.OP_INV))
    await bus.write(cm.CMD, cm.cmd_word(11, cm.OP_WRITE))
    await bus.write(cm.CMD, cm.cmd_word(11, cm.OP_INV))
    await bus.write(cm.LOOKUP, 0x7E57)
    bus.ctx = "only entry invalidated the cycle before the lookup"
    await bus.expect_read(cm.RESULT, 0)
    await finish(bus)


@cocotb.test()
async def test_edge__nop_opcode(dut):
    """CMD 的空操作码 00、11（其余位随机）不改表、不计数；对只读寄存器的写不改状态、不计数。"""
    bus = await start(dut)
    rng = random.Random(9)
    for i in range(0, 16, 3):
        await wr_entry(bus, i, rng.getrandbits(32), rng.getrandbits(32), rng.getrandbits(32))
    await bus.write(cm.KEY_MASK, rng.getrandbits(64))
    await bus.write(cm.VALUE, rng.getrandbits(32))
    snap = [list(e) for e in bus.m.entries]
    for t in range(300):
        op = rng.choice([cm.OP_NOP0, cm.OP_NOP3])
        i = rng.randrange(16)
        bus.ctx = f"nop CMD #{t} opcode {op} entry {i}"
        await bus.write(cm.CMD, cm.cmd_word(i, op, rng.getrandbits(64)))
        if t % 10 == 0:
            await bus.read(cm.VALID)
            await bus.read_entry(i)
            await bus.read_counters()
    for a in (cm.ID, cm.RESULT, cm.VALID, cm.ENTRY_KM, cm.ENTRY_V, cm.WR_COUNT, cm.INV_COUNT, cm.LOOKUP_COUNT):
        bus.ctx = f"write to read-only {cm.reg_name(a)}"
        await bus.write(a, rng.getrandbits(64))
        await bus.write(a, cm.M64)
        await bus.read_all_regs()
    assert bus.m.entries == snap, "bench self-check"
    bus.ctx = "after nops and read-only writes"
    await bus.expect_read(cm.WR_COUNT, 6)
    await bus.expect_read(cm.INV_COUNT, 0)
    await bus.expect_read(cm.LOOKUP_COUNT, 0)
    for i in range(16):
        await bus.read_entry(i)
    await bus.read(cm.VALID)
    await finish(bus)


@cocotb.test()
async def test_edge__counters(dut):
    """三个计数器每类操作恰好 +1：每次操作后读三个计数器，与模型比；空操作码和其他写不计。"""
    bus = await start(dut)
    rng = random.Random(10)
    st = cm.OpStream(rng)
    for n in range(600):
        op = st.next()
        w0, i0, l0 = bus.m.wr, bus.m.inv, bus.m.lk
        bus.ctx = f"op {n} {op['kind']}"
        for a, d in op["writes"]:
            await bus.write(a, d)
        await bus.read_counters()
        dw, di, dl = bus.m.wr - w0, bus.m.inv - i0, bus.m.lk - l0
        want = {"wr": (1, 0, 0), "inv": (0, 1, 0), "lk": (0, 0, 1)}[op["kind"]]
        assert (dw, di, dl) == want, "bench self-check"
        if n % 7 == 0:
            await bus.write(cm.SEL, rng.getrandbits(64))
            await bus.write(cm.CMD, cm.cmd_word(rng.randrange(16), rng.choice([0, 3]), rng.getrandbits(64)))
            await bus.read_counters()
    await bus.expect_read(cm.WR_COUNT + 0, bus.m.wr)
    assert bus.m.wr > 100 and bus.m.inv > 50 and bus.m.lk > 250
    await finish(bus)


@cocotb.test()
async def test_edge__undefined_addr(dut):
    """未定义地址读出 0（全部 262,144 个下标连读一遍）；写未定义地址（包括与已定义下标只差高位的别名）不改任何状态。"""
    bus = await start(dut)
    rng = random.Random(11)
    for i in range(16):
        await wr_entry(bus, i, rng.getrandbits(32), rng.getrandbits(32), rng.getrandbits(32))
    await bus.write(cm.KEY_MASK, rng.getrandbits(64))
    await bus.write(cm.VALUE, rng.getrandbits(32))
    await bus.write(cm.SEL, 9)
    await bus.write(cm.LOOKUP, bus.m.entries[9][1])
    # 别名写：下标 0..12 加上任一高位
    for a in range(cm.NREG):
        for b in range(4, 18):
            alias = a | (1 << b)
            bus.ctx = f"write to alias {alias:#x} of {cm.reg_name(a)}"
            d = cm.cmd_word(rng.randrange(16), rng.choice([1, 2]), rng.getrandbits(64)) if a == cm.CMD else rng.getrandbits(64)
            await bus.write(alias, d)
    for a in list(range(13, 64)) + [0x3FFFF, 0x20000, 0x10003, 0x2FFFF]:
        bus.ctx = f"write to undefined {a:#x}"
        await bus.write(a, cm.cmd_word(rng.randrange(16), rng.choice([1, 2]), rng.getrandbits(64)))
    bus.ctx = "state after alias writes"
    await bus.read_all_regs()
    await bus.expect_read(cm.WR_COUNT, 16)
    await bus.expect_read(cm.LOOKUP_COUNT, 1)
    for i in range(16):
        await bus.read_entry(i)
    bus.ctx = "full address sweep, back-to-back reads"
    for a in range(1 << 18):
        await bus.read(a)
    await finish(bus)
