"""BUS：每次读都在 1023 拍内恰好给出一个 reg_rvalid 脉冲；未定义地址读出 0，写未定义地址不改变任何状态，
读不改变任何组的状态。

台架对每拍检查：rvalid 按序配给最早的未应答读，多余的 rvalid、1023 拍不应答都失败，每次读与模型比对。
- test_bus__read_sweep：先把 64 组弄成非零且各不相同的状态、SEL / ACCESS / 计数器非零，再背靠背读遍
  2^18 个地址（未定义的读 0；高位别名如 0x10040 不得读出 REPL[0]），再以随机间隔读一遍已定义地址。
- test_bus__write_undefined：对全部未定义地址各写一次随机数据（背靠背），再对全部 RO 地址各写 4 次，
  其间每 4096 次写全量读回一次；状态、SEL、ACCESS、两个计数器都不得改变。
- test_bus__reads_no_side_effect：快照 → 2 万次随机读（含背靠背、各种间隔，覆盖所有已定义地址）→ 快照，
  两次快照逐位相同；然后一次访问，确认读回的确变了。
- test_bus：rvalid 恰好一个：随机间隔（0..1100 拍）的读，计数 rvalid 次数等于读次数，记录最大应答延迟。
"""

import random

import cocotb

from plru_bench import TIMEOUT, Bus
from plru_model import (A_ACCESS, A_ACCESS_COUNT, A_CLEAR, A_CLEAR_COUNT, A_ID, A_REPL0, A_REPL_SEL, A_SEL, A_STATE0,
                        A_STATE_SEL, ADDR_BITS, DEFINED, NSETS, RO_ADDRS, access_wdata, victim)

METRICS = {}

DEF_SORTED = sorted(DEFINED)
FULL = ([A_STATE0 + s for s in range(NSETS)] + [A_REPL0 + s for s in range(NSETS)]
        + [A_ID, A_ACCESS, A_SEL, A_REPL_SEL, A_STATE_SEL, A_CLEAR, A_ACCESS_COUNT, A_CLEAR_COUNT])


async def make_rich(bus, r):
    """64 组非零、尽量各不相同（≥ 40 种），victim 也不全为 0；SEL、ACCESS、计数器非零。"""
    await bus.write(A_CLEAR, r.getrandbits(64))
    for _ in range(40):
        for s in range(NSETS):
            if bus.m.state[s] == 0 or r.random() < 0.3:
                await bus.write(A_ACCESS, access_wdata(s, r.randrange(8), r.getrandbits(64)))
        st = bus.m.state
        if all(st) and len(set(st)) >= 40 and len({victim(x) for x in st}) == 8:
            break
    await bus.write(A_SEL, r.randrange(1, NSETS) | (r.getrandbits(58) << 6))
    await bus.write(A_ACCESS, access_wdata(r.randrange(1, NSETS), r.randrange(1, 8)))
    vals = await bus.read_many(FULL)
    assert sum(1 for v in vals[:NSETS] if v) == NSETS, "基准：64 组 STATE 应全部非零（从设计读出）"
    return vals


@cocotb.test()
async def test_bus__read_sweep(dut):
    r = random.Random(0xB05_0001)
    bus = Bus(dut)
    await bus.start()
    await make_rich(bus, r)
    for a in range(1 << ADDR_BITS):
        await bus.step(rd=a)
    await bus.drain()
    for a in DEF_SORTED:
        await bus.step(rd=a)
        await bus.idle(r.choice((0, 0, 1, 2, 3, 7, 30)))
    await bus.drain()
    assert bus.rvalids == bus.reads_issued, f"读 {bus.reads_issued} 次，rvalid {bus.rvalids} 次"
    await bus.idle(4)


@cocotb.test()
async def test_bus__write_undefined(dut):
    r = random.Random(0xB05_0002)
    bus = Bus(dut, noise_seed=0xB05_1002)
    await bus.start()
    ref = await make_rich(bus, r)
    n = 0
    for a in range(1 << ADDR_BITS):
        if a in DEFINED:
            continue
        await bus.write(a, r.getrandbits(64))
        n += 1
        if n % 4096 == 0:
            got = await bus.read_many(FULL)
            assert got == ref, f"写了 {n} 个未定义地址（最近 {a:#07x}）后，读回与之前不同"
    for _ in range(4):
        for a in RO_ADDRS:
            await bus.write(a, r.getrandbits(64))
    got = await bus.read_many(FULL)
    bad = [(FULL[i], ref[i], got[i]) for i in range(len(FULL)) if ref[i] != got[i]]
    assert not bad, f"写未定义 / RO 地址后寄存器变了（地址, 之前, 之后）: {[(hex(a), hex(x), hex(y)) for a, x, y in bad[:8]]}"
    # 写之后电路照常：访问一次，读回变化
    await bus.write(A_ACCESS, access_wdata(5, 3))
    await bus.read_many([A_STATE0 + 5, A_REPL0 + 5, A_ACCESS_COUNT, A_ACCESS])
    await bus.idle(4)


@cocotb.test()
async def test_bus__reads_no_side_effect(dut):
    r = random.Random(0xB05_0003)
    bus = Bus(dut)
    await bus.start()
    before = await make_rich(bus, r)
    pool = DEF_SORTED + [r.getrandbits(18) for _ in range(64)]
    for i in range(20_000):
        await bus.step(rd=r.choice(pool) if i % 5 else DEF_SORTED[i % len(DEF_SORTED)])
        k = r.random()
        if k > 0.6:
            await bus.idle(1 if k < 0.85 else r.randrange(2, 9))
    after = await bus.read_many(FULL)
    bad = [(FULL[i], before[i], after[i]) for i in range(len(FULL)) if before[i] != after[i]]
    assert not bad, f"2 万次读之后寄存器变了（地址, 之前, 之后）: {[(hex(a), hex(x), hex(y)) for a, x, y in bad[:8]]}"
    s = r.randrange(NSETS)
    w = (after[NSETS + s] + 1) % 8   # 不是当前替换路号的一路
    await bus.write(A_ACCESS, access_wdata(s, w))
    st = await bus.read(A_STATE0 + s)
    assert st == bus.m.state[s], f"读之后访问 set {s} way {w}：STATE 读到 {st:#x}，应为 {bus.m.state[s]:#x}"
    await bus.idle(4)


@cocotb.test()
async def test_bus(dut):
    r = random.Random(0xB05_0004)
    bus = Bus(dut, noise_seed=0xB05_1004)
    await bus.start()
    await make_rich(bus, r)
    for i in range(3000):
        a = r.choice(DEF_SORTED) if r.random() < 0.9 else r.getrandbits(18)
        await bus.step(rd=a)
        k = r.random()
        gap = 0 if k < 0.5 else 1 if k < 0.7 else r.randrange(2, 20) if k < 0.97 else r.randrange(500, 1100)
        await bus.idle(gap)
        if r.random() < 0.05:
            s = r.randrange(NSETS)
            await bus.write(A_ACCESS, access_wdata(s, r.randrange(8)))
    await bus.drain()
    await bus.idle(TIMEOUT + 8)   # 最后一次读之后 1031 拍内不得再有 rvalid
    assert bus.rvalids == bus.reads_issued, f"读 {bus.reads_issued} 次，rvalid {bus.rvalids} 次（每次读应恰好一个）"
    assert bus.lat_max <= TIMEOUT, f"最大应答延迟 {bus.lat_max} 拍 > {TIMEOUT}"
    dut._log.info(f"test_bus: 读 {bus.reads_issued} 次，应答延迟 {bus.lat_min}..{bus.lat_max} 拍")
    METRICS["read_latency_cycles"] = bus.lat_max
