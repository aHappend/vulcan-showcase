"""ERR：越界启动被拒、忙时启动被忽略，单元不挂死、已有结果不坏，之后合法段算对（spec 4.1、4.3）。

“忙时”的写只放在被接受的 START 之后**紧跟的那一拍**：spec 只保证那一拍 BUSY=1（CYCLES≥1，
完成至多 LEN+64 拍，没有下界），所以这些写在任何合乎 spec 的设计上都是忙时到达的。
期望的哈希来自 tests/mmh3_ref.py。
"""

import random

import cocotb

from mmh3_bus import (BUSY, CLR_ERR, CONTROL, COUNT, CYCLES, DATA0, DONE, ERR, HASH, IGN_COUNT, LEN,
                      REJ_COUNT, SEED, START, STATUS, Bus)
from mmh3_ref import murmur3_x86_32, pack_words, selfcheck

TOP = "murmur3"
METRICS = {}

selfcheck()

BAD_LENS = [4097, 0x0000000100000005, 0x2000, 0x1001, 0x0001000000001000, 0x8000000000000000,
            0xFFFFFFFFFFFFFFFF, 0x0000000080000000, 4096 + 8192]


def rand_bytes(rng, n):
    return bytes(rng.getrandbits(8) for _ in range(n))


def pad8(rng):
    return bytes(rng.randrange(1, 256) for _ in range(8))


class State:
    """测试自己记的单元状态（由 spec 推出），每步之后整体核对。"""

    def __init__(self):
        self.status = 0
        self.hash = 0
        self.count = 0
        self.rej = 0
        self.ign = 0
        self.cycles = 0
        self.seed = 0
        self.len = 0


async def check_all(bus, s, ctx):
    for addr, want in ((STATUS, s.status), (HASH, s.hash), (COUNT, s.count), (REJ_COUNT, s.rej),
                       (IGN_COUNT, s.ign), (CYCLES, s.cycles), (SEED, s.seed), (LEN, s.len)):
        await bus.expect(addr, want, ctx)


async def legal(bus, s, rng, L, ctx, seed=None):
    data = rand_bytes(rng, L)
    seed = rng.getrandbits(32) if seed is None else seed
    err = s.status & ERR
    h, cyc = await bus.segment(data, seed, pad=pad8(rng), ctx=ctx, count_before=s.count, err=err)
    s.hash, s.cycles, s.count = h, cyc, s.count + 1
    s.status = DONE | err
    s.seed, s.len = seed, L
    return data, seed


async def start_busy(bus, s, rng, L, ctx, seed=None):
    """装一段合法数据并 START；返回时 START 刚被采样，下一个访问落在“紧跟的那一拍”（BUSY 必为 1）。"""
    data = rand_bytes(rng, L)
    seed = rng.getrandbits(32) if seed is None else seed
    await bus.load(data, seed, pad=pad8(rng))
    s.seed, s.len = seed, L
    await bus.write(CONTROL, START)
    return data, seed, bus.cycle


async def finish(bus, s, data, seed, start_cycle, ctx, err):
    """等这一段完成，核对 STATUS、HASH、CYCLES，并更新状态。"""
    L = len(data)
    st, at = await bus.wait_done(start_cycle, L, ctx)
    assert st == (DONE | err), f"cycle {at}: {ctx}完成后 STATUS = {st:#x}，应为 {DONE | err:#x}"
    want = murmur3_x86_32(data, seed)
    h, at = await bus.read(HASH)
    assert h == want, (
        f"cycle {at}: {ctx}HASH 读得 {h:#018x}，参考模型（LEN={L}、seed={seed:#x}、忙前的数据）为 {want:#018x}")
    cyc, at = await bus.read(CYCLES)
    assert 1 <= cyc <= L + 64, f"cycle {at}: {ctx}CYCLES = {cyc}，应在 1 到 {L + 64} 之间"
    s.hash, s.cycles, s.count, s.status = h, cyc, s.count + 1, DONE | err
    return h


@cocotb.test()
async def test_err(dut):
    bus = Bus(dut)
    bus.start_clock()
    try:
        await bus.reset()
        rng = random.Random(0xE77)
        s = State()
        await check_all(bus, s, "复位后 ")

        # ---- 1. 复位后、从未完成过时的越界启动：拒绝，ERR=1，DONE 仍 0
        await bus.write(LEN, 4097)
        s.len = 4097
        await bus.write(CONTROL, START)
        await bus.expect(STATUS, ERR, "复位后 LEN=4097 START，紧跟的读：")
        s.status, s.rej = ERR, 1
        await check_all(bus, s, "复位后越界启动之后 ")
        await bus.write(CONTROL, CLR_ERR)
        s.status = 0
        await check_all(bus, s, "CLR_ERR 之后 ")

        # ---- 2. 一段合法的
        await legal(bus, s, rng, 1500, "合法段 A ")
        await check_all(bus, s, "合法段 A 之后 ")

        # ---- 3. 各种越界长度：拒绝，ERR 置位，REJ_COUNT 加 1，其余不变；LEN 原样读回
        for n, bad in enumerate(BAD_LENS):
            await bus.write(LEN, bad)
            s.len = bad
            await bus.write(CONTROL, START)
            await bus.expect(STATUS, DONE | ERR, f"LEN={bad:#x} START，紧跟的读：")
            s.status, s.rej = DONE | ERR, s.rej + 1
            await check_all(bus, s, f"越界启动 #{n}（LEN={bad:#x}）之后 ")
            # 不挂死：等足 LEN 上限的时间也不会开始计算
            if n == 0:
                await bus.idle(4096 + 128)
                await check_all(bus, s, "越界启动后空等 4224 拍 ")

        # ---- 4. 同一次写 CLR_ERR|START、LEN 越界：先清后拒，ERR=1
        await bus.write(CONTROL, CLR_ERR | START)
        await bus.expect(STATUS, DONE | ERR, "LEN 越界时 CONTROL=0x3，紧跟的读：")
        s.rej += 1
        await check_all(bus, s, "CONTROL=0x3（越界）之后 ")

        # ---- 5. START=0 的 CONTROL 写（含保留位）什么都不做
        for v in (0x0, 0xFFFFFFFFFFFFFFFC, 0x8):
            await bus.write(CONTROL, v)
            await check_all(bus, s, f"CONTROL={v:#x} 之后 ")

        # ---- 6. ERR=1 时合法启动：接受（不清 ERR），LEN=4096 是合法的上界
        await legal(bus, s, rng, 4096, "ERR=1 时的合法段 LEN=4096 ")
        await check_all(bus, s, "ERR=1 时合法段之后 ")
        await bus.write(CONTROL, CLR_ERR)
        s.status = DONE
        await check_all(bus, s, "CLR_ERR 之后 ")

        # ---- 7. 忙时启动：紧跟 START 那一拍再写 START -> 忽略，只有 IGN_COUNT 加 1
        data, seed, sc = await start_busy(bus, s, rng, 2048, "")
        await bus.write(CONTROL, START)             # 忙时启动
        s.ign += 1
        await finish(bus, s, data, seed, sc, "忙时启动（START 后紧跟 START）：", 0)
        await check_all(bus, s, "忙时启动之后 ")

        # ---- 8. ERR=1 时的忙时启动：ERR 不变
        await bus.write(LEN, 5000)
        await bus.write(CONTROL, START)
        s.rej += 1
        s.status = DONE | ERR
        data, seed, sc = await start_busy(bus, s, rng, 999, "")
        await bus.write(CONTROL, START)
        s.ign += 1
        await finish(bus, s, data, seed, sc, "ERR=1 时忙时启动：", ERR)
        await check_all(bus, s, "ERR=1 时忙时启动之后 ")

        # ---- 9. 忙时 CLR_ERR 照常生效；忙时 CLR_ERR|START：清 ERR，START 被忽略
        data, seed, sc = await start_busy(bus, s, rng, 640, "")
        await bus.write(CONTROL, CLR_ERR)
        await finish(bus, s, data, seed, sc, "忙时 CLR_ERR：", 0)
        await check_all(bus, s, "忙时 CLR_ERR 之后 ")
        await bus.write(LEN, 4097)
        await bus.write(CONTROL, START)
        s.rej += 1
        s.status = DONE | ERR
        s.len = 4097
        data, seed, sc = await start_busy(bus, s, rng, 333, "")
        await bus.write(CONTROL, CLR_ERR | START)
        s.ign += 1
        await finish(bus, s, data, seed, sc, "忙时 CONTROL=0x3：", 0)
        await check_all(bus, s, "忙时 CONTROL=0x3 之后 ")

        # ---- 10. 忙时读 HASH：仍是上一段的哈希
        prev = s.hash
        data, seed, sc = await start_busy(bus, s, rng, 3001, "")
        got, at = await bus.read(HASH)
        assert got == prev, f"cycle {at}: START 后紧跟的读 HASH = {got:#x}，应为上一段的 {prev:#x}"
        await finish(bus, s, data, seed, sc, "忙时读 HASH 那段：", 0)

        # ---- 11. 忙时写 SEED / LEN / DATA 被丢弃：本段不受影响，寄存器保持忙前的值，再算一次也一样
        drops = [
            ("SEED", lambda d, sd, L: (SEED, sd ^ 0x80000001)),
            ("LEN 改成合法的 3", lambda d, sd, L: (LEN, 3)),
            ("LEN 改成越界的 4097", lambda d, sd, L: (LEN, 4097)),
            ("DATA[0]", lambda d, sd, L: (DATA0, pack_words(d)[0] ^ 0xFFFFFFFFFFFFFFFF)),
            ("DATA[末字]", lambda d, sd, L: (DATA0 + (L - 1) // 8, pack_words(d)[-1] ^ 0x0101010101010101)),
        ]
        for name, mk in drops:
            L = rng.randint(1500, 4096)
            data, seed, sc = await start_busy(bus, s, rng, L, "")
            addr, val = mk(data, seed, L)
            await bus.write(addr, val)              # 紧跟 START 的那一拍：忙时写
            h = await finish(bus, s, data, seed, sc, f"忙时写 {name}：", 0)
            await check_all(bus, s, f"忙时写 {name} 之后 ")
            await bus.restart(L, h, f"忙时写 {name} 后不重写再算：")
            s.count += 1
            cyc, at = await bus.read(CYCLES)
            assert 1 <= cyc <= L + 64, f"cycle {at}: 再算那段 CYCLES = {cyc}，应在 1 到 {L + 64} 之间"
            s.cycles = cyc
            await check_all(bus, s, f"忙时写 {name} 后再算之后 ")

        # ---- 12. 之后合法段照常算对：几个边界长度
        for L in (0, 1, 2, 3, 4, 4095, 4096):
            await legal(bus, s, rng, L, "收尾合法段 ")
        await check_all(bus, s, "结束时 ")
        dut._log.info(f"ERR: REJ_COUNT={s.rej} IGN_COUNT={s.ign} COUNT={s.count}")
        METRICS["rejected"] = s.rej
        METRICS["ignored"] = s.ign
    finally:
        bus.stop_clock()
