"""CHK_LOSS：锁定后连续 4 个字每字（合并后）误码 > 16 位时失锁，之后自动重新同步；≤ 16 位时不失锁（spec 第 6 节）。

期望值来自 prbs_model.Checker（spec 第 6 节规则的逐字实现），并对每个场景另外断言合同层面的结论
（第 3 个坏字不失锁、第 4 个坏字失锁、16 位不算坏字、失锁后 2 个正确字重新锁定、坏字的误码都计入）。
走字恰好结束在第 3/4 个坏字、失锁后第 1/2 个正确字，完成后看 lock、ERR_CNT、CHK_WORDS。
"""
import random

import cocotb

from prbs_bench import Dut, done_cond, rand_mask, rand_seed
from prbs_model import *  # noqa: F401,F403

V = 1 << 32


async def scenario(dv, p, seed, table, n, what, lock=None, words=None, err=None):
    await dv.write(GEN_CFG, p)
    await dv.write(GEN_SEED, seed)
    await dv.write(CHK_CFG, p)
    await dv.write(CMD, CMD_CLR_CNT | CMD_INJ_CLEAR)
    for e, (k, mask) in enumerate(table):
        await dv.write(INJ_K + e, V | k)
        await dv.write(INJ_MASK + e, mask)
    await dv.walk(n)
    c = dv.m.chk
    # 模型（spec 第 6 节）与合同层面的结论一致
    if lock is not None:
        assert c.lock == lock, f"台架自检：模型 lock={c.lock}，场景预期 {lock}"
    if words is not None:
        assert c.words == words, f"台架自检：模型 CHK_WORDS={c.words}，场景预期 {words}"
    if err is not None:
        assert c.err == err, f"台架自检：模型 ERR_CNT={c.err}，场景预期 {err}"
    await dv.check_state(f"{what}（{NAMES[p]}，N={n}）：")


def bad(rng, ks, bits=17):
    return [(k, rand_mask(rng, bits)) for k in ks]


@cocotb.test()
async def test_chk_loss(dut):
    rng = random.Random(17)
    dv = Dut(dut)
    await dv.start()
    j = 10
    for p in range(4):
        s = rand_seed(rng, p)
        # 3 个坏字：不失锁
        await scenario(dv, p, s, bad(rng, [j, j + 1, j + 2]), j + 3, "走字结束在第 3 个 17 位坏字", lock=1, words=j + 1, err=51)
        await scenario(dv, p, s, bad(rng, [j, j + 1, j + 2]), 60, "3 个 17 位坏字后接正确字", lock=1, words=58, err=51)
        # 4 个坏字：在第 4 个失锁，4 个坏字都计入
        await scenario(dv, p, s, bad(rng, [j, j + 1, j + 2, j + 3]), j + 4, "走字结束在第 4 个 17 位坏字", lock=0, words=j + 2, err=68)
        # 失锁后第 1 个正确字只成候选，第 2 个锁定（不计数）
        await scenario(dv, p, s, bad(rng, [j, j + 1, j + 2, j + 3]), j + 5, "失锁后 1 个正确字", lock=0, words=j + 2, err=68)
        await scenario(dv, p, s, bad(rng, [j, j + 1, j + 2, j + 3]), j + 6, "失锁后 2 个正确字（重新锁定）", lock=1, words=j + 2, err=68)
        await scenario(dv, p, s, bad(rng, [j, j + 1, j + 2, j + 3]), j + 50, "失锁后重新锁定再走 44 个字", lock=1, words=j + 46, err=68)
        # 重新锁定后误码照常精确计入
        tb = bad(rng, [j, j + 1, j + 2, j + 3]) + [(j + 20, rand_mask(rng, 9)), (j + 30, rand_mask(rng, 16))]
        await scenario(dv, p, s, tb, j + 50, "重新锁定后再注入 9+16 位", lock=1, words=j + 46, err=68 + 25)
        # 16 位不算坏字：连续 8 个字每字 16 位不失锁
        await scenario(dv, p, s, bad(rng, range(j, j + 8), 16), 40, "连续 8 个字每字 16 位", lock=1, words=38, err=128)
        # 坏、坏、坏、16 位、坏、坏、坏：bad 被 16 位的字清 0，不失锁
        tb = bad(rng, [j, j + 1, j + 2]) + [(j + 3, rand_mask(rng, 16))] + bad(rng, [j + 4, j + 5, j + 6])
        await scenario(dv, p, s, tb, j + 7, "3 坏 + 16 位 + 3 坏", lock=1, words=j + 5, err=6 * 17 + 16)
        # 合并后才超过 16 位：两项 9 + 8 位不重叠，指同一个字
        tb = []
        for k in range(j, j + 4):
            m = rand_mask(rng, 17)
            lo = 0
            bits = [b for b in range(64) if m >> b & 1]
            for b in bits[:9]:
                lo |= 1 << b
            tb += [(k, lo), (k, m ^ lo)]
        await scenario(dv, p, s, tb, j + 4, "每字两项 9+8 位合并成 17 位，连续 4 个字", lock=0, words=j + 2, err=68)
        # 合并后不超过 16 位：两项各 9 位，重叠 1 位，合并后 16 位
        tb = []
        for k in range(j, j + 5):
            m = rand_mask(rng, 17)
            bits = [b for b in range(64) if m >> b & 1]
            a_ = sum(1 << b for b in bits[:9])
            b_ = sum(1 << b for b in bits[8:])
            # a_ 与 b_ 共享 bits[8]：合并后 = bits 去掉 bits[8]，16 位
            tb += [(k, a_), (k, b_)]
        await scenario(dv, p, s, tb, j + 5, "每字两项 9+9 位重叠 1 位、合并 16 位，连续 5 个字", lock=1, words=j + 3, err=80)


@cocotb.test()
async def test_chk_loss__right_after_relock(dut):
    """坏字紧跟在锁定字之后：失锁 → 2 个正确字重新锁定（第 15 个字）→ 紧接着第 16..18 个字 3 个坏字：不失锁（bad 在锁定时为 0）；
    第 16..19 个字 4 个坏字：在第 19 个字失锁（spec 第 6 节：锁定时 bad := 0，连续 4 个坏字才失锁）。"""
    rng = random.Random(20)
    dv = Dut(dut)
    await dv.start()
    j = 10
    for p in range(4):
        s = rand_seed(rng, p)
        loss = bad(rng, range(j, j + 4))
        for n_bad, n, lock in ((3, 40, 1), (3, j + 9, 1), (4, j + 10, 0), (4, 40, 1)):
            tb = loss + bad(rng, range(j + 6, j + 6 + n_bad), rng.randint(17, 40))
            await scenario(dv, p, s, tb, n, f"失锁、重新锁定后紧接着 {n_bad} 个坏字", lock=lock)
            await dv.expect(STATUS, dv.m.status(),
                            f"{NAMES[p]}：重新锁定字（第 {j + 5} 个字）之后紧接 {n_bad} 个 >16 位的坏字、走到第 {n - 1} 个字，"
                            f"lock 应为 {dv.m.chk.lock}（spec 第 6 节：锁定时 bad 清 0，第 4 个坏字才失锁）：")


@cocotb.test()
async def test_chk_loss__heavy(dut):
    """整字翻转（64 位）、5 到 7 个连续坏字、低位坏字（尾部完好）、两次失锁、跨两次走字的坏字：期望值来自 spec 第 6 节的模型。"""
    rng = random.Random(18)
    dv = Dut(dut)
    await dv.start()
    for p in range(4):
        s = rand_seed(rng, p)
        await scenario(dv, p, s, [(k, M64) for k in range(10, 14)], 30, "4 个整字翻转", lock=1, err=256)
        for nb in (5, 6, 7):
            await scenario(dv, p, s, bad(rng, range(10, 10 + nb), rng.randint(17, 64)), 40, f"{nb} 个连续坏字")
            await scenario(dv, p, s, [(k, rng.getrandbits(64 - nbits(p)) | 0x1FFFF) for k in range(10, 10 + nb)], 40,
                           f"{nb} 个连续坏字（只翻低位，尾部 N 位完好）")
        await scenario(dv, p, s, bad(rng, [10, 11, 12, 13, 30, 31, 32, 33], 20), 60, "两次失锁", lock=1, words=12 + 18 + 24)
        # 跨走字：前一次走字最后 2 个坏字，下一次走字前 2 个坏字（检查器状态在走字之间保留）
        await scenario(dv, p, s, bad(rng, [38, 39]), 40, "走字末尾 2 个坏字", lock=1)
        await dv.write(CMD, CMD_INJ_CLEAR)
        for e, k in enumerate((0, 1)):
            await dv.write(INJ_K + e, V | k)
            await dv.write(INJ_MASK + e, rand_mask(rng, 30))
        await dv.walk(2)
        assert dv.m.chk.lock == 0
        await dv.check_state(f"{NAMES[p]} 跨两次走字连续 4 个坏字（应失锁）：")
        await dv.walk(2)
        await dv.check_state(f"{NAMES[p]} 接着 2 个字：第 0、1 个字的注入仍在表中，按模型：")
        await dv.write(CMD, CMD_INJ_CLEAR)
        await dv.walk(10)
        await dv.check_state(f"{NAMES[p]} 清表后 10 个正确字（应重新锁定）：")


@cocotb.test()
async def test_chk_loss__timing(dut):
    """走字中每拍读 STATUS：第 10..13 个字 17 位，第 13 个字（沿 t+14 产生）之前 lock 一直为 1，失锁后第 15 个字重新锁定，t+22 起 lock=1。"""
    rng = random.Random(19)
    dv = Dut(dut)
    await dv.start()
    b = dv.bus
    for p in range(4):
        await dv.write(GEN_CFG, p)
        await dv.write(GEN_SEED, rand_seed(rng, p))
        await dv.write(CHK_CFG, p)
        await dv.write(CMD, CMD_CLR_CNT | CMD_INJ_CLEAR)
        await dv.walk(5)  # 锁定
        for e, k in enumerate(range(10, 14)):
            await dv.write(INJ_K + e, V | k)
            await dv.write(INJ_MASK + e, rand_mask(rng, 17))
        n = 60
        t = await b.write(WALK_N, n)
        log = await b.read_many_se([STATUS] * 50)
        for se, v in log:
            if se <= t + 14:
                assert v & ST_LOCK, f"{NAMES[p]}：沿 {se}（t+{se - t}）lock=0；第 4 个坏字（第 13 个字）沿 t+14 才产生，之前不能失锁"
            if se >= t + 22:
                assert v & ST_LOCK, f"{NAMES[p]}：沿 {se}（t+{se - t}）lock=0；失锁后第 2 个正确字（第 15 个字，沿 t+16 产生）的锁定在 t+22 起应可读"
        await b.stream_until(STATUS, done_cond, limit=100)
        dv.m.walk(n)
        await dv.check_state(f"{NAMES[p]} 走字中失锁再锁定：")
        # 同样的注入，走字结束在第 4 个坏字：完成后 lock=0（不依赖每拍读到的那一段）
        await dv.write(CMD, CMD_INJ_CLEAR)
        await dv.walk(3)
        for e, k in enumerate(range(10, 14)):
            await dv.write(INJ_K + e, V | k)
            await dv.write(INJ_MASK + e, rand_mask(rng, 17))
        await dv.walk(14)
        assert dv.m.chk.lock == 0
        await dv.check_state(f"{NAMES[p]} 走字结束在第 4 个坏字：")
