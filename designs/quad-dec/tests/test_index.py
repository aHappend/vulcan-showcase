"""INDEX：滤波后 Z 的上升沿 = 一次索引事件；ZCLR=1 时位置在该沿清零，ZCLR=0 时位置不受影响（spec 第 3 节）。"""

import random

import cocotb

import qd_model as qm
from qd_bench import new_bench
from qd_model import GRAY

OBS = [qm.POS, qm.IDX_CNT, qm.STATUS, qm.DIR]


@cocotb.test()
async def test_index__manual(dut):
    """MANUAL 源：Z 上升沿计数、ZCLR 开/关、Z 下降沿不算；合法步与 Z 上升同沿时清零优先。"""
    rng = random.Random(0x1DE01)
    b = await new_bench(dut)
    for zclr in (1, 0, 1, 0):
        filt = rng.choice([0, 2, 5])
        p0 = rng.getrandbits(32) | 0x100
        await b.config(ctrl=qm.ctrl_word(1, zclr, filt), manual=0)
        await b.write(qm.INIT, qm.init_word(p0, 1))
        ph, z, pos, idx = 0, 0, p0, 0
        for i in range(300):
            r = rng.random()
            nz = z
            if r < 0.3:
                nz ^= 1
            move = 0
            if rng.random() < 0.6:
                move = rng.choice([1, -1])
            ph = (ph + move) & 3
            if nz and not z:
                idx += 1
            # 同沿：清零优先于计步（spec 第 3 节第 4 条）
            if nz and not z and zclr:
                pos = 0
            else:
                pos += move
            z = nz
            a, bb = GRAY[ph]
            await b.write(qm.MANUAL, a | (bb << 1) | (z << 2))
            await b.watch(filt + 1 + rng.randint(0, 2), OBS)
        await b.idle(filt + 5)
        gp, gi = await b.read(qm.POS), await b.read(qm.IDX_CNT)
        assert gi == idx, f"edge {b.edge}: ZCLR={zclr} FILT={filt}: IDX_CNT {gi}, want {idx} Z rising edges"
        assert gp == qm.sext32(pos), f"edge {b.edge}: ZCLR={zclr} FILT={filt}: POS {gp:#x}, want {qm.sext32(pos):#x}"
        await b.write(qm.IDX_CNT, rng.getrandbits(64))
        gi = await b.read(qm.IDX_CNT)
        assert gi == 0, f"IDX_CNT after a write = {gi}, want 0"


@cocotb.test()
async def test_index__same_edge(dut):
    """POS 写与索引清零同沿：POS 写优先；IDX_CNT 写与索引事件同沿：写优先（结果 0）。"""
    b = await new_bench(dut)
    for filt in (0, 4):
        for off in (-1, 0, 1):
            await b.config(ctrl=qm.ctrl_word(1, 1, filt), manual=0)
            await b.write(qm.INIT, qm.init_word(500, 1))
            await b.write(qm.MANUAL, 4)                  # Z 上升，在 e+FILT+3 清零
            ev = b.edge + filt + 3
            await b.idle(ev + off - b.edge - 1)
            await b.write(qm.POS, 0x1234)
            await b.idle(filt + 4)
            gp = await b.read(qm.POS)
            want = 0 if off < 0 else 0x1234
            assert gp == want, f"FILT={filt}: POS write {off:+d} edge from the index event: POS {gp:#x}, want {want:#x}"
            # IDX_CNT 写与索引同沿
            await b.write(qm.MANUAL, 0)
            await b.idle(filt + 4)
            await b.write(qm.MANUAL, 4)
            ev = b.edge + filt + 3
            await b.idle(ev + off - b.edge - 1)
            await b.write(qm.IDX_CNT, 1)
            await b.idle(filt + 4)
            gi = await b.read(qm.IDX_CNT)
            want = 1 if off < 0 else 0
            assert gi == want, f"FILT={filt}: IDX_CNT write {off:+d} edge from the index event: IDX_CNT {gi}, want {want}"


@cocotb.test()
async def test_index__gen(dut):
    """发生器的 Z：每 ZN 步一个脉冲；ZCLR 开时最后位置 = 最后一个 Z 之后的步数，关时 = 预置 ± STEPS；ZW 不够 FILT+1 被滤掉；重叠的脉冲。"""
    rng = random.Random(0x1DE03)
    b = await new_bench(dut)
    cases = [(1, 0, 3, 4, 2, 40), (1, 0, 3, 4, 2, 41), (0, 0, 3, 4, 2, 41), (1, 1, 3, 1, 1, 9),
             (1, 2, 6, 5, 2, 23), (1, 2, 6, 5, 3, 23), (0, 1, 5, 7, 200, 30), (1, 0, 2, 3, 255, 20),
             (1, 0, 4, 100, 3, 50), (1, 3, 9, 4, 4, 33)]
    for zclr, filt, per, zn, zw, steps in cases:
        gdir = rng.randint(0, 1)
        p0 = rng.getrandbits(32) | 0x1000
        await b.config(ctrl=qm.ctrl_word(0, zclr, filt), vel_win=0, steps=steps, per=per,
                       cfg=qm.cfg_word(gdir, zn, zw), phase=rng.randint(0, 3), glitches=[], illegals=[],
                       init=qm.init_word(p0, 1), start=True)
        if steps * per < 400:
            await b.watch(steps * per + filt + 8, OBS)
        await b.wait_done()
        gp, gi = await b.read(qm.POS), await b.read(qm.IDX_CNT)
        sgn = -1 if gdir else 1
        tag = f"ZCLR={zclr} FILT={filt} PER={per} ZN={zn} ZW={zw} STEPS={steps} GDIR={gdir}"
        passes = zw >= filt + 1
        separate = zw < zn * per          # 脉冲之间 Z 回到 0（足够长，>= FILT+1 拍，下列用例都满足）
        if passes and separate:
            n_idx = steps // zn
            assert gi == n_idx, f"{tag}: IDX_CNT {gi}, want {n_idx}"
            if zclr and n_idx:
                want = (sgn * (steps - n_idx * zn)) & qm.M32
            else:
                want = (p0 + sgn * steps) & qm.M32
            assert gp == qm.sext32(want), f"{tag}: POS {gp:#x}, want {qm.sext32(want):#x}"
        elif not passes:
            assert gi == 0, f"{tag}: IDX_CNT {gi}, want 0 (Z pulse shorter than FILT+1 is filtered)"
            want = (p0 + sgn * steps) & qm.M32
            assert gp == qm.sext32(want), f"{tag}: POS {gp:#x}, want {qm.sext32(want):#x}"
        await b.read_all()
