"""GEN：两相发生器（spec 第 4 节）——步、方向、每步拍数、Z、毛刺、非法跳变、完成标志的拍数、忙时写被忽略。

发生器的输出只经解码器看得到：FILT=0 时 STATUS 的 f_A/f_B/f_Z 比信号源晚 3 拍，逐拍读 STATUS 就是逐拍看发生器的输出。
"""

import random

import cocotb

import qd_model as qm
from qd_bench import new_bench

GENOBS = [qm.STATUS, qm.GEN_STEP, qm.STATUS, qm.GEN_PHASE, qm.POS]


def e_formula(steps, per, zn, zw, glitches):
    """spec 第 4.2 节 E 的公式，与模型分开写一遍。"""
    P = max(per, 1)
    if steps == 0:
        return 0
    E = steps * P
    for G, O, W, ph in glitches:
        if W and G < steps:
            E = max(E, G * P + O + 1 + W)
    if zn and zw and steps // zn >= 1:
        E = max(E, (steps // zn) * zn * P + zw)
    return E


async def start_and_find_done(b, filt, watch=True):
    """写 START，之后每拍读 STATUS，返回完成沿相对 START 沿的拍数（读在沿 k 返回沿 k 之前的值）。"""
    await b.write(qm.GEN_CTRL, 1)
    s = b.edge
    for _ in range(400_000):
        v = await b.read(qm.STATUS)
        if v & 2:
            assert not (v & 1), f"edge {b.edge}: STATUS={v:#x}: DONE with BUSY still set"
            return b.edge - 1 - s
        assert v & 1, f"edge {b.edge}: STATUS={v:#x}: BUSY dropped before DONE (START at edge {s})"
    raise AssertionError("DONE never came")


@cocotb.test()
async def test_gen__timeline(dut):
    """GEN_STEP 在沿 s+(j+1)·P 变为 j+1；完成沿 D = s+E+FILT+6（与模型无关地按公式算）；PER=0 按 1；STEPS=0。"""
    rng = random.Random(0x6E401)
    b = await new_bench(dut)
    cases = [(0, 3, 5, 0, 0, 0, []), (1, 3, 2, 0, 0, 0, []), (0, 0, 6, 0, 0, 0, []), (2, 1, 0, 0, 0, 0, []),
             (7, 0, 0, 0, 0, 0, []), (0, 4, 9, 1, 2, 3, []), (3, 5, 7, 0, 3, 7, []),
             (1, 6, 5, 1, 0, 0, [(4, 9, 3, 1)]), (0, 2, 8, 0, 4, 1, [(7, 30, 5, 0), (2, 0, 1, 1)]),
             (5, 3, 4, 0, 0, 0, [(4, 0, 9, 0)])]
    for filt, per, steps, gdir, zn, zw, gls in cases:
        await b.config(ctrl=qm.ctrl_word(0, 0, filt), vel_win=0, steps=steps, per=per, cfg=qm.cfg_word(gdir, zn, zw),
                       phase=rng.randint(0, 3), glitches=[qm.glitch_word(*g) for g in gls], illegals=[],
                       init=qm.init_word(rng.getrandbits(32), 1))
        # GEN_STEP 逐拍
        await b.write(qm.GEN_CTRL, 1)
        s = b.edge
        P = max(per, 1)
        E = e_formula(steps, per, zn, zw, gls)
        D = E + filt + 6
        for t in range(1, D + 4):
            reg = qm.GEN_STEP if t % 2 else qm.STATUS
            v = await b.read(reg)
            k = b.edge - 1 - s                     # 读到的是沿 s+k 之后的值
            if reg == qm.GEN_STEP:
                want = min(steps, k // P) if k >= 0 else 0
                assert v == want, f"PER={per} STEPS={steps}: GEN_STEP after edge s+{k} = {v}, want {want}"
            else:
                want_busy = 1 if k < D else 0
                want_done = 0 if k < D else 1
                assert (v & 3) == (want_busy | want_done << 1), \
                    f"FILT={filt} PER={per} STEPS={steps} E={E}: STATUS after edge s+{k} = {v:#x}, want BUSY={want_busy} DONE={want_done} (D = s+{D})"
        await b.read_all()
        # 同样的配置再跑一次，用 DONE 的出现核对 D（从当前相位接着走）
        got = await start_and_find_done(b, filt)
        assert got == D, f"second run: D = s+{got}, want s+{D}"


@cocotb.test()
async def test_gen__waveform(dut):
    """随机配置（毛刺、Z、非法、跨步毛刺、宽于每步的毛刺、重叠 Z），FILT=0 逐拍读 STATUS 看发生器输出，对照模型。"""
    rng = random.Random(0x6E402)
    b = await new_bench(dut)
    for case in range(60):
        per = rng.choice([0, 1, 2, 3, 4, 5, 8, 13])
        P = max(per, 1)
        steps = rng.randint(0, 24)
        gls = []
        for _ in range(4):
            if rng.random() < 0.6:
                gls.append(qm.glitch_word(rng.randint(0, steps + 2), rng.randint(0, 4 * P + 3),
                                          rng.choice([1, 1, 2, 3, P, P + 1, 2 * P + 1, 0]), rng.randint(0, 1)))
            else:
                gls.append(0)
        ils = [qm.illegal_word(rng.randint(0, steps + 1), rng.randint(0, 1)) for _ in range(4)]
        cfg = qm.cfg_word(rng.randint(0, 1), rng.choice([0, 1, 2, 3, 5]), rng.choice([0, 1, 2, 3, 7, 20]))
        await b.config(ctrl=qm.ctrl_word(0, rng.randint(0, 1), 0), vel_win=rng.choice([0, 3, 7]), steps=steps,
                       per=per, cfg=cfg, phase=rng.randint(0, 3), glitches=gls, illegals=ils,
                       init=qm.init_word(rng.getrandbits(32), rng.randint(0, 1)), start=True)
        n = b.m.expected_D_minus_s() + 3
        await b.watch(n, GENOBS)
        await b.read_all()


@cocotb.test()
async def test_gen__busy_writes(dut):
    """忙时（沿 s+1..D）对配置寄存器、VEL_WIN 和 START 的写被忽略；D+1 起生效；运行中 GEN_PHASE 读到当前相位。"""
    rng = random.Random(0x6E403)
    b = await new_bench(dut)
    cfg_regs = [qm.GEN_STEPS, qm.GEN_PER, qm.GEN_CFG, qm.GEN_PHASE, qm.VEL_WIN] + \
        [qm.GLITCH0 + i for i in range(4)] + [qm.ILLEGAL0 + i for i in range(4)]
    for filt in (0, 2):
        await b.config(ctrl=qm.ctrl_word(0, 0, filt), vel_win=5, steps=20, per=3, cfg=qm.cfg_word(0, 4, 2), phase=1,
                       glitches=[qm.glitch_word(3, 1, 1, 0)], illegals=[qm.illegal_word(7, 1)],
                       init=qm.init_word(0x40, 0), start=True)
        s = b.edge
        D = e_formula(20, 3, 4, 2, [(3, 1, 1, 0)]) + filt + 6
        snap = {a: b.m.read_reg(a) for a in cfg_regs}
        for a in cfg_regs:
            await b.write(a, rng.getrandbits(64))
            await b.read(qm.GEN_PHASE)
        await b.write(qm.GEN_CTRL, 1)                 # 忙时 START 被忽略
        for a in cfg_regs:
            v = await b.read(a)
            if a != qm.GEN_PHASE:                     # 相位运行中在走：由逐拍对照模型检查
                assert v == snap[a], f"edge {b.edge}: {qm.name(a)} = {v:#x} after a write while busy, want unchanged {snap[a]:#x}"
        # 在 D 沿写 GEN_STEPS：被忽略；在 D+1 沿写 GEN_PER：生效
        await b.idle(s + D - b.edge - 1)
        await b.write(qm.GEN_STEPS, 0x77)
        await b.write(qm.GEN_PER, 0x9)
        v1, v2 = await b.read(qm.GEN_STEPS), await b.read(qm.GEN_PER)
        assert v1 == 20, f"GEN_STEPS written on the done edge D: reads {v1:#x}, want 20 (ignored: BUSY was 1 before D)"
        assert v2 == 9, f"GEN_PER written on edge D+1: reads {v2:#x}, want 9"
        st = await b.read(qm.STATUS)
        assert st & 3 == 2, f"STATUS {st:#x} after D, want DONE=1 BUSY=0 (START while busy must not restart)"
        await b.read_all()
        await b.write(qm.GEN_PER, 3)
    # START 写在 D 沿被忽略，D+1 被接受
    await b.config(ctrl=qm.ctrl_word(0, 0, 1), vel_win=0, steps=4, per=2, cfg=0, phase=0, glitches=[], illegals=[],
                   init=qm.init_word(0, 1), start=True)
    s = b.edge
    D = 8 + 1 + 6
    await b.idle(s + D - b.edge - 1)
    await b.write(qm.GEN_CTRL, 1)                     # 沿 D：忽略
    await b.write(qm.GEN_CTRL, 1)                     # 沿 D+1：接受
    st = await b.read(qm.STATUS)
    assert st & 3 == 1, f"STATUS {st:#x} after START on edge D+1, want BUSY=1 DONE=0"
    await b.wait_done()
    p = await b.read(qm.POS)
    assert p == 8, f"POS {p} after two 4-step runs, want 8 (START on edge D ignored, D+1 accepted)"


@cocotb.test()
async def test_gen__long_fields(dut):
    """字段的大值：PER=65535、ZW=255、宽 255 的毛刺、O 大于每步拍数；STEPS=0xFFFFFFFF 跑一段后复位。"""
    b = await new_bench(dut)
    await b.config(ctrl=qm.ctrl_word(0, 1, 0), vel_win=0, steps=2, per=65535, cfg=qm.cfg_word(1, 1, 255), phase=3,
                   glitches=[qm.glitch_word(0, 40000, 255, 1), qm.glitch_word(1, 65534, 255, 0)], illegals=[],
                   init=qm.init_word(0x100, 1), start=True)
    await b.wait_done(limit=300_000)
    await b.read_all()
    await b.config(ctrl=qm.ctrl_word(0, 0, 0), vel_win=0, steps=0xFFFFFFFF, per=1, cfg=0, phase=0, glitches=[],
                   illegals=[qm.illegal_word(0xFFFFFFFE, 1), qm.illegal_word(1000, 1)],
                   init=qm.init_word(0, 1), start=True)
    await b.watch(3000, [qm.GEN_STEP, qm.POS, qm.STATUS, qm.ERR_CNT])
    await b.idle(20000)
    v = await b.read(qm.GEN_STEP)
    assert v > 20000, f"GEN_STEP {v} with STEPS=0xFFFFFFFF, PER=1 after ~23000 cycles, want > 20000"
    await b.reset()
    v = await b.read(qm.STATUS)
    assert v == 0x4, f"STATUS after reset during a run = {v:#x}, want 0x4"
