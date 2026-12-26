"""ISOL：对任意一组的访问不改变其他 63 组的 7 位状态（逐位比对）。

基准是非零、尽量各不相同的状态（spec 第 7 节）：每一轮先用随机访问把 64 组弄成非零状态（至少 48 种不同值），
再从设计读出 64 组 STATE 作快照；然后访问某一组 s 的某一路 w，下一拍起背靠背读回 64 组 STATE，
其他 63 组必须与快照逐位相同，s 组必须等于模型。
- test_isol：64 组 x 8 路全部做（512 次），每 8 次重新打乱基准。
- test_isol__sel：同样的比对，读回经 SEL + STATE_SEL（另一条读路径），64 组各 2 路。
"""

import random

import cocotb

from plru_bench import Bus
from plru_model import A_ACCESS, A_CLEAR, A_SEL, A_STATE0, A_STATE_SEL, NSETS, access, access_wdata


async def baseline(bus, r):
    """把 64 组弄成非零、尽量各不相同的状态；返回从设计读出的快照。"""
    for _ in range(50):
        for s in range(NSETS):
            if bus.m.state[s] == 0 or r.random() < 0.3:
                await bus.write(A_ACCESS, access_wdata(s, r.randrange(8)))
        st = bus.m.state
        if all(st) and len(set(st)) >= 48:
            break
    snap = await bus.read_many([A_STATE0 + s for s in range(NSETS)])
    zeros = [s for s in range(NSETS) if snap[s] == 0]
    assert not zeros, f"基准里有状态为 0 的组 {zeros}（模型说应非零）"
    return snap


def compare(snap, after, s, w, want_s, how):
    bad = [(x, snap[x], after[x]) for x in range(NSETS) if x != s and after[x] != snap[x]]
    assert not bad, (f"访问 set {s} way {w} 之后，其他组的 STATE 变了（组, 之前, 之后）: "
                     f"{[(x, hex(a), hex(b)) for x, a, b in bad[:8]]}（共 {len(bad)} 组，读法 {how}）")
    assert after[s] == want_s, (f"访问 set {s} way {w}：STATE[{s}] 由 {snap[s]:#04x} 应变为 {want_s:#04x}，"
                                f"读到 {after[s]:#04x}（读法 {how}）")


@cocotb.test()
async def test_isol(dut):
    r = random.Random(0x150_0001)
    bus = Bus(dut)
    await bus.start()
    await bus.write(A_CLEAR, 0)
    trials = [(s, w) for s in range(NSETS) for w in range(8)]
    r.shuffle(trials)
    changed = 0
    snap = None
    for i, (s, w) in enumerate(trials):
        if i % 8 == 0:
            snap = await baseline(bus, r)
        want_s = access(snap[s], w)
        changed += want_s != snap[s]
        await bus.write(A_ACCESS, access_wdata(s, w, r.getrandbits(64)))
        after = await bus.read_many([A_STATE0 + x for x in range(NSETS)])
        compare(snap, after, s, w, want_s, "STATE[s]")
        snap = after
    assert changed > 300, f"激励自检：只有 {changed}/512 次访问改变了被访问组的状态"
    await bus.idle(4)


@cocotb.test()
async def test_isol__sel(dut):
    r = random.Random(0x150_0002)
    bus = Bus(dut)
    await bus.start()
    for s in range(NSETS):
        for w in r.sample(range(8), 2):
            snap = await baseline(bus, r)
            want_s = access(snap[s], w)
            await bus.write(A_ACCESS, access_wdata(s, w))
            after = []
            for x in range(NSETS):
                await bus.write(A_SEL, x)
                after.append(await bus.read(A_STATE_SEL))
            compare(snap, after, s, w, want_s, "SEL+STATE_SEL")
    await bus.idle(4)
