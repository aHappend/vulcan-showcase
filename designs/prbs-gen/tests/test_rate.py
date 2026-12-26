"""RATE：每拍一个字；走 N 个字从命令被接受的沿 t 起不超过 N+16 拍完成（合同），完成沿 f 在 t+N+1..t+N+12（spec 第 4 节）。

完成沿的量法：从沿 t+1 起每拍读一次 STATUS（读在沿 e 采到就返回 S(e)），第一个读到 busy=0、done=1 的采样沿就是 f。
“每拍一个字”的量法：每拍读一次 GEN_WORDS，S(e) 中应等于 min(N, e−t)（spec 第 4 节）。
还测 N=0（什么也不做）、N=1、N 的第 24 位以上置 1（2^24+3 走完；0xFFFFFFFF 走过 2^24 拍后读 GEN_WORDS 精确值再 ABORT）、
以及 ABORT 的各个边界（spec 第 4 节）。
"""
import random

import cocotb

from prbs_bench import Dut, done_cond, rand_seed, rand_mask
from prbs_model import *  # noqa: F401,F403

METRICS = {}


def check_status_log(log, t, f, n, what):
    for se, v in log:
        if se < f:
            assert v & ST_BUSY and not v & ST_DONE and not v & ST_ABORTED, (
                f"{what}走 N={n} 个字（沿 {t} 接受）：沿 {se} 的 STATUS={v:#x}，完成沿 {f} 之前应 busy=1、done=0、aborted=0")
        else:
            assert (v & (ST_BUSY | ST_DONE)) == ST_DONE, (
                f"{what}走 N={n} 个字：完成沿 {f} 之后沿 {se} 的 STATUS={v:#x}，应保持 busy=0、done=1")


def check_bounds(t, f, n, what, lo=1, hi=12):
    d = f - t
    assert d <= n + 16, f"{what}走 N={n} 个字：命令在沿 {t} 被接受，沿 {f} 才读到完成，用了 {d} 拍，合同 RATE 上限 N+16 = {n + 16}"
    assert n + lo <= d <= n + hi, (
        f"{what}走 N={n} 个字：命令在沿 {t} 被接受，完成沿 {f}（t+{d}），spec 第 4 节要求在 t+N+{lo}..t+N+{hi} 之间")


@cocotb.test()
async def test_rate__done_bound(dut):
    """各种 N 的完成沿：busy 在 t+1..f−1 为 1，S(f) 中 busy=0、done=1；f−t ≤ N+16（合同），在 N+1..N+12（spec）。"""
    dv = Dut(dut)
    await dv.start()
    b = dv.bus
    await dv.write(GEN_CFG, 3)
    await dv.write(CHK_CFG, 3)
    over = 0
    for n in (1, 2, 3, 4, 5, 7, 8, 16, 31, 32, 63, 64, 65, 100, 255, 256, 511, 512, 513, 1000, 1023, 1024, 1025, 4097):
        t = await b.write(WALK_N, n)
        found, log = await b.stream_until(STATUS, done_cond, limit=n + 100)
        f = found[0]
        check_bounds(t, f, n, "")
        check_status_log(log, t, f, n, "")
        dv.m.walk(n)
        await dv.check_state(f"N={n} 完成后：")
        over = max(over, f - t - n)
    METRICS["walk_overhead_cycles"] = over


@cocotb.test()
async def test_rate__one_word_per_cycle(dut):
    """每拍读 GEN_WORDS：S(e) = min(N, e−t)，每拍加 1；完成后 GEN_STATE 等于参考模型。"""
    dv = Dut(dut)
    await dv.start()
    b = dv.bus
    rng = random.Random(5)
    for p in range(4):
        await dv.write(GEN_CFG, p)
        await dv.write(GEN_SEED, rand_seed(rng, p))
        for n in (1, 2, 9, 64, 300):
            t = await b.write(WALK_N, n)
            log = await b.read_many_se([GEN_WORDS] * (n + 8))
            for se, v in log:
                want = min(n, se - t)
                assert v == want, (f"{NAMES[p]} 走 N={n} 个字（沿 {t} 接受）：沿 {se} 的 GEN_WORDS={v}，"
                                   f"每拍一个字时应为 min(N, e−t) = {want}")
            await b.stream_until(STATUS, done_cond, limit=200)
            dv.m.walk(n)
            await dv.check_cap(f"{NAMES[p]} N={n}：", capx=False)
            await dv.check_state(f"{NAMES[p]} N={n}：")


@cocotb.test()
async def test_rate__n_zero(dut):
    """WALK_N=0 什么也不做：复位后、完成后、走字进行中都不改任何寄存器、不置任何标志。"""
    dv = Dut(dut)
    await dv.start()
    b = dv.bus
    await b.write(WALK_N, 0)
    log = await b.read_many_se([STATUS] * 20)
    assert all(v == 0 for _, v in log), f"复位后写 WALK_N=0：STATUS 应一直为 0，读到 {[hex(v) for _, v in log]}"
    await dv.expect_regs([WALK_N, GEN_WORDS, GEN_STATE, CAP_COUNT], "复位后写 WALK_N=0：")
    # 完成之后写 0：done 不清、走字不开始
    await dv.walk(5)
    await b.write(WALK_N, 0)
    log = await b.read_many_se([STATUS] * 20)
    want = dv.m.status()
    assert all(v == want for _, v in log), f"走完 5 个字后写 WALK_N=0：STATUS 应保持 {want:#x}，读到 {[hex(v) for _, v in log]}"
    await dv.check_state("走完 5 个字后写 WALK_N=0：")
    await dv.check_cap("写 WALK_N=0 不改采集：", capx=False)
    # 走字中写 0：不置 wr_ignored，不打断、不重启
    t = await b.write(WALK_N, 300)
    await b.goto(t + 10)
    await b.write(WALK_N, 0)
    found, _ = await b.stream_until(STATUS, done_cond, limit=400)
    dv.m.walk(300)
    await dv.check_state("走 300 个字中途写 WALK_N=0：")
    await dv.check_cap("走 300 个字中途写 WALK_N=0：", capx=False)
    # 再走 1 个字（N=1 边界）
    t, f = await dv.walk(1)
    check_bounds(t, f, 1, "")
    await dv.check_state("N=1：")
    await dv.check_cap("N=1：", capx=False)


@cocotb.test()
async def test_rate__high_n(dut):
    """N = 2^24+3 走完（第 24 位）；N = 0xFFFFFFFF 走过 2^24+5 拍后每拍读 GEN_WORDS 精确值，再 ABORT；N = 0x80000003 ABORT。"""
    dv = Dut(dut)
    await dv.start()
    b = dv.bus
    await dv.write(GEN_CFG, 2)
    await dv.write(GEN_SEED, 0x2468AC)
    await dv.write(CHK_CFG, 2)
    await dv.walk(10)  # 检查器锁定
    n = (1 << 24) + 3
    t = await b.write(WALK_N, n)
    await b.skip(n - 30)
    found, log = await b.stream_until(STATUS, done_cond, limit=200)
    f = found[0]
    check_bounds(t, f, n, "")
    check_status_log(log, t, f, n, "")
    dv.m.walk(n)
    await dv.check_state(f"N=2^24+3 完成后：")
    await dv.check_cap("N=2^24+3 的前 512 个字：", capx=False)
    # N = 0xFFFFFFFF：GEN_WORDS 的第 24 位
    await dv.write(GEN_CFG, 3)
    await dv.write(GEN_SEED, 0x13579BDF)
    await dv.write(CHK_CFG, 3)
    await dv.walk(10)
    n = M32
    t = await b.write(WALK_N, n)
    await b.skip((1 << 24) + 5)
    log = await b.read_many_se([GEN_WORDS] * 6 + [STATUS] * 2)
    for se, v in log[:6]:
        assert v == se - t, f"N=0xFFFFFFFF（沿 {t} 接受）：沿 {se} 的 GEN_WORDS={v:#x}，应为 e−t = {se - t:#x}"
    for se, v in log[6:]:
        assert v & ST_BUSY and not v & ST_DONE, f"N=0xFFFFFFFF 走了 {se - t} 拍：STATUS={v:#x}，应 busy=1、done=0"
    a = await b.write(ABORT, 1)
    found, log = await b.stream_until(STATUS, done_cond, limit=100)
    f = found[0]
    assert a + 1 <= f <= a + 12, f"N=0xFFFFFFFF 在沿 {a} ABORT：完成沿 {f}，spec 第 4 节要求在 a+1..a+12 = {a + 1}..{a + 12}"
    dv.m.walk(n, produced=a - t)
    await dv.check_state(f"N=0xFFFFFFFF 在第 {a - t} 个字处 ABORT 后：")
    await dv.check_cap("N=0xFFFFFFFF ABORT 后的前 512 个字：", capx=False)
    # N = 0x80000003：最高位置 1
    n = 0x80000003
    t = await b.write(WALK_N, n)
    await b.goto(t + 50)
    a = await b.write(ABORT, 0)
    found, _ = await b.stream_until(STATUS, done_cond, limit=100)
    f = found[0]
    assert a + 1 <= f <= a + 12, f"N=0x80000003 在沿 {a} ABORT：完成沿 {f}，应在 {a + 1}..{a + 12}"
    dv.m.walk(n, produced=50)
    await dv.check_state("N=0x80000003 在第 50 个字处 ABORT 后：")
    await dv.check_cap("N=0x80000003 ABORT 后：", capx=False)


@cocotb.test()
async def test_rate__abort(dut):
    """ABORT 在 a=t+1、t+2、t+10、t+N−1（截短）和 a=t+N、完成之后、空闲时（无效）；已产生的字照常经过注入和检查器。"""
    rng = random.Random(11)
    dv = Dut(dut)
    await dv.start()
    b = dv.bus
    await dv.write(GEN_CFG, 1)
    await dv.write(GEN_SEED, 0x1D2C)
    await dv.write(CHK_CFG, 1)
    await dv.walk(3)  # 锁定
    # 注入：第 5 个字和第 700 个字各 7 位（被截短时第 700 个字不产生、不计数）
    await dv.write(INJ_K + 0, (1 << 32) | 5)
    await dv.write(INJ_MASK + 0, rand_mask(rng, 7))
    await dv.write(INJ_K + 1, (1 << 32) | 700)
    await dv.write(INJ_MASK + 1, rand_mask(rng, 7))
    n = 1000
    for off in (1, 2, 10, 600, 701, n - 1, n, n + 30):
        await dv.write(CMD, CMD_CLR_CNT)
        t = await b.write(WALK_N, n)
        await b.goto(t + off)
        a = await b.write(ABORT, rng.getrandbits(64))
        found, log = await b.stream_until(STATUS, done_cond, limit=n + 100)
        f = found[0]
        if off < n:
            assert a + 1 <= f <= a + 12, f"N={n} 在沿 a=t+{off} ABORT：完成沿 t+{f - t}，spec 第 4 节要求在 a+1..a+12"
            k = off
        else:
            if off == n:  # a = t+N：还在 busy，ABORT 无效，完成沿照常
                check_bounds(t, f, n, f"ABORT 在 t+{off}（无效）：")
            k = n
        dv.m.walk(n, produced=k)
        await dv.check_state(f"N={n}、ABORT 在 t+{off}（产生 {k} 个字）：")
        await dv.check_cap(f"N={n}、ABORT 在 t+{off}：", capx=True)
        assert (await b.read(STATUS)) & ST_WRIGN == 0, "ABORT 的写不应置 wr_ignored（spec 第 5 节）"
    # 空闲时 ABORT：没有效果，done / aborted 不变
    await dv.write(CMD, CMD_CLR_CNT)
    t = await b.write(WALK_N, 20)
    await b.goto(t + 4)
    await b.write(ABORT, 1)
    await b.stream_until(STATUS, done_cond, limit=100)
    dv.m.walk(20, produced=4)
    for _ in range(3):
        await b.write(ABORT, 1)
        await dv.check_state("空闲时写 ABORT（上一次走字被截短，aborted 应保持 1）：")
    # 下一次走字从截短后的状态继续，并在接受沿清 done、aborted
    t = await b.write(WALK_N, 30)
    log = await b.read_many_se([STATUS] * 3)
    for se, v in log:
        assert v & ST_BUSY and not v & (ST_DONE | ST_ABORTED), f"新走字（沿 {t} 接受）后沿 {se} 的 STATUS={v:#x}，应 busy=1、done=0、aborted=0"
    await b.stream_until(STATUS, done_cond, limit=100)
    dv.m.walk(30)
    await dv.check_state("截短之后的下一次走字：")
    await dv.check_cap("截短之后的下一次走字（首尾相接）：")
