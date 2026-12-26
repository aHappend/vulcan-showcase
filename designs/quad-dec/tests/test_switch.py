"""SWITCH：CTRL.SRC 在发生器和 MANUAL 之间二选一；切到一侧时，另一侧乱动对解码结果没有影响（spec 第 2 节、第 7 节规则 5）。"""

import random

import cocotb

import qd_model as qm
from qd_bench import new_bench

DEC = [qm.POS, qm.DIR, qm.ERR_CNT, qm.IDX_CNT]


@cocotb.test()
async def test_switch__gen_side(dut):
    """SRC=0：发生器运行时 MANUAL 被乱写；读回的位置、方向、错误、索引与不写 MANUAL 的同一运行相同（模型对模型），且设计与模型逐拍一致。"""
    rng = random.Random(0x5717C401)
    b = await new_bench(dut)
    for case in range(12):
        filt = rng.choice([0, 1, 3])
        per = rng.randint(filt + 1, filt + 6)
        steps = rng.randint(10, 60)
        cfg = qm.cfg_word(rng.randint(0, 1), rng.choice([0, 3, 5]), rng.choice([0, 2, 4]))
        ils = [qm.illegal_word(rng.randint(0, steps - 1), 1)]
        await b.config(ctrl=qm.ctrl_word(0, rng.randint(0, 1), filt), manual=rng.randint(0, 7), vel_win=7,
                       steps=steps, per=per, cfg=cfg, phase=rng.randint(0, 3), glitches=[], illegals=ils,
                       init=qm.init_word(rng.getrandbits(32), rng.randint(0, 1)))
        quiet_model = b.m.clone()
        await b.write(qm.GEN_CTRL, 1)
        quiet_model.edge(write=1, addr=qm.GEN_CTRL, wdata=1)
        n = b.m.expected_D_minus_s() + 2
        for i in range(n):
            if rng.random() < 0.4:
                await b.write(qm.MANUAL, rng.randint(0, 7))
                quiet_model.edge()
            else:
                a = rng.choice(DEC + [qm.STATUS])
                await b.read(a)
                quiet_model.edge()
        await b.wait_done()
        quiet_model.run_until(lambda m: m.done, 100000)
        got = {a: await b.read(a) for a in DEC}
        want = {a: quiet_model.read_reg(a) for a in DEC}
        assert got == want, f"case {case}: with SRC=0 the MANUAL writes changed the decode: read {got}, without them {want}"


@cocotb.test()
async def test_switch__manual_side(dut):
    """SRC=1：发生器运行（毛刺、非法、Z 都开）时，解码只跟 MANUAL；独立算出的位置、错误、索引与读回一致。"""
    rng = random.Random(0x5717C402)
    b = await new_bench(dut)
    for case in range(10):
        filt = rng.choice([0, 2])
        p0 = rng.getrandbits(32) | 0x10
        await b.config(ctrl=qm.ctrl_word(1, 0, filt), manual=0, vel_win=5, steps=rng.randint(20, 80), per=rng.randint(1, 4),
                       cfg=qm.cfg_word(rng.randint(0, 1), 2, 1), phase=rng.randint(0, 3),
                       glitches=[qm.glitch_word(3, 0, 2, 0), qm.glitch_word(5, 1, 3, 1)],
                       illegals=[qm.illegal_word(4, 1)], init=qm.init_word(p0, 1), start=True)
        ph, pos, err = 0, p0, 0
        for i in range(40):
            r = rng.random()
            if r < 0.2:
                ph = (ph + 2) & 3
                err += 1
            else:
                mv = 1 if r < 0.6 else -1
                ph = (ph + mv) & 3
                pos += mv
            a, bb = qm.GRAY[ph]
            await b.write(qm.MANUAL, a | (bb << 1))
            await b.watch(filt + 1 + rng.randint(0, 2), DEC + [qm.STATUS, qm.GEN_STEP])
        await b.wait_done()
        await b.idle(filt + 5)
        gp, ge, gi = await b.read(qm.POS), await b.read(qm.ERR_CNT), await b.read(qm.IDX_CNT)
        assert gp == qm.sext32(pos), f"case {case}: SRC=1 with the generator running: POS {gp:#x}, want {qm.sext32(pos):#x} (MANUAL alone)"
        assert ge == err, f"case {case}: SRC=1: ERR_CNT {ge}, want {err} (the generator's illegal slot must not count)"
        assert gi == 0, f"case {case}: SRC=1: IDX_CNT {gi}, want 0 (the generator's Z must not count)"


@cocotb.test()
async def test_switch__toggle(dut):
    """来回切换 SRC：两侧电平不同时，切换是普通的输入变化（一步、一次非法或一次索引），逐拍对照模型。"""
    rng = random.Random(0x5717C403)
    b = await new_bench(dut)
    await b.config(ctrl=qm.ctrl_word(0, 0, 1), manual=0, vel_win=0, steps=0, per=1, cfg=0, phase=0, glitches=[],
                   illegals=[], init=qm.init_word(1000, 1))
    for i in range(400):
        r = rng.random()
        if r < 0.25:
            await b.write(qm.CTRL, qm.ctrl_word(rng.randint(0, 1), rng.randint(0, 1), rng.choice([0, 1, 2])))
        elif r < 0.45:
            await b.write(qm.MANUAL, rng.randint(0, 7))
        elif r < 0.55:
            await b.write(qm.GEN_PHASE, rng.randint(0, 3))
        else:
            await b.read(rng.choice(DEC + [qm.STATUS]))
    await b.idle(10)
    await b.read_all()
