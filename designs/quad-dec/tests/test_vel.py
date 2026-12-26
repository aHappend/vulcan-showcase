"""VEL：测速窗口（spec 第 5 节）——START 对齐、16 个完整窗口的带符号净步数、VEL_CNT、VEL_LAST、与读的时刻无关。"""

import random

import cocotb

import qd_model as qm
from qd_bench import new_bench

VB = list(range(qm.VEL_BUF0, qm.VEL_BUF0 + 16))


async def read_vel(b):
    cnt = await b.read(qm.VEL_CNT)
    bufs = [await b.read(a) for a in VB]
    return cnt, bufs


def windows_formula(steps, P, filt, Wv, sgn, D):
    """与模型无关地算：无毛刺无非法、FILT 不变时第 k 步在沿 s+(k+1)P+FILT+3 计数；窗口 k 覆盖 s+k·Wv+1 .. s+(k+1)·Wv。"""
    if Wv == 0:
        return 0, [0] * 16
    nwin = min(16, D // Wv)
    bufs = [0] * 16
    for j in range(steps):
        e = (j + 1) * P + filt + 3
        k = (e - 1) // Wv
        if k < nwin:
            bufs[k] += sgn
    return nwin, [qm.s64(v) for v in bufs]


@cocotb.test()
async def test_vel__windows(dut):
    """多种 Wv（1、2、3、P 的倍数与非倍数、大于运行）、正反转；缓冲与 VEL_CNT 按公式独立核对；运行中逐拍读 VEL_LAST/VEL_CNT。"""
    rng = random.Random(0x7E1001)
    b = await new_bench(dut)
    cases = [(0, 1, 30, 1), (0, 1, 30, 2), (1, 3, 40, 7), (2, 4, 50, 12), (0, 5, 100, 33), (3, 10, 20, 1000),
             (1, 2, 200, 9), (0, 7, 64, 28), (4, 6, 30, 0)]
    for filt, per, steps, wv in cases:
        gdir = rng.randint(0, 1)
        await b.config(ctrl=qm.ctrl_word(0, 0, filt), vel_win=wv, steps=steps, per=per, cfg=qm.cfg_word(gdir),
                       phase=rng.randint(0, 3), glitches=[], illegals=[], init=qm.init_word(rng.getrandbits(32), 1),
                       start=True)
        D = steps * per + filt + 6
        if D < 1200:
            await b.watch(D + 2, [qm.VEL_LAST, qm.VEL_CNT, qm.POS, qm.VEL_BUF0, qm.VEL_BUF0 + 1])
        await b.wait_done()
        cnt, bufs = await read_vel(b)
        wcnt, wbufs = windows_formula(steps, per, filt, wv, -1 if gdir else 1, D)
        tag = f"FILT={filt} PER={per} STEPS={steps} Wv={wv} GDIR={gdir}"
        assert cnt == wcnt, f"{tag}: VEL_CNT {cnt}, want {wcnt} complete windows before D=s+{D}"
        assert bufs == wbufs, f"{tag}: VEL_BUF {[hex(x) for x in bufs]}, want {[hex(x) for x in wbufs]}"
        # 与读的时刻无关：过一段再读一次
        await b.idle(rng.randint(50, 5000))
        cnt2, bufs2 = await read_vel(b)
        assert (cnt2, bufs2) == (cnt, bufs), f"{tag}: velocity buffers changed after done: {cnt2} {bufs2} vs {cnt} {bufs}"
        await b.read(qm.VEL_LAST)


@cocotb.test()
async def test_vel__d_edge(dut):
    """D 沿本身关闭的窗口算进缓冲，D+1 关闭的不算；STEPS=0 的运行记 0；最后不完整的窗口不记。"""
    b = await new_bench(dut)
    for filt, per, steps in ((0, 2, 5), (2, 3, 6), (1, 1, 0), (5, 1, 0)):
        D = steps * per + filt + 6
        for wv, want_cnt in ((D, 1), (D + 1, 0), (max(1, D // 2), 2), (2, min(16, D // 2))):
            await b.config(ctrl=qm.ctrl_word(0, 0, filt), vel_win=wv, steps=steps, per=per, cfg=0, phase=0,
                           glitches=[], illegals=[], init=qm.init_word(0, 1), start=True)
            await b.wait_done()
            cnt = await b.read(qm.VEL_CNT)
            assert cnt == want_cnt, f"FILT={filt} PER={per} STEPS={steps} D=s+{D} Wv={wv}: VEL_CNT {cnt}, want {want_cnt}"
            await read_vel(b)


@cocotb.test()
async def test_vel__mixed_and_saturate(dut):
    """MANUAL 源、发生器忙时：主机写的正反步都进窗口（负的净步数）；超过 16 个窗口时 VEL_CNT 停在 16；非法、POS 写、INIT 不计。"""
    rng = random.Random(0x7E1003)
    b = await new_bench(dut)
    for case in range(6):
        await b.config(ctrl=qm.ctrl_word(1, 0, 0), manual=0, vel_win=rng.choice([5, 9, 16]), steps=200, per=3,
                       cfg=0, phase=0, glitches=[], illegals=[], init=qm.init_word(0, 1), start=True)
        ph = 0
        for i in range(500):
            r = rng.random()
            if r < 0.4:
                ph = (ph + (3 if (i // 20) % 2 else 1)) & 3
                a, bb = qm.GRAY[ph]
                await b.write(qm.MANUAL, a | (bb << 1))
            elif r < 0.45:
                ph = (ph + 2) & 3
                a, bb = qm.GRAY[ph]
                await b.write(qm.MANUAL, a | (bb << 1))
            elif r < 0.48:
                await b.write(qm.POS, rng.getrandbits(32))
            else:
                await b.read(rng.choice([qm.VEL_LAST, qm.VEL_CNT, qm.POS] + VB))
        await b.wait_done()
        cnt, bufs = await read_vel(b)
        assert cnt == 16, f"case {case}: VEL_CNT {cnt} after > 16 windows, want 16"
        assert any(v >> 63 for v in bufs), f"case {case}: no negative window among {[hex(v) for v in bufs]}"
    # 发生器不忙时：窗口照数（VEL_LAST 实时），但不写缓冲
    await b.config(ctrl=qm.ctrl_word(1, 0, 0), vel_win=4)
    for i in range(200):
        if i % 3 == 0:
            ph = (ph + 1) & 3
            a, bb = qm.GRAY[ph]
            await b.write(qm.MANUAL, a | (bb << 1))
        else:
            await b.read(qm.VEL_LAST)
    cnt2, bufs2 = await read_vel(b)
    assert (cnt2, bufs2) == (cnt, bufs), "velocity buffers changed while the generator was not busy"


@cocotb.test()
async def test_vel__win_write(dut):
    """不忙时写 VEL_WIN：该沿 wc、net 清 0、不关窗；忙时写被忽略；VEL_WIN 读回 25 位。"""
    rng = random.Random(0x7E1004)
    b = await new_bench(dut)
    await b.config(ctrl=qm.ctrl_word(1, 0, 0), manual=0, init=qm.init_word(0, 1))
    ph = 0
    for i in range(1500):
        r = rng.random()
        if r < 0.05:
            await b.write(qm.VEL_WIN, rng.choice([1, 2, 3, 5, 8, 0, 0x1FFFFFF, (1 << 25) | 4]))
        elif r < 0.4:
            ph = (ph + rng.choice([1, 3])) & 3
            a, bb = qm.GRAY[ph]
            await b.write(qm.MANUAL, a | (bb << 1))
        else:
            await b.read(rng.choice([qm.VEL_LAST, qm.VEL_WIN]))


@cocotb.test()
async def test_vel__win_2p24(dut):
    """窗口 2^24 拍（合同下限），每拍一步：一个完整窗口的净步数 2^24 − 小量，检查窗口计数和净步数的位宽。"""
    b = await new_bench(dut)
    wv = 1 << 24
    steps = wv + 50
    await b.config(ctrl=qm.ctrl_word(0, 0, 0), vel_win=wv, steps=steps, per=1, cfg=qm.cfg_word(1), phase=0,
                   glitches=[], illegals=[], init=qm.init_word(0, 1), start=True)
    # 1,680 万拍每拍一步：模型逐拍太慢，这里只按公式比（之后不再对照模型）
    D = steps + 0 + 6
    await b.idle_raw(D + 20)
    st = await b.read_raw(qm.STATUS)
    assert st is not None and st & 3 == 2, f"Wv=2^24 run: STATUS {st} at s+{D + 20}, want DONE=1 BUSY=0 (D=s+{D})"
    cnt = await b.read_raw(qm.VEL_CNT)
    bufs = [await b.read_raw(a) for a in VB]
    pos = await b.read_raw(qm.POS)
    wcnt, wbufs = windows_formula(steps, 1, 0, wv, -1, D)
    assert pos == qm.sext32(-steps), f"Wv=2^24 run: POS {pos:#x}, want {qm.sext32(-steps):#x}"
    assert cnt == wcnt == 1, f"Wv=2^24: VEL_CNT {cnt}, want {wcnt}"
    assert bufs == wbufs, f"Wv=2^24: VEL_BUF {[hex(x) for x in bufs[:2]]}, want {[hex(x) for x in wbufs[:2]]} (-(2^24-3) in window 0)"
