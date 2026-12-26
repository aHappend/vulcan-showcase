"""GEN：发生器逐位等于 Python 参考模型（合同 GEN，spec 第 1、3、4 节）。

规模按合同“标准”档：PRBS7/15 跑满整个周期；PRBS23 读 131,584 个字，再一次走满周期余下的 8,257,023 个字，
GEN_STATE 回到种子；PRBS31 比对 1,000,448 个连续字。每次走字最多 512 个字经 CAP[] 读出（读无副作用），
连续多次走字首尾相接，所以读出的字是一段连续序列。
"""
import random

import cocotb

from prbs_bench import Dut, rand_seed
from prbs_model import *  # noqa: F401,F403

METRICS = {}


async def setup(dut, p, seed, dv=None):
    if dv is None:
        dv = Dut(dut)
        await dv.start()
    else:
        await dv.reset()
    await dv.write(GEN_CFG, p)
    await dv.write(GEN_SEED, seed)
    await dv.write(CHK_CFG, p)
    await dv.expect(GEN_STATE, seed & smask(p), f"{NAMES[p]} 写种子 {seed:#x} 之后：")
    return dv


async def run_sequence(dv, walks, what):
    """按 walks 里的长度依次走字，每次比对 CAP（≤512 个）和走字后的状态。返回读出的字数。"""
    total = 0
    for idx, n in enumerate(walks):
        await dv.walk(n)
        await dv.check_cap(f"{what} 第 {idx} 次走字（之前已走 {total} 个字）：", capx=False)
        await dv.expect_regs([GEN_STATE, GEN_WORDS, CAP_COUNT], f"{what} 第 {idx} 次走字后：")
        total += n
    return total


@cocotb.test()
async def test_gen__anchors(dut):
    """种子全 1（复位后的 GEN_SEED = 0x7FFFFFFF）时四种多项式的第一个字等于合同的锚点。"""
    dv = Dut(dut)
    await dv.start()
    for p in (0, 1, 2, 3, 0):
        await dv.write(GEN_CFG, p)  # 写 GEN_CFG 从 GEN_SEED 重装（复位值 0x7FFFFFFF：全 1）
        await dv.expect(GEN_STATE, smask(p), f"{NAMES[p]} 种子全 1：")
        await dv.walk(1)
        got = await dv.bus.read(CAP)
        assert got == ANCHORS[p], f"{NAMES[p]} 种子全 1 的第一个字读到 {got:#018x}，合同锚点为 {ANCHORS[p]:#018x}"
        await dv.walk(3)
        await dv.check_cap(f"{NAMES[p]} 锚点之后的 3 个字：", capx=False)
        await dv.check_state(f"{NAMES[p]}：")


@cocotb.test()
async def test_gen__prbs7_period(dut):
    """PRBS7 整周期（127 个字），几种种子，分多次走字也首尾相接；走满 127 个字后 GEN_STATE 回到种子。"""
    rng = random.Random(7)
    dv = None
    for seed in (0x7F, 0x01, 0x40, rng.getrandbits(31) | 1):
        dv = await setup(dut, 0, seed, dv)
        total = await run_sequence(dv, [1, 2, 3, 60, 61], f"PRBS7 种子 {seed:#x}")
        assert total == 127
        await dv.expect(GEN_STATE, seed & 0x7F, f"PRBS7 种子 {seed:#x} 走满 127 个字后：")
        # 两个周期一次走完：第 i 个字和第 i+127 个字相同
        await dv.walk(254)
        await dv.check_cap(f"PRBS7 种子 {seed:#x} 连续 254 个字：", capx=False)
        cap = dv.m.cap
        for i in range(127):
            assert cap[i] == cap[i + 127]
        await dv.expect(GEN_STATE, seed & 0x7F, f"PRBS7 种子 {seed:#x} 再走 254 个字后：")


@cocotb.test()
async def test_gen__prbs15_period(dut):
    """PRBS15 整周期 32,767 个字（63 × 512 + 511），全部读出比对；之后 GEN_STATE 回到种子，下一段等于第一段。"""
    seed = 0x5A3C
    dv = await setup(dut, 1, seed)
    first = None
    walks = [512] * 63 + [511]
    total = 0
    for idx, n in enumerate(walks):
        await dv.walk(n)
        await dv.check_cap(f"PRBS15 第 {idx} 次走字（之前已走 {total} 个字）：", capx=False)
        await dv.expect_regs([GEN_STATE, GEN_WORDS], f"PRBS15 第 {idx} 次走字后：")
        if first is None:
            first = list(dv.m.cap)
        total += n
    assert total == 32767
    await dv.expect(GEN_STATE, seed, "PRBS15 走满 32,767 个字后：")
    await dv.walk(512)
    await dv.check_cap("PRBS15 第二个周期的第一段：", capx=False)
    assert dv.m.cap == first


@cocotb.test()
async def test_gen__prbs23(dut):
    """PRBS23：读 257 × 512 = 131,584 个连续字比对，再一次走 8,257,023 个字（共 2^23−1），GEN_STATE 回到种子。"""
    seed = 0x3A5F21
    dv = await setup(dut, 2, seed)
    total = 0
    for idx in range(257):
        await dv.walk(512)
        await dv.check_cap(f"PRBS23 第 {idx} 次走字（之前已走 {total} 个字）：", capx=False)
        await dv.expect_regs([GEN_STATE, GEN_WORDS], f"PRBS23 第 {idx} 次走字后：")
        total += 512
    assert total == 131584
    rest = (1 << 23) - 1 - total
    t, f = await dv.walk(rest, limit=200)
    await dv.check_cap(f"PRBS23 长走字（{rest} 个字）的前 512 个字：", capx=False)
    await dv.expect_regs([GEN_WORDS, CAP_COUNT, STATUS], "PRBS23 长走字后：")
    assert dv.m.state == seed
    await dv.expect(GEN_STATE, seed, f"PRBS23 走满 2^23−1 = 8,388,607 个字后：")
    await dv.walk(512)
    await dv.check_cap("PRBS23 第二个周期的第一段：", capx=False)


@cocotb.test()
async def test_gen__prbs31_1m(dut):
    """PRBS31：1954 × 512 = 1,000,448 个连续字逐位比对（合同：至少 100 万个）。"""
    seed = 0x7FFFFFFF
    dv = await setup(dut, 3, seed)
    total = 0
    for idx in range(1954):
        await dv.walk(512)
        await dv.check_cap(f"PRBS31 第 {idx} 次走字（之前已走 {total} 个字）：", capx=False)
        if idx % 16 == 0 or idx == 1953:
            await dv.expect_regs([GEN_STATE, GEN_WORDS], f"PRBS31 第 {idx} 次走字后：")
        total += 512
    assert total >= 1_000_000
    METRICS["prbs31_words_compared"] = total


@cocotb.test()
async def test_gen__reseed(dut):
    """写 GEN_SEED / GEN_CFG 后从新种子开始；GEN_SEED 读回 31 位但只有低 N 位进 STATE；长短走字交替、CAP_COUNT 与 CAP 越界读 0。"""
    rng = random.Random(23)
    dv = Dut(dut)
    await dv.start()
    await dv.expect_regs([GEN_CFG, GEN_SEED, GEN_STATE], "复位后：")
    for rnd in range(24):
        p = rng.randrange(4)
        action = rng.randrange(4)
        if action == 0:
            await dv.write(GEN_SEED, rand_seed(rng, dv.m.gen_p) | (rng.getrandbits(33) << 31))  # 高于 31 位的写入被忽略
        elif action == 1:
            await dv.write(GEN_CFG, p | (rng.getrandbits(62) << 2))  # 只有 [1:0] 是 P
        elif action == 2:
            await dv.write(GEN_CFG, dv.m.gen_p)  # 写同样的 P 也从 GEN_SEED 重装
        await dv.expect_regs([GEN_CFG, GEN_SEED, GEN_STATE], f"第 {rnd} 轮写配置后：")
        if dv.m.state == 0:
            await dv.write(GEN_SEED, rand_seed(rng, dv.m.gen_p))
        n = rng.choice([1, 2, 3, 5, 63, 64, 65, 511, 512, 513, 700, rng.randrange(1, 1500)])
        await dv.walk(n)
        await dv.check_cap(f"第 {rnd} 轮 {NAMES[dv.m.gen_p]} 走 {n} 个字：", capx=False)
        await dv.check_state(f"第 {rnd} 轮走字后：")
        # CAP_COUNT 之外的 CAP / CAPX 读 0（不是上一次走字留下的旧字）
        c = len(dv.m.cap)
        probe = sorted({i for i in (c, c + 1, 511, rng.randrange(512)) if i < 512 and i >= c})
        got = await dv.bus.read_many([CAP + i for i in probe] + [CAPX + i for i in probe])
        assert all(g == 0 for g in got), f"走 {n} 个字后 CAP_COUNT={c}，CAP/CAPX[{probe}] 应读 0，读到 {[hex(g) for g in got]}"
    # GEN_SEED 的高位（N 以上）读回但不进入 STATE：P=0 时种子 0x12345678 → STATE = 0x78
    await dv.write(GEN_CFG, 0)
    await dv.write(GEN_SEED, 0x12345678)
    await dv.expect(GEN_SEED, 0x12345678)
    await dv.expect(GEN_STATE, 0x78, "P=0、GEN_SEED=0x12345678：")
    await dv.walk(10)
    await dv.check_cap("PRBS7 种子 0x78：", capx=False)
    await dv.write(GEN_CFG, 3)  # 换多项式：STATE := GEN_SEED[30:0]
    await dv.expect(GEN_STATE, 0x12345678, "换成 P=3 后：")
    await dv.walk(10)
    await dv.check_cap("PRBS31 种子 0x12345678：", capx=False)
    # 走字中途重写种子：下一次走字从新种子开始，而不是接着走
    await dv.write(GEN_SEED, 0x0BADF00D)
    await dv.walk(5)
    await dv.check_cap("重写种子 0x0BADF00D 后：", capx=False)
