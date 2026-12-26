"""BUS：softreg 寄存器总线协议，逐拍检查（spec/architecture.md §1、§2）。

台架（cam_bench.Bus）每拍检查：rst_n 为低的拍 reg_rvalid 为低；每个读在 16 拍内恰好得到一个 rvalid、按发出顺序、
读数等于该沿之前的模型状态；没有未应答的读时不出现 rvalid。这里的用例再加：读延迟固定、背靠背读得到连续的 rvalid、
读写同拍、LOOKUP 写后下一拍读 RESULT、复位与在途读、未定义位、长时间随机流量。
"""
import random

import cocotb

import cam_model as cm
from cam_bench import Bus

TOP = "cam16"


async def start(dut):
    bus = Bus(dut)
    bus.record_rvalid = True
    await bus.start()
    return bus


async def finish(bus):
    await bus.drain()
    assert bus.reads_checked + bus.reads_dropped == bus.reads_issued, (
        f"{bus.reads_issued} reads issued, {bus.reads_checked} checked, {bus.reads_dropped} dropped by a reset")
    bus.dut._log.info(f"reads issued {bus.reads_issued}, checked {bus.reads_checked}, dropped by reset {bus.reads_dropped}")
    assert len(bus.lats) == 1, f"read latency not fixed: saw latencies {sorted(bus.lats)} (spec §2.1: one constant READ_LAT)"
    lat = next(iter(bus.lats))
    assert 1 <= lat <= 16, f"read latency {lat}, contract: within 16 cycles"
    return lat


async def fill_table(bus, rng):
    for i in range(16):
        await bus.write(cm.KEY_MASK, rng.getrandbits(64))
        await bus.write(cm.VALUE, rng.getrandbits(32))
        await bus.write(cm.CMD, cm.cmd_word(i, cm.OP_WRITE))


@cocotb.test()
async def test_bus__single_reads(dut):
    """孤立的读：每个寄存器读一次，之后空 20 拍；每个读恰好一个 rvalid，延迟固定且 ≤ 16；写之后的空闲拍没有 rvalid。"""
    bus = await start(dut)
    rng = random.Random(21)
    await fill_table(bus, rng)
    await bus.write(cm.LOOKUP, bus.m.entries[2][1])
    await bus.idle(40)
    for rep in range(3):
        for a in list(range(cm.NREG)) + [13, 0x3FFFF]:
            n0 = len(bus.rvalid_cycles)
            t = bus.cyc
            bus.ctx = f"isolated read of {cm.reg_name(a)}"
            await bus.read(a)
            await bus.idle(20)
            got = bus.rvalid_cycles[n0:]
            assert len(got) == 1, f"read of {cm.reg_name(a)} at cycle {t}: rvalid in cycles {got}, want exactly one"
        await bus.write(cm.SEL, rep + 3)
    lat = await finish(bus)
    dut._log.info(f"read latency {lat} cycles")


@cocotb.test()
async def test_bus__back_to_back(dut):
    """连续 k 拍的读（k = 1..24，地址各异）得到连续 k 拍的 rvalid，按发出顺序；之前和之后都没有多余的 rvalid。"""
    bus = await start(dut)
    rng = random.Random(22)
    await fill_table(bus, rng)
    await bus.idle(5)
    for k in list(range(1, 25)) + [64, 200]:
        n0 = len(bus.rvalid_cycles)
        t0 = bus.cyc
        bus.ctx = f"burst of {k} back-to-back reads from cycle {t0}"
        for j in range(k):
            await bus.read(rng.choice([1, 2, 4, 5, 6, 7, 8, 9, 10, 0, 13, 300]))
        await bus.idle(20)
        got = bus.rvalid_cycles[n0:]
        assert len(got) == k, f"{k} reads from cycle {t0}: {len(got)} rvalid pulses (cycles {got[:30]})"
        assert got == list(range(got[0], got[0] + k)), (
            f"{k} back-to-back reads from cycle {t0}: rvalid not in {k} consecutive cycles: {got[:30]}")
        assert len(bus.lats) == 1 and got[0] - t0 == next(iter(bus.lats)), (
            f"{k} reads from cycle {t0}: first rvalid {got[0] - t0} cycles later; latencies seen {sorted(bus.lats)}")
        # 读之间夹写：每拍一个访问
        if k % 3 == 0:
            await bus.write(cm.SEL, rng.randrange(16))
    # 交替的读和写、读和写同拍混在一起
    for t in range(2000):
        r = rng.random()
        a = rng.randrange(cm.NREG)
        if r < 0.6:
            await bus.read(a)
        elif r < 0.8:
            await bus.write(rng.choice([1, 2, 4, 7]), rng.getrandbits(64))
        else:
            await bus.rw(rng.choice([1, 2, 4, 7, 5, 8]), rng.getrandbits(64))
    await finish(bus)


@cocotb.test()
async def test_bus__rw_same_cycle(dut):
    """同一拍 reg_read 和 reg_write 都为高：读返回该沿之前的值，写在该沿生效（下一拍读到新值）；LOOKUP 同拍读写时查找照样执行。"""
    bus = await start(dut)
    rng = random.Random(23)
    await fill_table(bus, rng)
    for t in range(300):
        for a in (cm.KEY_MASK, cm.VALUE, cm.SEL, cm.LOOKUP):
            old = bus.m.read(a)
            d = rng.getrandbits(64)
            if a == cm.LOOKUP and t % 2:
                d = bus.m.entries[rng.randrange(16)][1] | (rng.getrandbits(32) << 32)
            bus.ctx = f"iter {t}: read+write {cm.reg_name(a)} same cycle (old {old:#x}, new data {d:#x})"
            await bus.rw(a, d)
            await bus.read(a)
            if a == cm.LOOKUP:
                await bus.read(cm.RESULT)
                await bus.read(cm.LOOKUP_COUNT)
            if a == cm.SEL:
                await bus.read(cm.ENTRY_KM)
        # 读写同拍写 CMD：读出 0，写入生效
        i = rng.randrange(16)
        bus.ctx = f"iter {t}: read+write CMD same cycle"
        await bus.write(cm.KEY_MASK, rng.getrandbits(64))
        await bus.rw(cm.CMD, cm.cmd_word(i, rng.choice([1, 2]), rng.getrandbits(64)))
        await bus.read(cm.VALID)
        await bus.read_counters()
        # 只读寄存器同拍读写：写被忽略
        a = rng.choice([cm.ID, cm.RESULT, cm.VALID, cm.ENTRY_KM, cm.ENTRY_V, cm.WR_COUNT, cm.INV_COUNT, cm.LOOKUP_COUNT])
        bus.ctx = f"iter {t}: read+write read-only {cm.reg_name(a)}"
        await bus.rw(a, rng.getrandbits(64))
        await bus.read(a)
    await finish(bus)


@cocotb.test()
async def test_bus__lookup_then_result(dut):
    """第 N 拍写 LOOKUP，第 N+1 拍发出的 RESULT 读就是这次查找的结果（命中、多项命中、全不命中混合，3,000 次）；
    LOOKUP_COUNT 在同一沿 +1。"""
    bus = await start(dut)
    rng = random.Random(24)
    st = cm.OpStream(rng, w_multi=0.3, w_miss=0.3, w_hit=0.3)
    for i in range(16):
        op = st.op_write(i)
        for a, d in op["writes"]:
            await bus.write(a, d)
    nl = 0
    changed = 0
    while nl < 3000:
        op = st.next()
        for a, d in op["writes"]:
            prev = bus.m.result
            await bus.write(a, d)
        if op["kind"] == "lk":
            nl += 1
            changed += bus.m.result != prev
            bus.ctx = f"lookup #{nl} key {op['key']:#010x}: RESULT read the cycle after the LOOKUP write"
            await bus.read(cm.RESULT)
            if nl % 3 == 0:
                await bus.read(cm.LOOKUP_COUNT)
    assert changed > 2000, f"only {changed} lookups changed RESULT"
    await finish(bus)


@cocotb.test()
async def test_bus__reset_gating(dut):
    """复位：rst_n 为低的每一拍（含复位沿）rvalid 为低；复位前一拍发出的读、复位期间发出的读都不应答，之后也不补发；
    复位期间的写被忽略；复位之后读到复位值。"""
    bus = await start(dut)
    rng = random.Random(25)
    for t in range(200):
        if t % 20 == 0:
            await fill_table(bus, rng)
        await bus.write(cm.LOOKUP, rng.getrandbits(32))
        # 连读，在第 j 拍拉低 rst_n 若干拍
        j = rng.randint(0, 6)
        for _ in range(j):
            await bus.read(rng.randrange(cm.NREG))
        bus.ctx = f"iter {t}: reset after {j} back-to-back reads"
        n = rng.choice([1, 1, 1, 2, 3, 5])
        for c in range(n):
            # 复位期间也发读和写：都应忽略
            r = rng.random()
            if r < 0.4:
                await bus.step(rd=1, addr=rng.randrange(cm.NREG), rst_n=0)
            elif r < 0.8:
                await bus.step(wr=1, addr=rng.choice([1, 2, 3, 4, 7]),
                               wdata=cm.cmd_word(rng.randrange(16), 1, rng.getrandbits(64)), rst_n=0)
            else:
                await bus.step(rd=1, wr=1, addr=rng.choice([1, 2, 4, 7]), wdata=rng.getrandbits(64), rst_n=0)
        bus.ctx = f"iter {t}: right after a {n}-cycle reset"
        await bus.read_all_regs()
        if t % 10 == 0:
            for i in range(16):
                await bus.read_entry(i)
        await bus.idle(rng.randint(0, 20))
    # 读在复位沿的前一拍发出：它的应答拍正是复位沿，必须被门控掉
    for t in range(50):
        await bus.write(cm.KEY_MASK, rng.getrandbits(64) | 1)
        bus.ctx = f"read the cycle before a 1-cycle reset, #{t}"
        await bus.read(cm.KEY_MASK)
        await bus.reset(1)
        await bus.idle(20)
        await bus.read(cm.KEY_MASK)
        await bus.read(cm.ID)
    await bus.drain()
    # 覆盖自查：确实有在途的读被复位丢弃（之后再出现 rvalid 台架会报“no read is outstanding”）
    assert bus.reads_dropped >= 100, f"only {bus.reads_dropped} in-flight reads met a reset"
    await finish(bus)


@cocotb.test()
async def test_bus__undefined_bits(dut):
    """未定义位：写全 1 和随机值，读回时被忽略的位为 0（VALUE[63:32]、LOOKUP[63:32]、SEL[63:4]、CMD 读 0、RESULT/VALID/ENTRY_V/计数器的高位）；
    KEY_MASK 64 位全部有效。"""
    bus = await start(dut)
    rng = random.Random(26)
    for t in range(200):
        d = cm.M64 if t % 2 == 0 else rng.getrandbits(64)
        bus.ctx = f"iter {t}: write {d:#x} to every writable register"
        for a in (cm.KEY_MASK, cm.VALUE, cm.LOOKUP, cm.SEL):
            await bus.write(a, d)
        i = rng.randrange(16)
        await bus.write(cm.CMD, cm.cmd_word(i, rng.choice([1, 1, 2]), d))
        await bus.write(cm.SEL, i | (d & ~0xF & cm.M64))
        for a in range(cm.NREG):
            await bus.read(a)
        await bus.write(cm.LOOKUP, d)
        await bus.read(cm.RESULT)
        await bus.read(cm.LOOKUP)
    await bus.expect_read(cm.KEY_MASK, bus.m.km)
    assert bus.m.km >> 32 and bus.m.km & cm.M32
    await finish(bus)


@cocotb.test()
async def test_bus__random_traffic(dut):
    """长时间随机流量（60,000 拍）：任意地址的读、写、同拍读写、空闲和偶尔的复位，台架逐拍核对。"""
    bus = await start(dut)
    rng = random.Random(27)
    addrs = list(range(cm.NREG)) + [13, 14, 15, 16, 0x1000, 0x3FFFF, 0x20005]
    wr_addrs = [1, 1, 2, 3, 3, 3, 3, 4, 4, 4, 7, 7, 5, 0, 13, 0x20003]
    for t in range(60000):
        r = rng.random()
        bus.ctx = f"random traffic cycle index {t}"
        if r < 0.0005:
            await bus.reset(rng.randint(1, 3))
            continue
        if r < 0.30:
            await bus.idle()
        elif r < 0.65:
            await bus.read(rng.choice(addrs))
        else:
            a = rng.choice(wr_addrs)
            if a == 3:
                d = cm.cmd_word(rng.randrange(16), rng.choice([1, 1, 2, 0, 3]), rng.getrandbits(64))
            elif a == 1 and rng.random() < 0.5:
                d = (rng.choice([0, cm.M32, 0xFFFF0000, 0xFF]) << 32) | rng.choice([0, 0x1234, rng.getrandbits(32)])
            elif a == 4:
                d = rng.choice([0, 0x1234, 0x12340000, rng.getrandbits(32)]) | (rng.getrandbits(32) << 32)
            else:
                d = rng.getrandbits(64)
            if rng.random() < 0.1:
                await bus.rw(a, d)
            else:
                await bus.write(a, d)
    await finish(bus)
