"""SAT：桶计满后停在 2^COUNT_W-1，不回绕；之后同一桶的字节仍计入 TOTAL；MAX_BIN 按饱和后的值、并列取最小桶号。

只在 parameters {"COUNT_W": 8} 下运行（合同 SAT 的检查）：饱和值 255，ID 低 16 位读 8。
场景：248+8 跨上限；250+8（一次写里同一字节 8 个跨过上限）；254+1、254+2、255+8；饱和后继续写；
多个桶先后饱和时 MAX_BIN 换到最小桶号；背靠背写进饱和桶；大量均匀随机流使多数桶饱和；清零后饱和桶从 0 重新计数。
"""

import random

import cocotb

from hist_bus import Bus
from hist_model import (HistModel, self_check, BIN_BASE, REG_ID, REG_MAX_BIN, REG_TOTAL, REG_STAT_WRITES, splat,
                        pack_words, uniform_words, skewed_words)

COUNT_W = 8  # 本模块只在 COUNT_W=8 下运行
SAT = (1 << COUNT_W) - 1
METRICS = {}


def mixed(parts):
    """parts: [(byte, count), ...]，合计 8 个字节。"""
    bs = []
    for b, k in parts:
        bs += [b] * k
    assert len(bs) == 8
    return pack_words(bs)[0]


@cocotb.test()
async def test_sat(dut):
    self_check()
    rng = random.Random(0x5A7)
    model = HistModel(COUNT_W)
    bus = Bus(dut, model, rng)
    await bus.start()

    await bus.read(REG_ID, "ID at COUNT_W=8 (want 0x4849535400010008)")

    # 1. 248 + 8 -> 255
    for _ in range(31):
        await bus.sample(splat(0x77))
    await bus.read(BIN_BASE + 0x77, "0x77 after 31 words of 8 (want 248)")
    await bus.sample(splat(0x77))
    await bus.read(BIN_BASE + 0x77, "0x77: 248 + 8 must stop at 255")
    await bus.read(REG_TOTAL, "TOTAL counts every byte (256)")
    for _ in range(10):
        await bus.sample(splat(0x77))
        await bus.idle(1)
    await bus.read(BIN_BASE + 0x77, "0x77 saturated, 80 more bytes (want 255, no wrap)")
    await bus.read(REG_TOTAL, "TOTAL after saturation keeps counting (336)")
    await bus.read(REG_MAX_BIN, "only 0x77 saturated")

    # 2. 250 + 8（一次写里 8 个同字节跨上限）：0x10 用每字 2 个，其余字节落在 0x20..0x22
    for i in range(125):
        await bus.sample(mixed([(0x10, 2), (0x20, 2), (0x21, 2), (0x22, 2)]))
    await bus.read(BIN_BASE + 0x10, "0x10 at 250")
    await bus.read(BIN_BASE + 0x20, "0x20 at 250")
    await bus.read(REG_MAX_BIN, "0x77=255 vs 0x10/0x20..0x22=250 (want 0x77)")
    await bus.sample(splat(0x10))
    await bus.read(BIN_BASE + 0x10, "0x10: 250 + 8 in one write must stop at 255")
    await bus.read(REG_MAX_BIN, "0x10 and 0x77 both 255 (want 0x10)")
    # 254 + 1, 254 + 2, 255 + 8
    for _ in range(2):
        await bus.sample(mixed([(0x20, 2), (0x21, 2), (0x22, 2), (0x33, 2)]))  # 0x20..0x22 -> 254
    await bus.read(BIN_BASE + 0x21, "0x21 at 254")
    await bus.sample(mixed([(0x20, 1), (0x21, 2), (0x33, 5)]))
    await bus.read(BIN_BASE + 0x20, "0x20: 254 + 1 = 255")
    await bus.read(BIN_BASE + 0x21, "0x21: 254 + 2 stops at 255")
    await bus.read(BIN_BASE + 0x22, "0x22 still 254")
    await bus.read(REG_MAX_BIN, "0x10/0x20/0x21/0x77 at 255 (want 0x10)")
    await bus.sample(splat(0x21))
    await bus.read(BIN_BASE + 0x21, "0x21: 255 + 8 stays 255")
    # 更小的桶号后来饱和 -> MAX_BIN 换过去
    await bus.burst([splat(0x05)] * 31 + [mixed([(0x05, 7), (0x06, 1)])])  # 0x05 = 255
    await bus.read(REG_MAX_BIN, "0x05 just saturated, smaller than 0x10 (want 0x05)")
    await bus.read(BIN_BASE + 0x05, "0x05 at 255")
    await bus.burst([splat(0x00)] * 31 + [mixed([(0x00, 6), (0x06, 2)])])  # 0x00 = 254
    await bus.read(REG_MAX_BIN, "0x00 at 254 is below 255 (want 0x05)")
    await bus.sample(mixed([(0x00, 1), (0x06, 7)]))
    await bus.read(REG_MAX_BIN, "0x00 saturates (want 0x00)")
    await bus.dump("after directed saturation")

    # 3. 背靠背写进同一个桶，跨过上限（流水线冒险 + 饱和）
    for b in (0xC0, 0xFF, 0x01):
        await bus.burst([splat(b)] * 100)
        await bus.read(BIN_BASE + b, f"100 b2b words of {b:#04x}: read at the next edge (want 255)")
    await bus.read(REG_TOTAL, "after b2b saturation")
    await bus.read(REG_STAT_WRITES, "after b2b saturation")

    # 4. 清零：饱和桶从 0 重新计数，MAX_BIN 照常
    await bus.clear()
    await bus.sample(splat(0x77))
    await bus.read(BIN_BASE + 0x77, "after CLEAR a saturated bin counts again from 0 (want 8)")
    await bus.read(BIN_BASE + 0x00, "after CLEAR (want 0)")
    await bus.read(REG_MAX_BIN, "after CLEAR + one word of 0x77")

    # 5. 大量均匀随机连续写：平均每桶约 280，多数桶饱和、少数没满；MAX_BIN 是最小的饱和桶号
    await bus.clear()
    await bus.burst(uniform_words(rng, 9000))
    unsat = sum(1 for v in model.bins if v < SAT)
    dut._log.info(f"uniform 72000 bytes at COUNT_W=8: {256 - unsat} bins saturated, {unsat} not")
    await bus.dump("72000 uniform bytes: most bins saturated")

    # 6. 偏斜流：少数桶饱和、多数在上限以下
    await bus.clear()
    await bus.burst(skewed_words(rng, 3000, s=1.3))
    await bus.dump("skewed 24000 bytes at COUNT_W=8")
    for _ in range(20):
        b = rng.randrange(256)
        n = rng.randint(1, 40)
        await bus.burst([splat(b)] * n)
        await bus.read(BIN_BASE + b, f"{n} more b2b words of {b:#04x}")
        await bus.read(REG_MAX_BIN, f"{n} more b2b words of {b:#04x}")
    await bus.stats("end of test_sat")

    await bus.drain()
    METRICS["saturated_bins_uniform"] = 256 - unsat
    dut._log.info(f"test_sat: {bus.writes} writes, {bus.reads} reads")
