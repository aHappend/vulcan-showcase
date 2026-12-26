"""SEED_ZERO：种子全 0 照常接受，输出常数（PRBS7 0x0，PRBS15/23/31 0xFFFFFFFFFFFFFFFF），GEN_STATE 保持 0。

全 0 状态既来自 GEN_SEED=0，也来自“GEN_SEED 高位非 0、低 N 位为 0”（spec 第 3 节：只有低 N 位进 STATE）。
之后换成非零种子要恢复正常序列（排除一个只会输出常数的设计）。
"""
import random

import cocotb

from prbs_bench import Dut, rand_seed
from prbs_model import *  # noqa: F401,F403


def const_of(p):
    return 0 if p == 0 else M64


async def check_const(dv, n, what):
    p = dv.m.gen_p
    await dv.walk(n)
    want = const_of(p)
    got = await dv.bus.read_many([CAP + i for i in range(min(n, 512))])
    for i, g in enumerate(got):
        assert g == want, f"{what}{NAMES[p]} 种子全 0：CAP[{i}] 读到 {g:#018x}，应为常数 {want:#018x}"
    await dv.expect(GEN_STATE, 0, f"{what}{NAMES[p]} 种子全 0 走 {n} 个字后：")
    await dv.expect_regs([GEN_WORDS, CAP_COUNT, STATUS], f"{what}{NAMES[p]} 种子全 0：")


@cocotb.test()
async def test_seed_zero(dut):
    rng = random.Random(0)
    dv = Dut(dut)
    await dv.start()
    for p in (0, 1, 2, 3):
        await dv.write(GEN_CFG, p)
        await dv.write(GEN_SEED, 0)
        await dv.expect(GEN_SEED, 0, f"{NAMES[p]}：")
        await dv.expect(GEN_STATE, 0, f"{NAMES[p]} 写种子 0 后：")
        await check_const(dv, 600, "")
        await check_const(dv, 3, "连续第二次走字：")
        # 恢复：非零种子给出正常序列
        s = rand_seed(rng, p)
        await dv.write(GEN_SEED, s)
        await dv.walk(40)
        await dv.check_cap(f"{NAMES[p]} 种子全 0 之后改写种子 {s:#x}：", capx=False)


@cocotb.test()
async def test_seed_zero__low_bits(dut):
    """GEN_SEED 高位非 0、低 N 位为 0：STATE 为 0，输出常数；换到 N 更大的多项式时低位非 0，恢复正常序列。"""
    dv = Dut(dut)
    await dv.start()
    cases = [(0, 0x7FFFFF80, 1), (1, 0x7FFF8000, 2), (2, 0x7F800000, 3), (3, 0x0, 0)]
    for p, seed, p_next in cases:
        await dv.write(GEN_SEED, seed)
        await dv.write(GEN_CFG, p)
        await dv.expect(GEN_SEED, seed)
        await dv.expect(GEN_STATE, 0, f"{NAMES[p]} GEN_SEED={seed:#x}（低 {nbits(p)} 位为 0）：")
        await check_const(dv, 513, f"GEN_SEED={seed:#x}：")
        if seed:
            await dv.write(GEN_CFG, p_next)
            await dv.expect(GEN_STATE, seed & smask(p_next), f"换到 {NAMES[p_next]}：")
            await dv.walk(30)
            await dv.check_cap(f"{NAMES[p_next]} 种子 {seed & smask(p_next):#x}：", capx=False)
