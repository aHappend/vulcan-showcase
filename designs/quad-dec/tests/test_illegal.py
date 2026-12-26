"""ILLEGAL：滤波后 A、B 同沿都变 = 一次非法跳变：ERR_CNT+1，位置、方向不变；主机写清零（spec 第 3 节）。"""

import random

import cocotb

import qd_model as qm
from qd_bench import new_bench
from qd_model import GRAY

OBS = [qm.ERR_CNT, qm.POS, qm.DIR, qm.STATUS]


@cocotb.test()
async def test_illegal__manual(dut):
    """MANUAL 源上混合合法步和双相翻转；独立计数核对 ERR_CNT、POS、DIR；逐拍对照模型。"""
    rng = random.Random(0x111E6A01)
    b = await new_bench(dut)
    e0 = await b.read(qm.ERR_CNT)
    assert e0 == 0, f"ERR_CNT after reset = {e0}, want 0"
    for filt in (0, 1, 4):
        p0 = rng.getrandbits(32)
        d0 = rng.randint(0, 1)
        await b.config(ctrl=qm.ctrl_word(1, 0, filt), manual=0)
        await b.write(qm.INIT, qm.init_word(p0, d0))
        ph, pos, d, err = 0, p0, d0, 0
        for i in range(600):
            r = rng.random()
            if r < 0.3:
                ph = (ph + 2) & 3                    # A、B 同拍翻转
                err += 1
            elif r < 0.65:
                ph = (ph + 1) & 3
                pos += 1
                d = 1
            else:
                ph = (ph + 3) & 3
                pos -= 1
                d = 0
            a, bb = GRAY[ph]
            await b.write(qm.MANUAL, a | (bb << 1))
            await b.watch(filt + 1 + rng.randint(0, 2), OBS)
        await b.idle(filt + 5)
        ge, gp, gd = await b.read(qm.ERR_CNT), await b.read(qm.POS), await b.read(qm.DIR)
        tag = f"FILT={filt}, 600 moves"
        assert ge == err, f"edge {b.edge}: {tag}: ERR_CNT {ge}, want {err} illegal changes"
        assert gp == qm.sext32(pos), f"edge {b.edge}: {tag}: POS {gp:#x}, want {qm.sext32(pos):#x} (illegal changes do not count)"
        assert gd == d, f"edge {b.edge}: {tag}: DIR {gd}, want {d} (direction of the last legal step)"
        # 写任意值清零
        await b.write(qm.ERR_CNT, rng.getrandbits(64))
        ge = await b.read(qm.ERR_CNT)
        assert ge == 0, f"edge {b.edge}: ERR_CNT after a write = {ge}, want 0"


@cocotb.test()
async def test_illegal__only_illegal_keeps_dir(dut):
    """只有非法跳变时方向保持预置值（两个预置值都试），位置不变。"""
    b = await new_bench(dut)
    for d0 in (0, 1):
        await b.config(ctrl=qm.ctrl_word(1, 0, 2), manual=0)
        await b.write(qm.INIT, qm.init_word(0x55AA55AA, d0))
        lv = 0
        for _ in range(7):
            lv ^= 3
            await b.write(qm.MANUAL, lv)
            await b.watch(5, OBS)
        await b.idle(8)
        ge, gp, gd = await b.read(qm.ERR_CNT), await b.read(qm.POS), await b.read(qm.DIR)
        assert (ge, gp, gd) == (7, 0x55AA55AA, d0), \
            f"7 illegal changes from DIR={d0}: ERR_CNT={ge} POS={gp:#x} DIR={gd}, want 7, 0x55aa55aa, {d0}"


@cocotb.test()
async def test_illegal__clear_same_edge(dut):
    """ERR_CNT 写与非法事件同沿：写优先，结果 0（spec 第 3 节第 4 条）；前后各一拍对照。"""
    b = await new_bench(dut)
    for filt in (0, 3):
        for off in (-1, 0, 1):
            await b.config(ctrl=qm.ctrl_word(1, 0, filt), manual=0)
            await b.write(qm.INIT, qm.init_word(7, 1))
            await b.write(qm.MANUAL, 3)           # 第一次非法事件在沿 e1+FILT+3
            await b.idle(filt)
            await b.write(qm.MANUAL, 0)           # 第二次在沿 e2+FILT+3
            e2 = b.edge
            target = e2 + filt + 3 + off          # 第二次非法事件的沿 + off
            await b.idle(target - b.edge - 1)
            await b.write(qm.ERR_CNT, 0)
            await b.idle(filt + 4)
            ge = await b.read(qm.ERR_CNT)
            want = 1 if off < 0 else 0
            assert ge == want, f"FILT={filt}: ERR_CNT write {off:+d} edge from the 2nd illegal event: ERR_CNT {ge}, want {want}"


@cocotb.test()
async def test_illegal__gen(dut):
    """发生器的非法槽：4 个槽、同号、K>=STEPS、EN=0；ERR_CNT = 不同的有效步号数，POS = 预置 ± (STEPS − 非法步数)。"""
    rng = random.Random(0x111E6A04)
    b = await new_bench(dut)
    for case in range(30):
        filt = rng.choice([0, 1, 2, 5])
        per = rng.randint(filt + 1, filt + 8)
        steps = rng.randint(4, 40)
        gdir = rng.randint(0, 1)
        slots = []
        for _ in range(4):
            K = rng.choice([rng.randint(0, steps - 1), rng.randint(0, steps - 1), steps + rng.randint(0, 3)])
            slots.append((K, rng.random() < 0.8))
        if case % 5 == 0:
            slots[1] = (slots[0][0], True)
        eff = {K for K, en in slots if en and K < steps}
        p0 = rng.getrandbits(32)
        await b.config(ctrl=qm.ctrl_word(0, 0, filt), vel_win=0, steps=steps, per=per, cfg=qm.cfg_word(gdir),
                       phase=rng.randint(0, 3), glitches=[], illegals=[qm.illegal_word(K, en) for K, en in slots],
                       init=qm.init_word(p0, rng.randint(0, 1)), start=True)
        if steps * per < 300:
            await b.watch(steps * per + filt + 6, OBS)
        await b.wait_done()
        ge, gp, gd = await b.read(qm.ERR_CNT), await b.read(qm.POS), await b.read(qm.DIR)
        n_legal = steps - len(eff)
        want_p = (p0 + (-n_legal if gdir else n_legal)) & qm.M32
        tag = f"STEPS={steps} PER={per} FILT={filt} GDIR={gdir} slots={slots}"
        assert ge == len(eff), f"{tag}: ERR_CNT {ge}, want {len(eff)}"
        assert gp == qm.sext32(want_p), f"{tag}: POS {gp:#x}, want {qm.sext32(want_p):#x}"
        if n_legal and (steps - 1) not in eff:
            assert gd == 1 - gdir, f"{tag}: DIR {gd}, want {1 - gdir}"
