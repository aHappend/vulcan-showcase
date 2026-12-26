"""CHK_COUNT：锁定后按位计误码（合同 CHK_COUNT，spec 第 6 节）。

注入都在 RESYNC 之后第 4 个字及以后（或检查器已锁定的后续走字里），每字合并后 1..16 位：
ERR_CNT 增量 = 各字合并掩码位数之和，CHK_WORDS = N−2。32 位饱和：预置 ERR_CNT 后测 T−1、T、T+1 和“和恰好等于 2^32”等点，
以及低位进位。CLR_CNT 清 ERR_CNT 和 CHK_WORDS；完成沿之后的下一拍写 CLR_CNT / 预置，计数不再被本次走字改动。
"""
import random

import cocotb

from prbs_bench import Dut, done_cond, rand_mask, rand_seed
from prbs_model import *  # noqa: F401,F403

V = 1 << 32


def random_table(rng, n, kmin=4, entries=None, max_bits=16):
    """1..64 项，k ∈ [kmin, n−1]；有的项同字（合并后仍 1..max_bits 位）。返回 [(kword, mask)]。"""
    m = entries if entries is not None else rng.randint(1, 64)
    out = []
    per_word = {}
    while len(out) < m:
        if per_word and rng.random() < 0.15:
            k = rng.choice(list(per_word))
        else:
            k = rng.randrange(kmin, n)
        mask = rand_mask(rng, rng.randint(1, max_bits))
        merged = per_word.get(k, 0) ^ mask
        if not 1 <= popcount(merged) <= max_bits:
            continue
        per_word[k] = merged
        out.append((V | k, mask))
    return out


async def load(dv, table):
    await dv.write(CMD, CMD_INJ_CLEAR)
    for e, (kw, mask) in enumerate(table):
        await dv.write(INJ_K + e, kw)
        await dv.write(INJ_MASK + e, mask)


async def group(dv, p, seed, table, n, what, preset=None):
    await dv.write(GEN_CFG, p)
    await dv.write(GEN_SEED, seed)
    await dv.write(CHK_CFG, p)  # RESYNC
    await dv.write(CMD, CMD_CLR_CNT)
    if preset is not None:
        await dv.write(ERR_CNT, preset)
    await load(dv, table)
    before = dv.m.chk.err
    await dv.walk(n)
    bits = sum(popcount(m) for m in dv.m.merged(n).values())
    want = min(before + bits, M32)
    assert dv.m.chk.err == want and dv.m.chk.words == n - 2 and dv.m.chk.lock
    await dv.check_state(f"{what}{NAMES[p]} N={n}、注入合并后共 {bits} 位（ERR_CNT 应为 {want:#x}、CHK_WORDS {n - 2}）：")


@cocotb.test()
async def test_chk_count(dut):
    """每种多项式 15 组随机注入（1..64 项、每字合并后 1..16 位、k ≥ 4），增量恰好等于注入位数。"""
    rng = random.Random(16)
    dv = Dut(dut)
    await dv.start()
    for p in range(4):
        for g in range(15):
            n = rng.choice([68, 100, 511, 512, 513, rng.randrange(68, 3000)])
            await group(dv, p, rand_seed(rng, p), random_table(rng, n), n, f"第 {g} 组：")
        # 每字恰好 16 位、连续 64 个字：不失锁，增量 1024
        table = [(V | (10 + i), rand_mask(rng, 16)) for i in range(64)]
        await group(dv, p, rand_seed(rng, p), table, 200, "连续 64 个字每字 16 位：")
        # 检查器已锁定的后续走字：表保留、k<4 也计入，所有字都计入 CHK_WORDS
        await dv.write(CMD, CMD_CLR_CNT)
        await load(dv, [(V | 0, rand_mask(rng, 2)), (V | 1, rand_mask(rng, 16)), (V | 3, rand_mask(rng, 1))])
        await dv.walk(50)
        await dv.check_state(f"{NAMES[p]} 锁定后接着走 50 个字（CHK_WORDS 50，注入 19 位）：")


@cocotb.test()
async def test_chk_count__saturate(dut):
    """饱和：预置 + 注入，T−1、T（=0xFFFFFFFF）、T+1、和恰好等于 2^32、已饱和再加；低位进位；饱和后 CLR_CNT 恢复计数。"""
    rng = random.Random(32)
    dv = Dut(dut)
    await dv.start()
    cases = [
        (0xFFFFFFFD, [1]),        # → 0xFFFFFFFE（T−1）
        (0xFFFFFFFE, [1]),        # → 0xFFFFFFFF（T）
        (0xFFFFFFFE, [2]),        # 和 = 2^32：饱和
        (0xFFFFFFFE, [3]),        # 和 = 2^32+1
        (0xFFFFFFFF, [1]),        # 已饱和再加
        (0xFFFFFFFF, [16, 16]),
        (0xFFFFFFF0, [16]),       # 一个字 16 位，和恰好 2^32
        (0xFFFFFFF4, [12]),       # 和恰好 2^32
        (0xFFFFFFF0, [15]),       # → 0xFFFFFFFF
        (0xFFFFFFF0, [14]),       # → 0xFFFFFFFE
        (0xFFFFFFE0, [16, 16]),   # 两个字，和恰好 2^32
        (0xFFFFFFE1, [16, 15]),   # 两个字，和恰好 2^32
        (0xFFFFFFE0, [16, 15]),   # → 0xFFFFFFFF
        (0xFFFFFFDE, [16, 16]),   # → 0xFFFFFFFE
        (0xFFFFFFF8, [16, 16, 16, 16, 5]),  # 第一个字就饱和，后面的字不回绕
        (0x0000FFFF, [1]),        # 第 16 位进位
        (0x00FFFFF0, [16]),       # 第 24 位进位
        (0x7FFFFFFF, [1]),        # 第 31 位进位
        (0x7FFFFFF8, [16]),
        (0xFFFEFFFF, [1]),
        (0x12345678, [7, 9, 3]),
    ]
    for p in (3, 1):
        for preset, bits in cases:
            table = [(V | (20 + 3 * i), rand_mask(rng, b)) for i, b in enumerate(bits)]
            await group(dv, p, rand_seed(rng, p), table, 60, f"预置 {preset:#x} + {bits}：", preset=preset)
        # 已饱和：更多误码不改变；CLR_CNT 后从 0 重新计
        await dv.write(ERR_CNT, M32)
        await dv.expect(ERR_CNT, M32)
        await load(dv, [(V | 5, rand_mask(rng, 16)), (V | 6, rand_mask(rng, 16))])
        await dv.walk(30)
        await dv.check_state(f"{NAMES[p]} 预置 0xFFFFFFFF 后再计 32 位：")
        await dv.write(CMD, CMD_CLR_CNT)
        await dv.check_state(f"{NAMES[p]} CLR_CNT 后：")
        await dv.walk(30)
        await dv.check_state(f"{NAMES[p]} CLR_CNT 后再计 32 位：")


@cocotb.test()
async def test_chk_count__clear_and_preset(dut):
    """预置读回；CLR_CNT 清两个计数、不改 lock；最后一个字注入，完成沿的下一拍（f+1）写 CLR_CNT / 预置，之后计数不再变化。"""
    rng = random.Random(33)
    dv = Dut(dut)
    await dv.start()
    b = dv.bus
    for v in (0x1, 0x80000000, 0xDEADBEEF, 0xFFFFFFFF, 0):
        await dv.write(ERR_CNT, v | (rng.getrandbits(32) << 32))  # 只存 [31:0]
        await dv.expect(ERR_CNT, v, "预置读回：")
    for p in range(4):
        n = 40
        await group(dv, p, rand_seed(rng, p), [(V | (n - 1), rand_mask(rng, 16)), (V | (n - 2), rand_mask(rng, 16))], n,
                    "最后两个字注入：")
        # 量这个 N 的完成沿 f−t（同一设计、同一 N，完成拍数不变）
        await dv.write(CMD, CMD_CLR_CNT)
        t = await b.write(WALK_N, n)
        found, _ = await b.stream_until(STATUS, done_cond, limit=200)
        lat = found[0] - t
        dv.m.walk(n)
        await dv.check_state(f"{NAMES[p]} 量完成沿的走字：")
        for how in ("CLR_CNT", "preset"):
            t = await b.write(WALK_N, n)
            await b.goto(t + lat + 1)
            if how == "CLR_CNT":
                await b.write(CMD, CMD_CLR_CNT)
            else:
                await b.write(ERR_CNT, 0x55)
            dv.m.walk(n)
            st = await b.read(STATUS)
            assert not st & ST_WRIGN, (f"{NAMES[p]}：完成沿是 t+{lat}（同一 N 刚量过），在 t+{lat + 1} 写 {how} 却被忽略"
                                       f"（STATUS={st:#x}）：完成拍数在两次相同的走字间不一致，或完成沿之后仍 busy")
            if how == "CLR_CNT":
                dv.m.chk.err = 0
                dv.m.chk.words = 0
            else:
                dv.m.chk.err = 0x55
            vals = await b.read_many_se([ERR_CNT, CHK_WORDS] * 10)
            for i, (se, v) in enumerate(vals):
                want = dv.m.chk.err if i % 2 == 0 else dv.m.chk.words
                assert v == want, (f"{NAMES[p]}：f+1 写 {how} 之后沿 {se} 的 {'ERR_CNT' if i % 2 == 0 else 'CHK_WORDS'}={v:#x}，"
                                   f"应为 {want:#x}（spec 第 4 节：S(f) 中检查器的效果都已到位，之后不再变化）")
            await dv.check_state(f"{NAMES[p]} f+1 写 {how} 之后：")
    # CLR_CNT 不改 lock
    await dv.write(CMD, CMD_CLR_CNT)
    await dv.check_state("CLR_CNT 后（lock 保持）：")
    await dv.walk(10)
    await dv.check_state("CLR_CNT 后接着走 10 个字（10 个都计入）：")
