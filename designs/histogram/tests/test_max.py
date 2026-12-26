"""MAX：MAX_BIN 是计数最大的桶号，并列取最小桶号，全 0 时为 0；与参考模型完全相同（默认 COUNT_W=32）。

场景：复位后和清零后的初值、单个桶、相邻并列、不相邻并列（大桶号先到）、桶 0 与桶 255 并列、三方并列、
256 个桶全相等、最大桶来回换（每次写后下一沿就读 MAX_BIN）、只差 1 的近并列（跨计数的位边界）、
小集合上的随机游走、背靠背写之后立即读。
"""

import random

import cocotb

from hist_bus import Bus
from hist_model import (HistModel, self_check, BIN_BASE, REG_MAX_BIN, REG_TOTAL, splat, all_bins_equal_words,
                        pack_words, skewed_words, uniform_words)

METRICS = {}


async def check_max(bus, ctx, bins=()):
    await bus.read(REG_MAX_BIN, ctx)
    for b in bins:
        await bus.read(BIN_BASE + b, ctx)


async def bump(bus, b, n=1, b2b=False):
    """桶 b 加 8*n（n 个全同字）。b2b=False 时写之间空 1 拍。"""
    for _ in range(n):
        await bus.sample(splat(b))
        if not b2b:
            await bus.idle(1)


def mixed(b, k, filler):
    """k 个字节 b、8-k 个字节 filler 的字。"""
    return pack_words([b] * k + [filler] * (8 - k))[0]


@cocotb.test()
async def test_max(dut):
    self_check()
    rng = random.Random(0x3A11)
    model = HistModel(32)
    bus = Bus(dut, model, rng)
    await bus.start()

    # 1. 复位后为 0；一个桶 -> 它
    await check_max(bus, "after reset", [0])
    await bump(bus, 0x80)
    await check_max(bus, "one word of 0x80", [0x80])

    # 2. 相邻并列：0x31 先到，0x30 追平 -> 0x30；再来回
    await bus.clear()
    await check_max(bus, "right after CLEAR (initial value)")
    await bump(bus, 0x31)
    await check_max(bus, "0x31=8", [0x31])
    await bump(bus, 0x30)
    await check_max(bus, "adjacent tie 0x30=0x31=8 (want 0x30)", [0x30, 0x31])
    await bump(bus, 0x31)
    await check_max(bus, "0x31 ahead", [0x31])
    await bump(bus, 0x30)
    await check_max(bus, "adjacent tie again (want 0x30)")
    await bump(bus, 0x30)
    await check_max(bus, "0x30 ahead")

    # 3. 不相邻并列，大桶号先到
    for lo, hi in [(0x10, 0xF0), (0x00, 0xFF), (0x01, 0x80), (0x7F, 0x81), (0x02, 0xFD)]:
        await bus.clear()
        await check_max(bus, "after CLEAR")
        await bump(bus, hi, 3)
        await check_max(bus, f"{hi:#04x} alone")
        await bump(bus, lo, 2)
        await check_max(bus, f"{lo:#04x} behind {hi:#04x}")
        await bump(bus, lo, 1)
        await check_max(bus, f"non-adjacent tie {lo:#04x}/{hi:#04x} (want {lo:#04x})", [lo, hi])
        await bump(bus, hi, 1)
        await check_max(bus, f"{hi:#04x} ahead again")

    # 4. 三方并列 + 254/255 并列
    await bus.clear()
    for b in (0xFE, 0x99, 0x42):
        await bump(bus, b, 2)
        await check_max(bus, f"3-way build-up {b:#04x}")
    await bump(bus, 0xFF, 2)
    await check_max(bus, "4-way tie 0x42/0x99/0xFE/0xFF (want 0x42)")
    await bus.clear()
    await bump(bus, 0xFF, 1)
    await bump(bus, 0xFE, 1)
    await check_max(bus, "tie 0xFE/0xFF (want 0xFE)")

    # 5. 256 个桶全相等 -> 0；再逐个顶上
    await bus.clear()
    await bus.burst(all_bins_equal_words(rng, 2))
    await check_max(bus, "all 256 bins equal (want 0)", [0, 0x7F, 0xFF])
    await bus.sample(mixed(0xFF, 1, 0xFF))  # 0xFF +8
    await check_max(bus, "0xFF one word ahead of the rest")
    await bus.sample(mixed(0x01, 8, 0x01))
    await check_max(bus, "tie 0x01/0xFF (want 0x01)")
    await bus.sample(mixed(0x00, 8, 0x00))
    await check_max(bus, "tie 0x00/0x01/0xFF (want 0)")
    await bus.sample(mixed(0x80, 8, 0x80))
    await bus.sample(mixed(0x80, 1, 0x81))  # 0x80 +1, 0x81 +7
    await check_max(bus, "0x80 one ahead of 0x00/0x01/0xFF")

    # 6. 只差 1 的近并列，跨计数的位边界（2^8、2^11、2^13、2^14）
    for n in (0x100, 0x800, 0x2000, 0x4000):
        await bus.clear()
        a, b = rng.sample(range(256), 2)
        lo, hi = min(a, b), max(a, b)
        filler = rng.choice([x for x in range(256) if x not in (lo, hi)])
        # hi = n，lo = n-1：hi 是最大
        await bus.burst([splat(hi)] * (n // 8))
        await bus.burst([splat(lo)] * (n // 8 - 1) + [mixed(lo, 7, filler)])
        await check_max(bus, f"near tie {hi:#04x}={n} vs {lo:#04x}={n - 1} (want {hi:#04x})", [lo, hi])
        await bus.sample(mixed(lo, 1, filler))
        await check_max(bus, f"exact tie {lo:#04x}={hi:#04x}={n} (want {lo:#04x})", [lo, hi])
        await bus.sample(mixed(lo, 1, filler))
        await check_max(bus, f"{lo:#04x}={n + 1} ahead of {hi:#04x}={n}")
        # 低位桶多而高位桶少：hi 加到 n+0x80，lo 不动 -> hi
        await bus.burst([splat(hi)] * 16)
        await check_max(bus, f"{hi:#04x}={n + 128} ahead")

    # 7. 最大桶来回换：小集合上的随机游走，每次写后下一沿就读 MAX_BIN
    await bus.clear()
    pool = rng.sample(range(256), 6)
    for step in range(1200):
        ks = [rng.choice(pool) for _ in range(8)]
        w = pack_words(ks)[0]
        await bus.sample(w)
        await bus.read(REG_MAX_BIN, f"random walk over {[hex(p) for p in pool]}, step {step}", gap=rng.choice([0, 0, 1]))
    await bus.dump("after the random walk")

    # 8. 背靠背写之后立即读 MAX_BIN（最大桶在这串写里换手）
    for rnd in range(40):
        await bus.clear()
        a, b = rng.sample(range(256), 2)
        n_a = rng.randint(1, 30)
        n_b = n_a + rng.choice([-1, 0, 0, 1])
        seq = [splat(a)] * n_a + [splat(b)] * max(n_b, 0)
        if rng.random() < 0.5:
            rng.shuffle(seq)
        await bus.burst(seq)
        await check_max(bus, f"b2b {n_a} x {a:#04x}, {n_b} x {b:#04x}", [a, b])

    # 9. 偏斜和均匀随机流里的最大桶
    await bus.clear()
    await bus.burst(skewed_words(rng, 1500, s=0.6))
    await bus.dump("skewed stream (flat Zipf, frequent near ties)")
    await bus.burst(uniform_words(rng, 300))
    await check_max(bus, "skewed + uniform")
    await bus.read(REG_TOTAL, "skewed + uniform")

    await bus.drain()
    METRICS["bytes_written"] = model.bytes_written
    dut._log.info(f"test_max: {bus.writes} writes, {bus.reads} reads")
