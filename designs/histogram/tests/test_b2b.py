"""B2B：每拍一次 SAMPLE 写（无间隔、无反压），之后读回的桶、TOTAL、MAX_BIN 与参考模型完全相同；
两段连续写之间插入的读，包含这次读之前采到的每一次写（R-5：沿 k 的写对沿 k+1 的读可见）（默认 COUNT_W=32）。

场景：几千次连续写后下一沿就读；同一桶连续命中（读-改-写冒险，距离 1..8 的重复）；小集合上的高冲突流；
读夹在两段连续写之间（几百轮，随机段长，读目标包括刚写入的字节的桶）；连续写后下一沿 CLEAR，再连续写。
"""

import random

import cocotb

from hist_bus import Bus
from hist_model import (HistModel, self_check, BIN_BASE, REG_MAX_BIN, REG_TOTAL, REG_STAT_WRITES, REG_STAT_LAST,
                        splat, uniform_words, skewed_words, pack_words, single_bin_words)

METRICS = {}


@cocotb.test()
async def test_b2b(dut):
    self_check()
    rng = random.Random(0xB2B0)
    model = HistModel(32)
    bus = Bus(dut, model, rng)
    await bus.start()

    # 1. 6000 次连续均匀随机写，下一沿读 TOTAL，然后最后一个字的字节桶、MAX_BIN，再全扫
    ws = uniform_words(rng, 6000)
    await bus.burst(ws)
    await bus.read(REG_TOTAL, "read at the edge right after 6000 back-to-back samples")
    last = ws[-1]
    for j in range(8):
        await bus.read(BIN_BASE + ((last >> (8 * j)) & 0xFF), f"byte {j} of the last b2b sample {last:#018x}")
    await bus.read(REG_STAT_WRITES, "after 6000 b2b samples")
    await bus.dump("after 6000 back-to-back uniform samples")

    # 2. 3000 次连续写同一个桶（每拍都命中同一桶 +8）
    b = rng.randrange(256)
    await bus.burst(single_bin_words(3000, b))
    await bus.read(BIN_BASE + b, f"read right after 3000 b2b samples all {b:#04x}")
    await bus.read(REG_MAX_BIN, f"after 3000 b2b samples all {b:#04x}")
    await bus.read(REG_TOTAL, "after the single-bin burst")

    # 3. 冲突模式：同一桶在距离 1..8 拍反复命中；每个模式后立即读这些桶
    for period in range(1, 9):
        vals = rng.sample(range(256), period)
        seq = [splat(vals[i % period]) for i in range(64 * period)]
        await bus.burst(seq)
        for v in vals:
            await bus.read(BIN_BASE + v, f"period-{period} b2b pattern over {[hex(x) for x in vals]}")
    # 小集合上的随机字节（同一字里和相邻字里大量重复）
    pool = rng.sample(range(256), 4)
    await bus.burst(pack_words([rng.choice(pool) for _ in range(8 * 2000)]))
    for v in pool:
        await bus.read(BIN_BASE + v, f"b2b random bytes over 4 bins {[hex(x) for x in pool]}")
    await bus.read(REG_MAX_BIN, "b2b random bytes over 4 bins")
    await bus.dump("after conflict patterns")

    # 4. 读夹在两段连续写之间：400 轮，段长 1..60，读紧跟在段的最后一次写之后（下一沿）
    targets = 0
    for rnd in range(400):
        n = rng.choice([1, 1, 2, 3, rng.randint(4, 24), rng.randint(25, 60)])
        kind = rng.random()
        if kind < 0.5:
            seg = uniform_words(rng, n)
        elif kind < 0.8:
            seg = skewed_words(rng, n, s=1.3)
        else:
            seg = [splat(rng.randrange(256))] * n
        await bus.burst(seg)
        c = rng.random()
        if c < 0.5:
            addr = BIN_BASE + ((seg[-1] >> (8 * rng.randrange(8))) & 0xFF)  # 刚写入的字节的桶
        elif c < 0.65:
            addr = REG_TOTAL
        elif c < 0.8:
            addr = REG_MAX_BIN
        elif c < 0.9:
            addr = rng.choice([REG_STAT_WRITES, REG_STAT_LAST])
        else:
            addr = BIN_BASE + rng.randrange(256)
        await bus.read(addr, f"round {rnd}: read at the edge right after a {n}-sample b2b segment",
                       gap=rng.choice([0, 0, 0, 1, 2]))
        targets += 1
    await bus.dump("after 400 read-between-bursts rounds")

    # 5. 连续写 -> 下一沿 CLEAR -> 下一沿连续写 -> 下一沿读
    for rnd in range(20):
        await bus.burst(uniform_words(rng, rng.randint(1, 300)))
        await bus.clear(rng.getrandbits(64))
        seg = skewed_words(rng, rng.randint(1, 200), s=1.0)
        await bus.burst(seg)
        await bus.read(REG_TOTAL, f"round {rnd}: b2b, CLEAR, b2b, read")
        await bus.read(BIN_BASE + (seg[-1] & 0xFF), f"round {rnd}: b2b, CLEAR, b2b, read")
        await bus.read(REG_MAX_BIN, f"round {rnd}: b2b, CLEAR, b2b, read")
    await bus.dump("after b2b/CLEAR/b2b rounds")

    # 6. 再一段长的偏斜连续写，读 TOTAL 后全扫
    await bus.burst(skewed_words(rng, 4000, s=1.1))
    await bus.read(REG_TOTAL, "after 4000 b2b skewed samples")
    await bus.dump("after 4000 back-to-back skewed samples")

    await bus.drain()
    METRICS["bytes_written"] = model.bytes_written
    dut._log.info(f"test_b2b: {bus.writes} writes, {bus.reads} reads, {model.bytes_written} sample bytes")
