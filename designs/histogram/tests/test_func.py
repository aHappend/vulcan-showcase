"""FUNC：每次 SAMPLE 写的 8 个字节各计入对应桶，随时可读任意桶和 TOTAL，与参考模型完全相同（默认 COUNT_W=32）。

一并检查（放在这个能失败的测试里）：ID、复位值、三个状态寄存器、读 SAMPLE/CLEAR/未映射为 0、
写只读寄存器和未映射索引（含 SAMPLE/CLEAR 的别名）无效、复位期间的写选通被忽略（R-10）。
每次读都核对 rvalid 恰好在 k+24（hist_bus.Bus）。
"""

import random

import cocotb

from hist_bus import Bus, UNMAPPED, READ_ONLY
from hist_model import (HistModel, self_check, BIN_BASE, REG_ID, REG_SAMPLE, REG_CLEAR, REG_TOTAL, REG_MAX_BIN,
                        REG_STAT_WRITES, REG_STAT_CLEARS, REG_STAT_LAST, directed_words, uniform_words,
                        skewed_words, splat, M64)

METRICS = {}


async def write_with_gaps(bus, rng, words, max_gap=3, read_prob=0.04):
    """非背靠背的写：写之间随机空 0..max_gap 拍；偶尔插一次读（随机桶、本次写的某个字节的桶、TOTAL、MAX_BIN、状态）。"""
    for i, w in enumerate(words):
        await bus.sample(w)
        if rng.random() < read_prob:
            choice = rng.random()
            if choice < 0.4:
                addr = BIN_BASE + ((w >> (8 * rng.randrange(8))) & 0xFF)
            elif choice < 0.6:
                addr = BIN_BASE + rng.randrange(256)
            else:
                addr = rng.choice([REG_TOTAL, REG_MAX_BIN, REG_STAT_WRITES, REG_STAT_LAST])
            await bus.read(addr, f"mid-stream read after sample #{i} ({w:#018x})", gap=rng.randint(0, 2))
        g = rng.randint(0, max_gap)
        if g:
            await bus.idle(g)


@cocotb.test()
async def test_func(dut):
    self_check()
    rng = random.Random(0xF0C0)
    model = HistModel(32)
    bus = Bus(dut, model, rng)
    await bus.start()

    # 1. 复位后：ID、TOTAL/MAX_BIN/状态为 0，SAMPLE/CLEAR/未映射读为 0，几个桶为 0
    await bus.read(REG_ID, "ID after reset (want {HIST,0001,COUNT_W=0x20})")
    for a in [REG_TOTAL, REG_MAX_BIN, REG_STAT_WRITES, REG_STAT_CLEARS, REG_STAT_LAST, REG_SAMPLE, REG_CLEAR] + UNMAPPED:
        await bus.read(a, "after reset")
    for i in (0, 1, 0x80, 0xFE, 0xFF):
        await bus.read(BIN_BASE + i, "after reset")

    # 2. 写只读寄存器和未映射索引：无效（状态仍为空）
    for a in READ_ONLY + UNMAPPED:
        await bus.write(a, rng.getrandbits(64) | 1)
    await bus.read(REG_ID, "ID after writes to read-only/unmapped indices")
    await bus.dump("after writes to read-only/unmapped indices (must change nothing)")

    # 3. 定向样本字：0x00/0xFF、全同、全异、各字节通道；每个字之后立即读它的字节桶和 TOTAL
    for w in directed_words():
        await bus.sample(w)
        for b in sorted({(w >> (8 * j)) & 0xFF for j in range(8)}):
            await bus.read(BIN_BASE + b, f"directed sample {w:#018x}")
        await bus.read(REG_TOTAL, f"directed sample {w:#018x}")
        await bus.read(REG_STAT_LAST, f"directed sample {w:#018x}")
    await bus.dump("after directed samples")

    # 4. 状态非空时再写只读/未映射：无效
    for a in READ_ONLY + UNMAPPED:
        await bus.write(a, rng.getrandbits(64))
    await bus.dump("after writes to read-only/unmapped indices with a non-empty histogram")
    for a in UNMAPPED[:8] + [REG_SAMPLE, REG_CLEAR]:
        await bus.read(a, "unmapped/write-only read with a non-empty histogram")

    # 5. 均匀随机（写之间有间隔，夹着随机读）
    await write_with_gaps(bus, rng, uniform_words(rng, 4000))
    await bus.dump("after 4000 uniform random samples")

    # 6. 单桶（随机桶号）
    b = rng.randrange(1, 255)
    await write_with_gaps(bus, rng, [splat(b)] * 600)
    await bus.read(BIN_BASE + b, f"single-bin stream into {b:#04x}")
    await bus.read(REG_MAX_BIN, f"single-bin stream into {b:#04x}")

    # 7. 偏斜（Zipf）
    await write_with_gaps(bus, rng, skewed_words(rng, 2500, s=1.2))
    await bus.dump("after uniform + single-bin + skewed streams")

    # 8. 每个字节值在每个字节通道都出现：字 j 的通道 l 放 (v + l*37) & 0xFF
    for v in range(256):
        w = 0
        for l in range(8):
            w |= ((v + 37 * l) & 0xFF) << (8 * l)
        await bus.sample(w)
    await bus.dump("after every byte value in every lane")

    # 9. 运行中复位：复位期间每拍都有 SAMPLE/CLEAR 写选通（R-10：忽略），释放后状态全空、ID 不变，然后重新计数
    await write_with_gaps(bus, rng, uniform_words(rng, 50))
    await bus.reset(cycles=4, strobes=True)
    await bus.read(REG_ID, "ID after mid-run reset")
    await bus.dump("after mid-run reset with write strobes during reset (all must be 0)")
    await bus.burst(uniform_words(rng, 200))
    await bus.dump("after reset then 200 samples")
    # 再复位一次，释放后第一沿就开始背靠背写
    await bus.reset(cycles=2, strobes=True)
    await bus.burst(uniform_words(rng, 100))
    await bus.dump("after a second reset, samples from the first edge after release")

    # 10. STAT_LAST 记的是选通那一沿的 reg_wdata：写之后（无选通的拍）端口上的 reg_wdata/reg_addr 每拍都是随机值
    #     （总线驱动对所有空闲拍都这样做），这里专门在单次写和连续写的最后一拍之后读 STAT_LAST、TOTAL 和它的字节桶
    for rnd in range(60):
        seg = uniform_words(rng, rng.choice([1, 1, 2, 5, 17]))
        await bus.burst(seg)
        g = rng.choice([0, 0, 1, 2, 3])
        if g:
            await bus.idle(g)
        ctx = f"round {rnd}: {len(seg)} sample(s), last {seg[-1]:#018x}, read {g} idle edge(s) later (wdata random when idle)"
        await bus.read(REG_STAT_LAST, ctx)
        await bus.read(REG_STAT_WRITES, ctx)
        await bus.read(BIN_BASE + (seg[-1] & 0xFF), ctx)
    await bus.read(REG_TOTAL, "after the STAT_LAST rounds")

    # 11. 连续写之后下一沿就复位：在途的写都要丢掉（R-10），释放后全空
    await bus.burst(uniform_words(rng, 40))
    await bus.reset(cycles=1)
    await bus.idle(30)
    await bus.dump("b2b samples then a 1-cycle reset at the next edge (in-flight samples must be dropped)")

    # 12. 读到一半复位（R-10）：沿 k 的读，rst_n 在沿 k+d 起低 c 拍；这次读不得出 rvalid（每拍都查），
    #     复位后状态全空，之后的写和读正常
    for d, c in [(1, 1), (2, 1), (3, 2), (5, 3), (8, 1), (10, 1), (12, 4), (15, 2), (18, 1), (20, 2), (22, 1), (1, 20)]:
        await bus.burst(uniform_words(rng, rng.randint(1, 20)))
        addr = rng.choice([REG_TOTAL, REG_ID, REG_STAT_WRITES, BIN_BASE + rng.randrange(256)])
        await bus.read_cut_by_reset(addr, d, c)
        ws = uniform_words(rng, rng.randint(1, 6))
        await bus.burst(ws)
        ctx = f"read of index {addr:#x} cut by rst_n low at k+{d} for {c} edge(s), then {len(ws)} samples"
        await bus.read(REG_TOTAL, ctx)
        await bus.read(REG_STAT_WRITES, ctx)
        await bus.read(BIN_BASE + (ws[-1] >> 56), ctx)
        await bus.idle(5)
    await bus.dump("after the mid-read resets")

    await bus.drain()
    METRICS["bytes_written"] = model.bytes_written
    dut._log.info(f"test_func: {bus.writes} writes, {bus.reads} reads, {model.bytes_written} sample bytes")
