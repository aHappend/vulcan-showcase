"""DONE（spec 第 4 节逐拍）以及合同检查注记里端口可见的寄存器约定。

test_done：
  - 每个输入各做三次相同的转换，分别在沿 t+1..t+50 每拍读 STATUS、RESULT、DONE_COUNT/ERR_COUNT：
    t+1..t+40 读到 DONE=0 BUSY=1 ERR=0、RESULT=0，t+41 起 DONE=1 且 RESULT/ERR 为本次结果；
  - 完成之后隔几百拍反复读（其间写只读和未定义索引），DONE 和结果保持到下一次启动；
  - 转换中再次启动（k' = 1、2、20、39，同方向和换方向，错误/合法交替）：前一次结果从不出现、
    DONE_COUNT 只加 1、START_COUNT 加 2、时序从 t' 重新算；另一个输入寄存器保持原值；
  - 转换中写只读/未定义索引不影响转换。
其他测试（不以要求命名）：test_regmap_reset（复位值、ID、读延迟 1、转换中途复位）、
test_regmap_undefined（9..0x3FFFF 全部读 0，写未定义/只读索引无作用）、
test_regmap_highbits（写入忽略高位、读出高位为 0）、test_err_clear（ERR 在下一次启动时清 0）。
"""

import random

import cocotb

from bcd_ref import (R_ID, R_BIN_IN, R_BCD_IN, R_STATUS, R_RESULT, R_START_COUNT, R_DONE_COUNT,
                     R_ERR_COUNT, R_LAST_IN, ID_VALUE, reg_name, encode_bcd, MASK64)
from bcd_bus import Bus, convert, check_counters, fmt_status

TOP = "bcd_conv"
METRICS = {}

ALL_DEFINED = [R_ID, R_BIN_IN, R_BCD_IN, R_STATUS, R_RESULT, R_START_COUNT, R_DONE_COUNT, R_ERR_COUNT, R_LAST_IN]
READ_ONLY = [R_ID, R_STATUS, R_RESULT, R_START_COUNT, R_DONE_COUNT, R_ERR_COUNT, R_LAST_IN]

DONE_INPUTS = [
    (R_BIN_IN, 4294967295, "BIN2BCD 4294967295"),
    (R_BIN_IN, 123456789 | (0xA5A5 << 40), "BIN2BCD 123456789 (high bits set)"),
    (R_BCD_IN, 0x4294967295, "BCD2BIN 4294967295"),
    (R_BCD_IN, 0x0000000987, "BCD2BIN 987"),
    (R_BCD_IN, 0x00000000A0, "BCD2BIN illegal digit (ERR)"),
    (R_BCD_IN, 0x4294967296, "BCD2BIN overflow (ERR)"),
    (R_BIN_IN, 7, "BIN2BCD 7"),
]


async def every_edge(bus, waddr, wdata, raddrs, kmax, desc):
    """沿 t 写入；沿 t+1..t+kmax 每拍读一个寄存器（raddrs 轮流）。返回 {k: (addr, got)}。"""
    bus.record = []
    await bus.write(waddr, wdata, desc)
    for k in range(1, kmax + 1):
        a = raddrs[(k - 1) % len(raddrs)]
        await bus.read(a, lambda k=k, a=a: f"{desc}: {reg_name(a)} read at t+{k} (start write at t, L=40)")
    await bus.drain(desc)
    t0 = bus.record[0][1] - 1
    out = {issue - t0: (a, got) for (_, issue, a, got) in bus.record}
    bus.record = None
    return out


@cocotb.test()
async def test_done(dut):
    bus = Bus(dut)
    await bus.start()
    rng = random.Random(0xD0E)

    for waddr, wdata, desc in DONE_INPUTS:
        # STATUS 每拍
        seen = await every_edge(bus, waddr, wdata, [R_STATUS], 50, desc)
        first_done = min(k for k, (a, v) in seen.items() if v & 1)
        assert first_done == 41, f"{desc}: DONE first read 1 at t+{first_done}, want t+41 (L=40)"
        for k in range(1, 41):
            v = seen[k][1]
            assert (v & 0x7) == 0x2, f"{desc}: STATUS at t+{k} = {fmt_status(v)}, want DONE=0 BUSY=1 ERR=0"
        # 保持：几百拍后、其间写只读和未定义索引，再读
        for rep in range(4):
            await bus.idle(rng.randint(50, 300))
            a = rng.choice(READ_ONLY + [9, 0x3FFFF, rng.randint(9, 0x3FFFF)])
            await bus.write(a, rng.getrandbits(64), lambda a=a: f"{desc}: write to read-only/undefined {a:#x} after done")
            for r in (R_STATUS, R_RESULT, R_DONE_COUNT, R_START_COUNT):
                await bus.read(r, lambda r=r, rep=rep: f"{desc}: hold check {rep}: {reg_name(r)} after done, before next start")
        await bus.drain()
        # RESULT 每拍（同一输入再做一次：沿 t 清 0，t+41 才出现）
        seen = await every_edge(bus, waddr, wdata, [R_RESULT], 50, desc + " (RESULT every edge)")
        # 计数器每拍
        await every_edge(bus, waddr, wdata, [R_DONE_COUNT, R_ERR_COUNT, R_START_COUNT, R_LAST_IN], 50,
                         desc + " (counters every edge)")

    # 转换中再次启动
    restarts = [
        (R_BIN_IN, 4294967295, R_BIN_IN, 1, 1),
        (R_BIN_IN, 1000000000, R_BCD_IN, 0x55, 2),
        (R_BCD_IN, 0xF000000000, R_BIN_IN, 99999, 20),      # 被作废的是错误转换：ERR_COUNT 不加
        (R_BCD_IN, 0x0000012345, R_BCD_IN, 0x9999999999, 39),  # 新的是错误转换
        (R_BCD_IN, 0x4294967295, R_BIN_IN, 0, 39),
        (R_BIN_IN, 31, R_BCD_IN, 0x0000000031, 10),
    ]
    for a1, d1, a2, d2, kk in restarts:
        desc = f"restart: {reg_name(a1)}={d1:#x} at t, {reg_name(a2)}={d2:#x} at t+{kk}"
        sc0, dc0 = bus.m.start_count, bus.m.done_count
        bus.record = []
        await bus.write(a1, d1, desc)
        for k in range(1, kk + 45 + 1):
            if k == kk:
                await bus.write(a2, d2, desc)
            else:
                a = (R_STATUS, R_RESULT)[k % 2]
                await bus.read(a, lambda k=k, a=a: f"{desc}: {reg_name(a)} at t+{k} (new start at t+{kk}, "
                                                   f"done expected first at t+{kk + 41})")
        await bus.drain()
        bus.record = None
        for r in (R_START_COUNT, R_DONE_COUNT, R_ERR_COUNT, R_LAST_IN, R_BIN_IN, R_BCD_IN):
            await bus.read(r, lambda r=r: f"{desc}: {reg_name(r)} after the restarted conversion")
        await bus.drain()
        assert bus.m.start_count == sc0 + 2 and bus.m.done_count == dc0 + 1

    # 转换中写只读/未定义索引不影响转换
    desc = "writes to read-only/undefined indexes during a conversion"
    await bus.write(R_BIN_IN, 2023122519, desc)
    for k in range(1, 46):
        if k % 2 == 1:
            a = rng.choice(READ_ONLY + [9, 0x10, 0x3FFFF])
            await bus.write(a, MASK64, lambda a=a, k=k: f"{desc}: write {reg_name(a)} at t+{k}")
        else:
            await bus.read(R_STATUS, lambda k=k: f"{desc}: STATUS at t+{k}")
    for r in (R_STATUS, R_RESULT, R_START_COUNT, R_DONE_COUNT):
        await bus.read(r, lambda r=r: f"{desc}: {reg_name(r)} at the end")
    await bus.drain()
    dut._log.info(f"test_done: {bus.reads_checked} reads checked, latencies {sorted(bus.latencies)}")


@cocotb.test()
async def test_regmap_reset(dut):
    """复位值（spec 第 3 节）、ID 常数、读延迟恰好 1 拍、转换中途和完成后复位都回到复位值。"""
    bus = Bus(dut)
    await bus.start()

    async def read_all(when):
        for r in ALL_DEFINED + [9, 0x3FFFF]:
            await bus.read(r, lambda r=r: f"{when}: {reg_name(r)} (reset value: ID {ID_VALUE:#x}, others 0)")
        await bus.drain()

    await read_all("right after reset")
    # 做一次 BCD 出错的转换和一次正常的，使状态非零
    await convert(bus, R_BCD_IN, 0xB000000000, "before reset 1: BCD_ERR")
    await convert(bus, R_BIN_IN, 4294967295, "before reset 1: BIN2BCD")
    await check_counters(bus, "before reset 1: counters")
    await bus.reset(4)
    await read_all("after reset 1 (state was DONE, counters 2/2/1)")
    # 转换中途复位
    await bus.write(R_BCD_IN, 0x1234567890 | (0xFF << 40), "before reset 2")
    await bus.idle(15)
    await bus.reset(3)
    await read_all("after reset 2 (in the middle of a conversion)")
    await bus.idle(60)
    await read_all("60 cycles after reset 2: the aborted conversion must never complete")
    # 读延迟：spec 第 2 节恰好 1 拍
    assert bus.latencies == {1}, f"read latency seen {sorted(bus.latencies)} cycles, want exactly 1 (spec section 2)"
    # 背靠背读每拍一个
    for i in range(200):
        await bus.read(ALL_DEFINED[i % 9], "back-to-back reads")
    await bus.drain()
    assert bus.latencies == {1}, f"read latency seen {sorted(bus.latencies)} cycles, want exactly 1"


@cocotb.test()
async def test_regmap_undefined(dut):
    """未定义索引 9..0x3FFFF 全部读 0（每 4096 个夹一次定义寄存器的读）；写未定义和只读索引无作用。"""
    bus = Bus(dut)
    await bus.start()
    rng = random.Random(0x0DEF)
    await convert(bus, R_BIN_IN, 0xFFFFFFFF, "setup BIN2BCD")
    await convert(bus, R_BCD_IN, 0x0123456789, "setup BCD2BIN")
    # 写未定义索引：含 1、2 加上高位的别名，以及随机索引
    targets = []
    for base in (R_BIN_IN, R_BCD_IN, R_STATUS):
        for k in range(4, 18):
            targets.append(base | (1 << k))
    targets += [9, 10, 15, 16, 0x3FFFF, 0x3FFFE, 0x20001, 0x20002] + [rng.randint(9, 0x3FFFF) for _ in range(300)]
    targets += READ_ONLY * 4
    for i, a in enumerate(targets):
        await bus.write(a, rng.getrandbits(64), lambda a=a: f"write to undefined/read-only index {a:#x} (must do nothing)")
        if i % 8 == 7:
            for r in (R_STATUS, R_START_COUNT, R_BIN_IN, R_BCD_IN, R_RESULT, R_LAST_IN):
                await bus.read(r, lambda r=r, a=a: f"after writes to undefined/read-only up to {a:#x}: {reg_name(r)}")
    await bus.drain()
    await check_counters(bus, "after undefined writes: START_COUNT must still be 2")
    # 读遍 9..0x3FFFF
    for a in range(9, 0x40000):
        await bus.read(a, "undefined index sweep (want 0)")
        if a % 4096 == 0:
            await bus.read(R_ID, "ID during the undefined sweep")
            await bus.read(R_LAST_IN, "LAST_IN during the undefined sweep")
    await bus.drain()


@cocotb.test()
async def test_regmap_highbits(dut):
    """写入忽略高位（BIN_IN [63:32]、BCD_IN [63:40]），读回输入、RESULT、LAST_IN 高位为 0。"""
    bus = Bus(dut)
    await bus.start()
    rng = random.Random(0x41B)
    cases = [
        (R_BIN_IN, MASK64), (R_BIN_IN, 0xFFFFFFFF_00000000), (R_BIN_IN, 0x80000000_00000001),
        (R_BIN_IN, 0xDEADBEEF_0000000A),
        (R_BCD_IN, 0xFFFFFF00_00000000), (R_BCD_IN, 0xFFFFFF42_94967295), (R_BCD_IN, 0x80000099_99999999),
        (R_BCD_IN, 0x00000100_00000009), (R_BCD_IN, MASK64),
    ]
    for _ in range(40):
        a = rng.choice((R_BIN_IN, R_BCD_IN))
        lo = rng.getrandbits(32) if a == R_BIN_IN else encode_bcd(rng.randint(0, 4294967295))
        cases.append((a, lo | (rng.getrandbits(64) & (0xFFFFFFFF_00000000 if a == R_BIN_IN else 0xFFFFFF00_00000000))))
    for a, d in cases:
        desc = f"high bits: write {reg_name(a)} = {d:#018x}"
        await convert(bus, a, d, desc)
        for r in (R_BIN_IN, R_BCD_IN):
            await bus.read(r, lambda r=r: f"{desc}: {reg_name(r)} readback (high bits must read 0)")
    await bus.drain()


@cocotb.test()
async def test_err_clear(dut):
    """ERR 在下一次启动的沿清 0：出错后的 BIN2BCD / 合法 BCD2BIN 在 t+1 起读 ERR=0；ERR_COUNT 只为出错的转换加 1。"""
    bus = Bus(dut)
    await bus.start()
    pairs = [
        (0x00000000F0, R_BIN_IN, 0), (0x9999999999, R_BIN_IN, 4294967295), (0x4294967296, R_BCD_IN, 0x4294967295),
        (0xA000000000, R_BCD_IN, 0), (0x000000000B, R_BIN_IN, 10),
    ]
    for bad, a2, d2 in pairs:
        await convert(bus, R_BCD_IN, bad, f"err_clear: error BCD {bad:#012x}")
        desc = f"err_clear: {reg_name(a2)}={d2:#x} after error BCD {bad:#012x}"
        await every_edge(bus, a2, d2, [R_STATUS], 45, desc)
        await check_counters(bus, desc + ": counters")
