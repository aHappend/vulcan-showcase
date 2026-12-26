"""DECODE：4 倍频解码、32 位补码回绕、方向（spec 第 3 节），逐拍对照参考模型，另加与模型无关的合同检查。"""

import random

import cocotb

import qd_model as qm
from qd_bench import new_bench
from qd_model import GRAY

POSR = [qm.POS, qm.DIR, qm.STATUS]


async def manual_walk(b, rng, n_moves, filt, gap_max, start_pos, start_dir, what):
    """MANUAL 源上随机走合法步；每步之后保持 >= FILT+1 拍（其间每拍读）。返回独立算出的 (pos, dir)。"""
    await b.config(ctrl=qm.ctrl_word(1, 0, filt), manual=0)
    await b.write(qm.INIT, qm.init_word(start_pos, start_dir))
    ph = 0
    pos = start_pos & qm.M32
    d = start_dir
    for i in range(n_moves):
        up = rng.random() < (0.5 if i % 200 < 100 else 0.8)
        ph = (ph + (1 if up else 3)) & 3
        a, bb = GRAY[ph]
        await b.write(qm.MANUAL, a | (bb << 1), what=what)
        pos = (pos + (1 if up else -1)) & qm.M32
        d = int(up)
        hold = filt + 1 + rng.randint(0, gap_max)
        if hold <= 40:
            await b.watch(hold, POSR, what=what)
        else:
            await b.watch(4, POSR, what=what)
            await b.idle(hold - 8)
            await b.watch(4, POSR, what=what)
    await b.idle(filt + 6)
    got_pos = await b.read(qm.POS, what=what)
    got_dir = await b.read(qm.DIR, what=what)
    assert got_pos == qm.sext32(pos), \
        f"edge {b.edge}: {what}: POS {got_pos:#x} after {n_moves} legal moves, want {qm.sext32(pos):#x} (counted independently)"
    assert got_dir == d, f"edge {b.edge}: {what}: DIR {got_dir} after last move {'up' if d else 'down'}, want {d}"


@cocotb.test()
async def test_decode__manual(dut):
    """复位值 POS=0、DIR=1；MANUAL 源、FILT=0 时每个合法步 ±1，逐拍读 POS/DIR/STATUS 对照模型。"""
    rng = random.Random(0xDEC0DE01)
    b = await new_bench(dut)
    p = await b.read(qm.POS)
    d = await b.read(qm.DIR)
    assert p == 0 and d == 1, f"after reset POS={p:#x} DIR={d}, want 0 and 1 (spec 6 reset values)"
    await manual_walk(b, rng, 1500, 0, 3, 0, 1, "manual walk FILT=0")
    await manual_walk(b, rng, 400, 0, 0, 0x7FFFFFF0, 0, "manual walk around 0x7FFFFFFF")
    await manual_walk(b, rng, 400, 0, 0, 0x80000010, 1, "manual walk around 0x80000000")


@cocotb.test()
async def test_decode__filtered(dut):
    """FILT>0 时合法步（保持 >= FILT+1 拍）照样一步一计，延迟 e+FILT+3（逐拍对照）。"""
    rng = random.Random(0xDEC0DE02)
    b = await new_bench(dut)
    for filt in (1, 2, 5, 13, 40, 255):
        n = 300 if filt < 20 else 30
        await manual_walk(b, rng, n, filt, 4, rng.getrandbits(32), rng.randint(0, 1), f"manual walk FILT={filt}")


@cocotb.test()
async def test_decode__latency(dut):
    """一次跳变的计数恰好在写 MANUAL 的沿 e 之后的 e+FILT+3 沿更新（spec 第 3 节延迟），与模型无关地检查。"""
    b = await new_bench(dut)
    for filt in (0, 1, 3, 8):
        await b.config(ctrl=qm.ctrl_word(1, 0, filt), manual=0)
        await b.write(qm.INIT, qm.init_word(1000, 0))
        await b.idle(3)
        await b.write(qm.MANUAL, 1)          # 00 -> 10：正转
        e = b.edge
        seen = None
        for _ in range(filt + 8):
            v = await b.read(qm.POS)
            # 读在沿 k 返回沿 k 之前的值；第一次读到 1001 的读所在沿 k，说明更新沿是 k-1
            if v == 1001 and seen is None:
                seen = b.edge - 1 - e
        assert seen == filt + 3, f"FILT={filt}: POS changed at edge e+{seen}, want e+{filt + 3}"


@cocotb.test()
async def test_decode__gen(dut):
    """发生器源：正反转、多种速度，位置 = 预置 ± 步数，方向为最后一步的方向；运行中每拍读对照模型。"""
    rng = random.Random(0xDEC0DE03)
    b = await new_bench(dut)
    cases = [(0, 1, 50, 0), (0, 2, 50, 1), (1, 3, 60, 0), (2, 4, 30, 1), (3, 5, 40, 0), (7, 9, 20, 1),
             (0, 1000, 5, 0), (10, 30, 30, 1), (255, 260, 3, 0)]
    for filt, per, steps, gdir in cases:
        p0 = rng.getrandbits(32)
        await b.config(ctrl=qm.ctrl_word(0, 0, filt), manual=rng.randint(0, 7), vel_win=0, steps=steps, per=per,
                       cfg=qm.cfg_word(gdir), phase=rng.randint(0, 3), glitches=[], illegals=[],
                       init=qm.init_word(p0, gdir), start=True)    # 预置方向与运行方向相反
        if steps * per < 800:
            await b.watch(steps * per + filt + 10, [qm.POS, qm.DIR, qm.GEN_STEP, qm.STATUS])
        await b.wait_done()
        p = await b.read(qm.POS)
        d = await b.read(qm.DIR)
        want = (p0 + (-steps if gdir else steps)) & qm.M32
        assert p == qm.sext32(want), \
            f"FILT={filt} PER={per} STEPS={steps} GDIR={gdir}: POS {p:#x}, want {qm.sext32(want):#x} (preset {p0:#x})"
        assert d == 1 - gdir, f"FILT={filt} PER={per} GDIR={gdir}: DIR {d}, want {1 - gdir}"


@cocotb.test()
async def test_decode__wrap(dut):
    """0x7FFFFFFF 正转一步得 0x80000000，0x80000000 反转一步得 0x7FFFFFFF；POS 读回符号扩展到 64 位。"""
    b = await new_bench(dut)
    for p0, gdir, steps, want in ((0x7FFFFFFD, 0, 6, 0x80000003), (0x80000002, 1, 6, 0x7FFFFFFC),
                                  (0xFFFFFFFE, 0, 4, 0x2), (0x1, 1, 3, 0xFFFFFFFE)):
        await b.config(ctrl=qm.ctrl_word(0, 0, 1), vel_win=0, steps=steps, per=4, cfg=qm.cfg_word(gdir), phase=0,
                       glitches=[], illegals=[], init=qm.init_word(p0, 1), start=True)
        await b.watch(steps * 4 + 12, [qm.POS])
        await b.wait_done()
        p = await b.read(qm.POS)
        assert p == qm.sext32(want), f"preset {p0:#010x}, {steps} steps {'down' if gdir else 'up'}: POS {p:#018x}, want {qm.sext32(want):#018x}"
