"""CLEAR：清除命令把 64 组都清回初始状态（7 位全 0，替换路号 0），清除后紧跟的访问和读都按清除后的状态进行。

每一轮都先把 64 组弄成非零（从设计读出非零），SEL、ACCESS 读回值和计数器也非零，再 CLEAR：
- test_clear：CLEAR（wdata 取 0、全 1、随机）后读回 64 组 STATE 和 REPL 全 0、REPL_SEL/STATE_SEL 为 0，
  SEL、ACCESS、ACCESS_COUNT 不变，CLEAR_COUNT 加 1；再访问一组，读出非零状态。
- test_clear__next_cycle：CLEAR 在 t，ACCESS 在 t+1，读在 t+2（被访问组 = access(0, w)，其余 0）；
  CLEAR 在 t、读在 t+1；CLEAR 与同一地址的读同拍（读 0，spec 5.1）；两次 CLEAR 背靠背；
  CLEAR 后 t+1 写 SEL、t+2 读 REPL_SEL / STATE_SEL。随机 400 轮。
"""

import random

import cocotb

from plru_bench import Bus
from plru_model import (A_ACCESS, A_ACCESS_COUNT, A_CLEAR, A_CLEAR_COUNT, A_REPL0, A_REPL_SEL, A_SEL, A_STATE0,
                        A_STATE_SEL, MASK64, NSETS, access, access_wdata, victim)

ALL_STATE = [A_STATE0 + s for s in range(NSETS)]
ALL_REPL = [A_REPL0 + s for s in range(NSETS)]


async def make_dirty(bus, r, min_nonzero=56):
    for _ in range(20):
        for s in range(NSETS):
            if bus.m.state[s] == 0 or r.random() < 0.2:
                await bus.write(A_ACCESS, access_wdata(s, r.randrange(7), r.getrandbits(64)))
        if bus.m.nonzero_sets() >= min_nonzero and any(victim(x) for x in bus.m.state):
            break
    await bus.write(A_SEL, r.randrange(1, NSETS))
    vals = await bus.read_many(ALL_STATE)
    nz = sum(1 for v in vals if v)
    assert nz >= min_nonzero, f"清除前从设计读出只有 {nz} 组非零（台架期望 ≥ {min_nonzero}）"
    return vals


@cocotb.test()
async def test_clear(dut):
    r = random.Random(0xC1EA_0001)
    bus = Bus(dut)
    await bus.start()
    for rnd, wd in enumerate([0, MASK64, 0x5] + [r.getrandbits(64) for _ in range(9)]):
        await make_dirty(bus, r)
        sel, last = bus.m.sel, bus.m.last
        acnt, ccnt = await bus.read_many([A_ACCESS_COUNT, A_CLEAR_COUNT])
        await bus.write(A_CLEAR, wd)
        st = await bus.read_many(ALL_STATE)
        rp = await bus.read_many(ALL_REPL)
        bad = [s for s in range(NSETS) if st[s] != 0 or rp[s] != 0]
        assert not bad, (f"第 {rnd} 轮 CLEAR(wdata={wd:#x}) 之后这些组没清回 0（组, STATE, REPL）: "
                         f"{[(s, hex(st[s]), rp[s]) for s in bad[:8]]}")
        v = await bus.read_many([A_REPL_SEL, A_STATE_SEL, A_SEL, A_ACCESS, A_ACCESS_COUNT, A_CLEAR_COUNT])
        assert v[0] == 0 and v[1] == 0, f"第 {rnd} 轮 CLEAR 后 REPL_SEL={v[0]} STATE_SEL={v[1]:#x}，应为 0"
        assert v[2] == sel and v[3] == last, (f"第 {rnd} 轮 CLEAR 不应改 SEL / ACCESS：读到 SEL={v[2]} "
                                              f"ACCESS={v[3]:#x}，之前 SEL={sel} ACCESS={last:#x}")
        assert v[4] == acnt and v[5] == (ccnt + 1) & MASK64, (
            f"第 {rnd} 轮 CLEAR：ACCESS_COUNT {acnt}->{v[4]}（应不变），CLEAR_COUNT {ccnt}->{v[5]}（应加 1）")
        s, w = r.randrange(NSETS), r.randrange(7)
        await bus.write(A_ACCESS, access_wdata(s, w))
        got = await bus.read(A_STATE0 + s)
        assert got == access(0, w) and got != 0, (
            f"第 {rnd} 轮 CLEAR 后访问 set {s} way {w}：STATE 读到 {got:#04x}，应为 {access(0, w):#04x}")
    await bus.idle(4)


@cocotb.test()
async def test_clear__next_cycle(dut):
    r = random.Random(0xC1EA_0002)
    bus = Bus(dut)
    await bus.start()
    counts = {}
    for rnd in range(400):
        if rnd % 4 == 0:
            await make_dirty(bus, r, min_nonzero=48)
        else:
            for s in r.sample(range(NSETS), 24):
                await bus.write(A_ACCESS, access_wdata(s, r.randrange(7)))
        case = r.choice(("access_next", "read_next", "same_cycle_read", "double_clear", "sel_next",
                         "access_next_same_set_twice"))
        counts[case] = counts.get(case, 0) + 1
        s, w = r.randrange(NSETS), r.randrange(7)
        if case == "access_next":
            await bus.write(A_CLEAR, r.getrandbits(64))
            await bus.write(A_ACCESS, access_wdata(s, w))
            a = r.choice((A_STATE0 + s, A_REPL0 + s))
            got = await bus.read(a)
            want = access(0, w) if a >= A_STATE0 else victim(access(0, w))
            assert got == want, f"CLEAR、下一拍 ACCESS(set {s}, way {w})、再下一拍读 {a:#x}：读到 {got:#x}，应为 {want:#x}"
            other = (s + r.randrange(1, NSETS)) % NSETS
            got = await bus.read(A_STATE0 + other)
            assert got == 0, f"CLEAR 后只访问了 set {s}，set {other} 的 STATE 读到 {got:#x}，应为 0"
        elif case == "read_next":
            await bus.write(A_CLEAR, r.getrandbits(64))
            await bus.read_many([A_STATE0 + s, A_REPL0 + s, A_CLEAR_COUNT])
        elif case == "same_cycle_read":
            await bus.step(rd=A_CLEAR, wr=(A_CLEAR, r.getrandbits(64)))   # 同拍读 CLEAR：读出 0，清除照常
            await bus.read_many([A_STATE0 + s, A_REPL0 + (s ^ 1)])
        elif case == "double_clear":
            await bus.write(A_CLEAR, r.getrandbits(64))
            await bus.write(A_CLEAR, r.getrandbits(64))
            await bus.write(A_ACCESS, access_wdata(s, w))
            await bus.read_many([A_STATE0 + s, A_CLEAR_COUNT])
        elif case == "sel_next":
            await bus.write(A_CLEAR, r.getrandbits(64))
            await bus.write(A_SEL, s)
            await bus.read_many([A_REPL_SEL, A_STATE_SEL])
            await bus.write(A_ACCESS, access_wdata(s, w))
            await bus.read_many([A_STATE_SEL, A_REPL_SEL])
        else:
            await bus.write(A_CLEAR, r.getrandbits(64))
            await bus.write(A_ACCESS, access_wdata(s, w))
            await bus.write(A_ACCESS, access_wdata(s, victim(access(0, w))))
            got = await bus.read(A_STATE0 + s)
            want = access(access(0, w), victim(access(0, w)))
            assert got == want, f"CLEAR 后背靠背两次 ACCESS set {s}：STATE 读到 {got:#x}，应为 {want:#x}"
    dut._log.info(f"test_clear__next_cycle 各情形次数: {counts}，CLEAR_COUNT={bus.m.ccount}")
    await bus.idle(4)
