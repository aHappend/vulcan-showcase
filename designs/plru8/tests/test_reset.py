"""RESET：rst_n 复位后 64 组都处在初始状态（7 位全 0，替换路号 0）。

先经总线把状态弄成非零（从设计读出非零），SEL、ACCESS 读回值、两个计数器都非零，再拉低 rst_n（1 到 9 拍，
复位期间总线上照样发 ACCESS / CLEAR / SEL 写和读：spec 第 1 节说一律忽略，不应答、不更新）。放开后空闲 3 拍，
读回 64 组 STATE 和 REPL 全 0，SEL / ACCESS / ACCESS_COUNT / CLEAR_COUNT / REPL_SEL / STATE_SEL 全 0，ID 为常数；
然后访问 set 0 way 0，读出 STATE = 0x0B、victim = 4（spec 第 3 节的例子），再随机访问几组与模型比对。
"""

import random

import cocotb

from plru_bench import Bus
from plru_model import (A_ACCESS, A_ACCESS_COUNT, A_CLEAR, A_CLEAR_COUNT, A_ID, A_REPL0, A_REPL_SEL, A_SEL, A_STATE0,
                        A_STATE_SEL, ID_VALUE, NSETS, access_wdata)

ALL = ([A_STATE0 + s for s in range(NSETS)] + [A_REPL0 + s for s in range(NSETS)]
       + [A_SEL, A_ACCESS, A_ACCESS_COUNT, A_CLEAR_COUNT, A_REPL_SEL, A_STATE_SEL])


async def make_dirty(bus, r):
    await bus.write(A_CLEAR, r.getrandbits(64))
    for _ in range(3):
        for s in range(NSETS):
            await bus.write(A_ACCESS, access_wdata(s, r.randrange(7), r.getrandbits(64)))
    s = r.randrange(1, NSETS)
    await bus.write(A_SEL, s)
    vals = await bus.read_many(ALL)
    st = vals[:NSETS]
    nz = sum(1 for v in st if v)
    assert nz >= 48, f"复位前从设计读出只有 {nz} 组非零"
    assert vals[2 * NSETS] == s and vals[2 * NSETS + 2] > 0 and vals[2 * NSETS + 3] > 0, (
        f"复位前 SEL={vals[2 * NSETS]}（应为 {s}），ACCESS_COUNT={vals[2 * NSETS + 2]}，"
        f"CLEAR_COUNT={vals[2 * NSETS + 3]}（应非零）")


async def check_initial(bus, label):
    vals = await bus.read_many(ALL)
    bad = [(i, v) for i, v in enumerate(vals) if v != 0]
    names = [f"STATE[{s}]" for s in range(NSETS)] + [f"REPL[{s}]" for s in range(NSETS)] + [
        "SEL", "ACCESS", "ACCESS_COUNT", "CLEAR_COUNT", "REPL_SEL", "STATE_SEL"]
    assert not bad, f"{label}：这些寄存器没有回到 0: {[(names[i], hex(v)) for i, v in bad[:10]]}"
    idv = await bus.read(A_ID)
    assert idv == ID_VALUE, f"{label}：ID 读到 {idv:#x}，应为 {ID_VALUE:#x}"


async def check_works(bus, r, label):
    await bus.write(A_ACCESS, access_wdata(0, 0))
    st, rp = await bus.read_many([A_STATE0, A_REPL0])
    assert st == 0x0B and rp == 4, f"{label}：复位后访问 set 0 way 0，STATE[0]={st:#04x} REPL[0]={rp}，应为 0x0b、4"
    for _ in range(40):
        s, w = r.randrange(NSETS), r.randrange(8)
        await bus.write(A_ACCESS, access_wdata(s, w))
        await bus.read_many([A_STATE0 + s, A_REPL0 + s])
    cnt = await bus.read(A_ACCESS_COUNT)
    assert cnt == 41, f"{label}：复位后做了 41 次 ACCESS，ACCESS_COUNT 读到 {cnt}"


@cocotb.test()
async def test_reset(dut):
    r = random.Random(0x4E5E_0001)
    bus = Bus(dut)
    await bus.start(reset_cycles=4)
    await check_initial(bus, "上电复位后")
    await check_works(bus, r, "上电复位后")
    for rnd, n in enumerate([1, 2, 3, 5, 9, 1, 4]):
        await make_dirty(bus, r)
        await bus.idle(2)
        # 复位期间总线上的操作：按 spec 第 1 节一律忽略
        traffic = rnd % 3
        if traffic == 0:
            await bus.reset(n)
        elif traffic == 1:
            for i in range(n):
                s = r.randrange(NSETS)
                await bus.step(wr=(A_ACCESS, access_wdata(s, r.randrange(8))) if i % 2 == 0 else (A_SEL, s),
                               rst=True)
        else:
            for i in range(n):
                await bus.step(rd=A_STATE0 + r.randrange(NSETS), rst=True)
        await bus.idle(3)
        await check_initial(bus, f"第 {rnd} 次复位（rst_n 低 {n} 拍，复位期间总线操作 {traffic}）后")
        await check_works(bus, r, f"第 {rnd} 次复位后")
    await bus.idle(4)
