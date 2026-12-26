"""INJ：注入表（spec 第 7 节）。

第 i 个送进检查器的字 = 发生器字 xor（所有 valid=1 且 k == i 的项的 INJ_MASK 的异或）。CAPX[i] 记录它，
CAP[i] 和 GEN_STATE 不受影响；k ≥ 本次产生的字数、valid=0 的项不起作用；k 按 32 位全宽比较；
表在走字之后保留（下一次走字按自己的字号再用），直到改写或 INJ_CLEAR。i ≥ 512 的注入经 ERR_CNT 看到（检查器已锁定）。
"""
import random

import cocotb

from prbs_bench import Dut, rand_mask, rand_seed
from prbs_model import *  # noqa: F401,F403

V = 1 << 32


async def load_table(dv, entries):
    """entries: [(e, kword, mask)]"""
    for e, kw, m in entries:
        await dv.write(INJ_K + e, kw)
        await dv.write(INJ_MASK + e, m)


async def check_table(dv, what):
    await dv.expect_regs([INJ_K + e for e in range(64)] + [INJ_MASK + e for e in range(64)], what)


async def lock_checker(dv, p, seed):
    await dv.write(GEN_CFG, p)
    await dv.write(GEN_SEED, seed)
    await dv.write(CHK_CFG, p)
    await dv.write(CMD, CMD_INJ_CLEAR | CMD_CLR_CNT)
    await dv.walk(4)
    assert dv.m.chk.lock


@cocotb.test()
async def test_inj(dut):
    """一张混合的表：k=0、k=N−1、k=511、同字多项（异或合并、相互抵消）、valid=0、k ≥ N、k 的高位、第 63 项。"""
    rng = random.Random(64)
    dv = Dut(dut)
    await dv.start()
    for p in range(4):
        await lock_checker(dv, p, rand_seed(rng, p))
        n = 600
        m7a, m7b, m7c = rng.getrandbits(64), rng.getrandbits(64), rng.getrandbits(64)
        mc = rng.getrandbits(64) | 1
        entries = [
            (0, V | 0, rand_mask(rng, 3)),
            (1, V | 7, m7a), (2, V | 7, m7b), (40, V | 7, m7c),  # 三项同字：异或合并
            (3, V | 9, mc), (4, V | 9, mc),  # 两项相同：抵消，第 9 个字不变
            (5, 11, rng.getrandbits(64) | 1),  # valid=0：无效
            (6, V | n, rng.getrandbits(64) | 1),  # k = N：无效
            (7, V | 0xFFFFFFFF, rng.getrandbits(64) | 1),  # 无效
            (8, V | ((1 << 24) + 13), rng.getrandbits(64) | 1),  # k 的第 24 位：不能别名到第 13 个字
            (9, V | ((1 << 31) + 14), rng.getrandbits(64) | 1),  # 第 31 位：不能别名到第 14 个字
            (10, V | (512 + 15), rng.getrandbits(64) | 1),  # 512+15：不能别名到第 15 个字（采集外，经检查器）
            (11, V | 511, rand_mask(rng, 5)),
            (12, V | (n - 1), rand_mask(rng, 6)),
            (63, V | 300, M64),  # 第 63 项，全翻
            (62, (rng.getrandbits(31) << 33) | V | 301, rand_mask(rng, 9)),  # wdata 的 [63:33] 不存
        ]
        await load_table(dv, entries)
        await check_table(dv, f"{NAMES[p]} 写表后读回：")
        await dv.walk(n)
        await dv.check_cap(f"{NAMES[p]} 混合注入表：", capx=True)
        await dv.check_state(f"{NAMES[p]} 混合注入表走字后（GEN_STATE 不受注入影响；ERR_CNT 计入 512+15 和 N−1 的注入）：")
        # 表保留：下一次走字按自己的字号再用
        await dv.walk(n)
        await dv.check_cap(f"{NAMES[p]} 表保留的第二次走字：", capx=True)
        await dv.check_state(f"{NAMES[p]} 表保留的第二次走字后：")
        # 改写一项，再走一个较短的走字（k ≥ N 的项不起作用）
        await dv.write(INJ_K + 1, V | 2)
        await dv.walk(8)
        await dv.check_cap(f"{NAMES[p]} 改写第 1 项后走 8 个字：", capx=True)
        await dv.check_state(f"{NAMES[p]} 走 8 个字后：")
        # INJ_CLEAR：表全清，下一次走字 CAPX == CAP
        await dv.write(CMD, CMD_INJ_CLEAR)
        await check_table(dv, f"{NAMES[p]} INJ_CLEAR 后：")
        await dv.walk(n)
        await dv.check_cap(f"{NAMES[p]} INJ_CLEAR 后：", capx=True)
        await dv.check_state(f"{NAMES[p]} INJ_CLEAR 后：")


@cocotb.test()
async def test_inj__full_table(dut):
    """64 项各指不同的字（0..63），和 64 项全指同一个字（异或合并 64 个掩码）。"""
    rng = random.Random(65)
    dv = Dut(dut)
    await dv.start()
    await lock_checker(dv, 3, 0x6EADBEEF)
    perm = list(range(64))
    rng.shuffle(perm)
    await load_table(dv, [(e, V | perm[e], rng.getrandbits(64)) for e in range(64)])
    await check_table(dv, "64 项不同字：")
    await dv.walk(64)
    await dv.check_cap("64 项各指一个字（走 64 个字）：", capx=True)
    await dv.check_state("64 项各指一个字：")
    await load_table(dv, [(e, V | 9, rng.getrandbits(64)) for e in range(64)])
    await dv.walk(20)
    await dv.check_cap("64 项全指第 9 个字：", capx=True)
    await dv.check_state("64 项全指第 9 个字：")


@cocotb.test()
async def test_inj__beyond_capture(dut):
    """采集范围（512）之外的注入经检查器计数：锁定后第 600、901、N−1 个字各注入 ≤16 位，ERR_CNT 增量等于合并位数。"""
    rng = random.Random(66)
    dv = Dut(dut)
    await dv.start()
    for p in range(4):
        await lock_checker(dv, p, rand_seed(rng, p))
        n = 1000
        await load_table(dv, [(0, V | 600, rand_mask(rng, 16)), (1, V | 901, rand_mask(rng, 3)),
                              (2, V | (n - 1), rand_mask(rng, 11)), (3, V | 901, rand_mask(rng, 4))])
        await dv.write(CMD, CMD_CLR_CNT)
        await dv.walk(n)
        bits = sum(popcount(m) for m in dv.m.merged(n).values())
        assert dv.m.chk.err == bits
        await dv.check_state(f"{NAMES[p]} 采集之外注入 {bits} 位：")
        await dv.check_cap(f"{NAMES[p]} 采集之外注入（CAPX 应等于 CAP）：", capx=True)


@cocotb.test()
async def test_inj__high_k(dut):
    """k 的高位参与比较：N = 2^24+8，k = 2^24+2 注入 5 位（计入），k = 2 + 2^25（不起作用）；ERR_CNT 增量 = 5。"""
    rng = random.Random(67)
    dv = Dut(dut)
    await dv.start()
    await lock_checker(dv, 1, 0x4321)
    n = (1 << 24) + 8
    await load_table(dv, [(0, V | ((1 << 24) + 2), rand_mask(rng, 5)), (1, V | ((1 << 25) + 2), rand_mask(rng, 9))])
    await dv.write(CMD, CMD_CLR_CNT)
    t, f = await dv.walk(n, limit=200)
    dv.m.fast_ok = True
    await dv.check_state("N=2^24+8、第 2^24+2 个字注入 5 位：")
    await dv.check_cap("N=2^24+8（第 2 个字不受 k=2^25+2 的项影响）：", capx=True)
