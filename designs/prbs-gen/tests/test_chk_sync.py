"""CHK_SYNC：检查器同步（合同 CHK_SYNC，spec 第 6 节）。

- 同多项式、任意非零种子、任意相位：RESYNC 之后的前 4 个字之内锁定（合同）；按 spec 第 6 节的规则，第 1 个字锁定：
  RESYNC 后走 1 个字 lock=0，再走 1 个字 lock=1，CHK_WORDS = N−2、ERR_CNT 不变。
- 走字中每拍读 STATUS：第 i 个字的效果在 S(e)、e ≥ t+i+7 时一定到位，e ≤ t+i+1 时一定还没有（spec 第 6 节），
  所以 lock 在 t+1、t+2 为 0，在 t+8 起一直为 1（合同的“第 4 个字被检查后的下一拍可读”也落在其中）。
- 其他三种多项式的序列、全 0 和全 1 的常数字：永不锁定（lock=0，CHK_WORDS 不变）。
"""
import random

import cocotb

from prbs_bench import Dut, done_cond, rand_seed
from prbs_model import *  # noqa: F401,F403


def seeds_for(rng, p):
    n = nbits(p)
    return [1, 1 << (n - 1), smask(p), rand_seed(rng, p), rand_seed(rng, p), rand_seed(rng, p)]


@cocotb.test()
async def test_chk_sync(dut):
    rng = random.Random(4)
    dv = Dut(dut)
    await dv.start()
    for p in range(4):
        await dv.write(GEN_CFG, p)
        await dv.write(CHK_CFG, p)
        for seed in seeds_for(rng, p):
            await dv.write(GEN_SEED, seed)
            # 任意相位：先走随机个字（检查器随便处于什么状态）
            await dv.walk(rng.randrange(1, 3000))
            await dv.write(CMD, CMD_RESYNC | CMD_CLR_CNT)
            await dv.expect(STATUS, dv.m.status(), f"{NAMES[p]} RESYNC 之后：")
            await dv.walk(4)
            st = await dv.bus.read(STATUS)
            assert st & ST_LOCK, f"{NAMES[p]} 种子 {seed:#x}：RESYNC 后收到 4 个正确的字，STATUS={st:#x}，合同要求 4 个字之内锁定"
            await dv.check_state(f"{NAMES[p]} 种子 {seed:#x} RESYNC 后 4 个字（CHK_WORDS 应为 2）：")
            # spec 的确定行为：第 0 个字成候选，第 1 个字锁定
            await dv.write(CMD, CMD_RESYNC)
            await dv.walk(1)
            await dv.check_state(f"{NAMES[p]} 种子 {seed:#x} RESYNC 后 1 个字（应未锁定）：")
            await dv.walk(1)
            await dv.check_state(f"{NAMES[p]} 种子 {seed:#x} RESYNC 后第 2 个字（spec：第 1 个字锁定）：")
            await dv.walk(37)
            await dv.check_state(f"{NAMES[p]} 锁定后再走 37 个字（CHK_WORDS +37、ERR_CNT 不变）：")


@cocotb.test()
async def test_chk_sync__timing(dut):
    """走字中每拍读 STATUS：lock 在 t+1、t+2 为 0（第 1 个字的效果不早于 t+3），在 t+8 起为 1（不晚于 t+1+1+6）。"""
    rng = random.Random(41)
    dv = Dut(dut)
    await dv.start()
    b = dv.bus
    for p in range(4):
        await dv.write(GEN_CFG, p)
        await dv.write(GEN_SEED, rand_seed(rng, p))
        await dv.write(CHK_CFG, p)
        await dv.walk(rng.randrange(5, 200))
        await dv.write(CMD, CMD_RESYNC | CMD_CLR_CNT)
        n = 100
        t = await b.write(WALK_N, n)
        log = await b.read_many_se([STATUS] * 40)
        for se, v in log:
            if se <= t + 2:
                assert not v & ST_LOCK, f"{NAMES[p]} RESYNC 后走字（沿 {t} 接受）：沿 {se} 已 lock=1，第 1 个字在沿 t+2 才产生，不能这么早"
            elif se >= t + 8:
                assert v & ST_LOCK, (f"{NAMES[p]} RESYNC 后走字（沿 {t} 接受）：沿 {se}（t+{se - t}）lock=0；"
                                     "第 1 个字（沿 t+2 产生）的锁定在 t+8 起应已可读（spec 第 6 节）")
        await b.stream_until(STATUS, done_cond, limit=200)
        dv.m.walk(n)
        await dv.check_state(f"{NAMES[p]}：")


@cocotb.test()
async def test_chk_sync__other_poly(dut):
    """发生器与检查器多项式不同（12 种组合），各 3 个种子、每次 20,000 个字：lock=0、CHK_WORDS=0、ERR_CNT=0。"""
    rng = random.Random(42)
    dv = Dut(dut)
    await dv.start()
    b = dv.bus
    for pg in range(4):
        for pc in range(4):
            if pg == pc:
                continue
            for s in range(3):
                await dv.write(GEN_CFG, pg)
                await dv.write(GEN_SEED, rand_seed(rng, pg))
                await dv.write(CHK_CFG, pc)
                await dv.write(CMD, CMD_CLR_CNT | CMD_INJ_CLEAR)
                if s == 0:
                    # 每拍读 STATUS 看有没有短暂锁定
                    t = await b.write(WALK_N, 300)
                    log = await b.read_many_se([STATUS] * 310)
                    for se, v in log:
                        assert not v & ST_LOCK, f"检查器 {NAMES[pc]} 收到 {NAMES[pg]} 的序列：沿 {se}（t+{se - t}）lock=1，应永不锁定"
                    await b.stream_until(STATUS, done_cond, limit=100)
                    dv.m.walk(300)
                await dv.walk(20000, limit=200)
                assert dv.m.chk.words == 0 and not dv.m.chk.lock
                await dv.check_state(f"检查器 {NAMES[pc]} 收到 {NAMES[pg]} 的序列（应永不锁定）：")


@cocotb.test()
async def test_chk_sync__constant(dut):
    """常数字：发生器种子 0（PRBS7 全 0 字，PRBS15/23/31 全 1 字）送进四种检查器，各 5,000 个字永不锁定；之后正常序列能锁定。"""
    dv = Dut(dut)
    await dv.start()
    b = dv.bus
    for pg, what in ((0, "全 0"), (1, "全 1")):
        for pc in range(4):
            await dv.write(GEN_CFG, pg)
            await dv.write(GEN_SEED, 0)
            await dv.write(CHK_CFG, pc)
            await dv.write(CMD, CMD_CLR_CNT | CMD_INJ_CLEAR)
            t = await b.write(WALK_N, 100)
            log = await b.read_many_se([STATUS] * 110)
            for se, v in log:
                assert not v & ST_LOCK, f"检查器 {NAMES[pc]} 收到{what}的常数字：沿 {se}（t+{se - t}）lock=1，应永不锁定"
            await b.stream_until(STATUS, done_cond, limit=100)
            dv.m.walk(100)
            await dv.walk(5000)
            await dv.check_state(f"检查器 {NAMES[pc]} 收到{what}的常数字：")
            # 正样本：同多项式的正常序列能锁定
            await dv.write(GEN_CFG, pc)
            await dv.write(GEN_SEED, 0x5555555)
            await dv.walk(6)
            await dv.check_state(f"检查器 {NAMES[pc]} 收完常数字后收到同多项式的正常序列：")
    # 用注入把锁定窗口外的字翻成常数：全 1 字（PRBS7 检查器，未取反）
    await dv.write(GEN_CFG, 0)
    await dv.write(GEN_SEED, 0x7F)
    await dv.write(CHK_CFG, 0)
    await dv.write(CMD, CMD_CLR_CNT | CMD_INJ_CLEAR)
    words, _ = words_from(0, 0x7F, 40)
    for e in range(40):
        await dv.write(INJ_K + e, (1 << 32) | e)
        await dv.write(INJ_MASK + e, words[e] ^ M64)  # 送进检查器的字都是全 1
    await dv.walk(40)
    await dv.check_cap("注入成全 1 的字：", capx=True)
    await dv.check_state("PRBS7 检查器收到 40 个全 1 字（应永不锁定）：")


@cocotb.test()
async def test_chk_sync__after_reset(dut):
    """复位等同于 RESYNC（spec 第 6 节）：复位前 PRBS7 种子 0x7F 走满 127 个字（复位前最后一个回环字的下一个字，正好是复位后
    从 0x7F 起的第一个字），复位后不发 RESYNC 直接走 1 个字：lock 应为 0（复位前留在流水里的字不能成为候选）；再走 1 个字：lock=1。"""
    dv = Dut(dut)
    await dv.start()
    for low in (1, 2, 5):
        for pre_walk in ((127,), (100, 27), (254,)):
            await dv.write(GEN_CFG, 0)
            await dv.write(GEN_SEED, 0x7F)
            await dv.write(CHK_CFG, 0)
            for n in pre_walk:
                await dv.walk(n)
            assert dv.m.state == 0x7F
            await dv.check_state(f"复位前（PRBS7 走完 {sum(pre_walk)} 个字，GEN_STATE 回到 0x7F）：")
            await dv.reset(low=low)
            await dv.expect_regs([STATUS, CHK_CFG, GEN_STATE, ERR_CNT, CHK_WORDS], f"复位（rst_n 低 {low} 拍）后：")
            await dv.walk(1)
            st = await dv.bus.read(STATUS)
            assert not st & ST_LOCK, (f"复位（rst_n 低 {low} 拍）后不发 RESYNC、只走 1 个字：STATUS={st:#x} 已 lock=1；"
                                      "复位等同于 RESYNC，至少要收到 2 个字才能锁定（复位前流水里的字不能当作收到的字）")
            await dv.check_state(f"复位后走 1 个字：")
            await dv.walk(1)
            await dv.check_state(f"复位后走第 2 个字（应锁定、CHK_WORDS=0）：")
            await dv.walk(10)
            await dv.check_state(f"复位后再走 10 个字：")


@cocotb.test()
async def test_chk_sync__resync_cmd(dut):
    """锁定后 RESYNC（CMD[0]）和写 CHK_CFG（同 P）都让 lock 回到 0，ERR_CNT、CHK_WORDS 不变；再走 2 个字重新锁定。"""
    rng = random.Random(43)
    dv = Dut(dut)
    await dv.start()
    for p in range(4):
        await dv.write(GEN_CFG, p)
        await dv.write(GEN_SEED, rand_seed(rng, p))
        await dv.write(CHK_CFG, p)
        await dv.write(ERR_CNT, 0x1234)
        await dv.walk(50)
        await dv.check_state(f"{NAMES[p]} 锁定：")
        for how, (a, v) in (("CMD.RESYNC", (CMD, CMD_RESYNC)), ("写 CHK_CFG", (CHK_CFG, p))):
            await dv.write(a, v)
            await dv.check_state(f"{NAMES[p]} {how} 之后（lock=0，计数不变）：")
            await dv.walk(1)
            await dv.check_state(f"{NAMES[p]} {how} 后 1 个字：")
            await dv.walk(1)
            await dv.check_state(f"{NAMES[p]} {how} 后 2 个字（应重新锁定）：")
        # 换检查器多项式：同样重新同步，CHK_CFG 读回
        q = (p + 1) % 4
        await dv.write(CHK_CFG, q)
        await dv.expect(CHK_CFG, q)
        await dv.walk(100)
        await dv.check_state(f"检查器换成 {NAMES[q]}、发生器仍是 {NAMES[p]}：")
