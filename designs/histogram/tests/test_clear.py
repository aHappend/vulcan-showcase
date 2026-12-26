"""CLEAR：一次写清零全部 256 个桶、TOTAL、MAX_BIN；清零后重新计数；清零前采到、仍在处理中的写不计入
（含紧跟在连续写之后的清零）；STAT_CLEARS 加 1，STAT_WRITES/STAT_LAST 不变（R-8）（默认 COUNT_W=32）。

场景：清零后下一沿读；连续写 -> 下一沿 CLEAR -> 下一沿写 -> 下一沿读（清零前最后一次写与清零的距离 1..32 拍）；
清零数据为 0/全 1/随机；连续两次 CLEAR；空直方图上的 CLEAR；长段连续写后清零再连续写；CLEAR 别名写无效。
"""

import random

import cocotb

from hist_bus import Bus
from hist_model import (HistModel, self_check, BIN_BASE, REG_MAX_BIN, REG_TOTAL, REG_STAT_WRITES, REG_STAT_CLEARS,
                        REG_STAT_LAST, REG_CLEAR, M64, splat, uniform_words, skewed_words)

METRICS = {}


@cocotb.test()
async def test_clear(dut):
    self_check()
    rng = random.Random(0xC1EA)
    model = HistModel(32)
    bus = Bus(dut, model, rng)
    await bus.start()

    # 1. 写一些，CLEAR，下一沿读 TOTAL/MAX_BIN，再读状态和全部桶
    ws = skewed_words(rng, 300, s=1.0)
    await bus.burst(ws)
    await bus.dump("before the first CLEAR")
    await bus.clear(0)
    await bus.read(REG_TOTAL, "read at the edge right after CLEAR (want 0)")
    await bus.read(REG_MAX_BIN, "after CLEAR (want 0)")
    await bus.read(REG_STAT_CLEARS, "after one CLEAR (want 1)")
    await bus.read(REG_STAT_WRITES, "after CLEAR (STAT_WRITES unchanged)")
    await bus.read(REG_STAT_LAST, "after CLEAR (STAT_LAST unchanged)")
    await bus.dump("after the first CLEAR (bins all 0)")
    # 清零后重新计数
    await bus.burst(uniform_words(rng, 100))
    await bus.dump("100 samples after the first CLEAR")

    # 2. 清零边界：最后一次清零前写与 CLEAR 相距 d 拍（d=1 即连续写后紧接 CLEAR），CLEAR 后下一沿就写
    pre_b, post_b = 0xAA, 0x55
    for d in list(range(1, 33)) + [1] * 8:
        n_pre = rng.randint(1, 40)
        pre = [splat(pre_b)] * (n_pre - 1) + [(rng.getrandbits(64) & ~0xFF & M64) | pre_b]  # 最后一个字的字节 0 是 0xAA
        await bus.burst(pre)
        if d > 1:
            await bus.idle(d - 1)
        await bus.clear(rng.choice([0, M64, rng.getrandbits(64)]))
        n_post = rng.choice([1, 1, 2, 3, 5])
        post = [splat(post_b)] * n_post
        await bus.burst(post)  # 第一个 post 写在 CLEAR 的下一沿
        ctx = (f"{n_pre} b2b pre-CLEAR samples (last {d} edge(s) before CLEAR), CLEAR, "
               f"{n_post} x {splat(post_b):#018x} from the next edge")
        await bus.read(BIN_BASE + pre_b, ctx + " (pre-CLEAR bin must be 0)")
        await bus.read(BIN_BASE + post_b, ctx + f" (want {8 * n_post})")
        await bus.read(REG_TOTAL, ctx)
        await bus.read(REG_MAX_BIN, ctx)
    await bus.dump("after the CLEAR boundary sweep")
    await bus.read(REG_STAT_CLEARS, "after the boundary sweep")

    # 3. CLEAR 后下一沿就读（中间没有写），读的是刚被清掉的桶
    for rnd in range(10):
        seg = uniform_words(rng, rng.randint(1, 50))
        await bus.burst(seg)
        await bus.clear(rng.getrandbits(64))
        b = (seg[-1] >> (8 * rng.randrange(8))) & 0xFF
        await bus.read(BIN_BASE + b, f"round {rnd}: bin of the last pre-CLEAR sample read at the edge after CLEAR")
        await bus.read(REG_TOTAL, f"round {rnd}: after CLEAR")
        await bus.read(REG_MAX_BIN, f"round {rnd}: after CLEAR")
        await bus.read(REG_STAT_WRITES, f"round {rnd}: after CLEAR")

    # 4. 连续两次 CLEAR、空直方图上 CLEAR、CLEAR 后写
    await bus.clear(1)
    await bus.clear(2)
    await bus.read(REG_STAT_CLEARS, "after two back-to-back CLEARs")
    await bus.sample(0x0706050403020100)
    await bus.clear(3)
    await bus.clear(4)
    await bus.sample(splat(0xFF))
    await bus.dump("CLEAR, sample, CLEAR, CLEAR, sample")

    # 5. 写到 CLEAR 的别名/只读邻居不清零
    for a in (0x10002, 0x20002, 0x00102, 0x0000A, 0x00012, 0x3FF02):
        await bus.write(a, rng.getrandbits(64))
    await bus.dump("after writes to CLEAR aliases (must not clear)")

    # 6. 长段连续写 -> 下一沿 CLEAR -> 长段连续写 -> 下一沿读
    await bus.burst(uniform_words(rng, 3000))
    await bus.clear(rng.getrandbits(64))
    await bus.burst(skewed_words(rng, 1000, s=1.2))
    await bus.read(REG_TOTAL, "3000 b2b, CLEAR, 1000 b2b, read at the next edge")
    await bus.dump("3000 b2b, CLEAR, 1000 b2b")

    # 7. CLEAR 前最后一拍是不同字节的写、CLEAR、紧接一次写：逐个字节核对
    for rnd in range(8):
        a, b = rng.sample(range(256), 2)
        await bus.burst([splat(a)] * rng.randint(1, 30))
        await bus.clear(REG_CLEAR)
        await bus.sample(splat(b))
        await bus.read(BIN_BASE + a, f"round {rnd}: {a:#04x} written up to the edge before CLEAR")
        await bus.read(BIN_BASE + b, f"round {rnd}: {b:#04x} written at the edge after CLEAR")
        await bus.read(REG_MAX_BIN, f"round {rnd}")
        await bus.read(REG_TOTAL, f"round {rnd}")

    await bus.stats("end of test_clear")
    await bus.drain()
    METRICS["bytes_written"] = model.bytes_written
    dut._log.info(f"test_clear: {bus.writes} writes, {bus.reads} reads, {model.stat_clears} clears")
