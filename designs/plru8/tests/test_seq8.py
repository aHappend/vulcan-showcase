"""SEQ8：任意一组清除后，连续 8 次“读替换路号、再访问这一路”读出 0,4,2,6,1,5,3,7，第 9 次读出 0；64 组都验证。

期望值写死（plru_model.SEQ8，用户确认的值，不由模型算出）；台架另外把每次读与参考模型比对。
- test_seq8：64 组逐组做。每组先把全部 64 组弄脏（随机访问，读出非零），CLEAR，再把其余 63 组弄脏，
  然后对这一组按读回的路号访问（读 REPL[s]，下一拍就写 ACCESS），读 9 次。
- test_seq8__interleaved：CLEAR 后 64 组一步一步交错推进（每步对 64 组各读一次、各访问一次），
  访问紧跟在读的下一拍，最后一步读出 0。
- test_seq8__sel：经 SEL + REPL_SEL 读替换路号（写 SEL 的下一拍就读），64 组逐组做。
"""

import random

import cocotb

from plru_bench import Bus
from plru_model import A_ACCESS, A_CLEAR, A_REPL0, A_REPL_SEL, A_SEL, A_STATE0, NSETS, SEQ8, SEQ8_NINTH, access_wdata

EXPECT = list(SEQ8) + [SEQ8_NINTH]   # 9 次读出的值：0,4,2,6,1,5,3,7,0


async def dirty(bus, r, sets):
    for s in sets:
        for _ in range(r.randrange(1, 4)):
            await bus.write(A_ACCESS, access_wdata(s, r.randrange(7)))   # 路号 < 7：清零组访问后一定非零
    states = await bus.read_many([A_STATE0 + s for s in sets])
    zero = [s for s, v in zip(sets, states) if v == 0]
    return zero


@cocotb.test()
async def test_seq8(dut):
    r = random.Random(0x5E08_0001)
    bus = Bus(dut)
    await bus.start()
    for s in range(NSETS):
        await dirty(bus, r, list(range(NSETS)))
        nz = bus.m.nonzero_sets()
        assert nz >= 32, f"set {s}: 清除前只有 {nz} 组状态非零，激励没把状态弄脏"
        await bus.write(A_CLEAR, r.getrandbits(64))
        others = [x for x in range(NSETS) if x != s]
        r.shuffle(others)
        await dirty(bus, r, others[:r.randrange(8, 63)])
        got = []
        for k in range(9):
            v = await bus.read(A_REPL0 + s)
            got.append(v)
            assert v == EXPECT[k], (f"set {s}: 清除后第 {k + 1} 次读 REPL[{s}] 得 {v}，期望 {EXPECT[k]}；"
                                    f"到此为止读出 {got}，应为 {EXPECT}")
            if k < 8:
                await bus.write(A_ACCESS, access_wdata(s, v))
    await bus.idle(4)


@cocotb.test()
async def test_seq8__interleaved(dut):
    r = random.Random(0x5E08_0002)
    bus = Bus(dut)
    await bus.start()
    for rnd in range(3):
        await dirty(bus, r, list(range(NSETS)))
        await bus.write(A_CLEAR, 0 if rnd == 0 else r.getrandbits(64))
        order = list(range(NSETS))
        for k in range(9):
            r.shuffle(order)
            # 每组：读 REPL[s]，下一拍就访问写死的第 k 个路号（与读的应答重叠）
            for s in order:
                await bus.step(rd=A_REPL0 + s)
                if k < 8:
                    await bus.write(A_ACCESS, access_wdata(s, EXPECT[k], r.getrandbits(64)))
            await bus.drain()
            vals = await bus.read_many([A_REPL0 + s for s in range(NSETS)])
            want = EXPECT[k + 1] if k < 8 else EXPECT[8]
            bad = [(s, v) for s, v in enumerate(vals) if v != want]
            assert not bad, (f"第 {rnd} 轮，第 {k + 1} 次访问之后各组的替换路号应为 {want}，"
                             f"不符的（组, 读出）: {bad[:8]}")
    await bus.idle(4)


@cocotb.test()
async def test_seq8__sel(dut):
    r = random.Random(0x5E08_0003)
    bus = Bus(dut)
    await bus.start()
    for s in range(NSETS):
        await dirty(bus, r, [s] + r.sample(range(NSETS), 8))
        await bus.write(A_CLEAR, r.getrandbits(64))
        await bus.write(A_SEL, s)
        got = []
        for k in range(9):
            v = await bus.read(A_REPL_SEL)
            got.append(v)
            assert v == EXPECT[k], (f"set {s}（经 SEL/REPL_SEL）：清除后第 {k + 1} 次读得 {v}，期望 {EXPECT[k]}；"
                                    f"到此为止读出 {got}")
            if k < 8:
                await bus.write(A_ACCESS, access_wdata(s, v))
        await bus.write(A_SEL, (s + 1) % NSETS)
        v = await bus.read(A_REPL_SEL)   # 别的组刚清除后没被访问：0（除非被弄脏过，台架按模型比对）
    await bus.idle(4)
