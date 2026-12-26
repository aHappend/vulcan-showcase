"""FILTER：A、B、Z 三路同一个长度 FILT 的滤波（spec 第 3 节第 2 条），孤立毛刺的合同检查 + 逐拍对照模型。"""

import random

import cocotb

import qd_model as qm
from qd_bench import new_bench
from qd_model import GRAY, GIDX

OBS = [qm.STATUS, qm.POS, qm.DIR, qm.ERR_CNT, qm.IDX_CNT]


async def isolated_glitch(b, rng, filt, ch, w, cycle_watch):
    """在 MANUAL 源上做一个孤立毛刺：前后各保持 >= FILT+1 拍，期间三路没有别的沿。"""
    ph = rng.randint(0, 3)
    z0 = rng.randint(0, 1) if ch != 2 else 0
    a, bb = GRAY[ph]
    base = a | (bb << 1) | (z0 << 2)
    glitch = base ^ (1 << ch)
    # 让 A/B 毛刺穿过时方向一定改变：预置方向 = “回来那一步”的反方向
    ga, gb = GRAY[ph][0] ^ (ch == 0), GRAY[ph][1] ^ (ch == 1)
    first_up = GIDX[(ga, gb)] == (ph + 1) % 4
    ret_up = int(not first_up)
    p0 = rng.getrandbits(32) | 1
    await b.config(ctrl=qm.ctrl_word(1, 1, filt), manual=base)
    await b.write(qm.INIT, qm.init_word(p0, 1 - ret_up))
    await b.idle(filt + 2 + rng.randint(0, 3))
    before = {r: b.m.read_reg(r) for r in (qm.POS, qm.DIR, qm.ERR_CNT, qm.IDX_CNT)}
    await b.write(qm.MANUAL, glitch)
    await b.idle(w - 1)
    await b.write(qm.MANUAL, base)
    if cycle_watch:
        await b.watch(filt + 8, OBS)
    else:
        await b.idle(filt + 8)
    got = {}
    for r in (qm.POS, qm.DIR, qm.ERR_CNT, qm.IDX_CNT):
        got[r] = await b.read(r)
    tag = f"FILT={filt} glitch on {'ABZ'[ch]} of width {w} from {base:03b}"
    if w <= filt:
        for r in got:
            assert got[r] == before[r], \
                f"edge {b.edge}: {tag} (isolated, width <= FILT): {qm.name(r)} = {got[r]:#x}, want unchanged {before[r]:#x}"
    elif w == filt + 1:
        if ch == 2:
            assert got[qm.IDX_CNT] == before[qm.IDX_CNT] + 1, \
                f"edge {b.edge}: {tag} (width FILT+1 passes): IDX_CNT {got[qm.IDX_CNT]}, want {before[qm.IDX_CNT] + 1}"
            assert got[qm.POS] == 0, f"edge {b.edge}: {tag} with ZCLR=1: POS {got[qm.POS]:#x}, want 0"
        else:
            assert got[qm.DIR] == ret_up, \
                f"edge {b.edge}: {tag} (width FILT+1 passes: a step and a step back): DIR {got[qm.DIR]}, want {ret_up}"
            assert got[qm.POS] == before[qm.POS], \
                f"edge {b.edge}: {tag}: POS {got[qm.POS]:#x}, want {before[qm.POS]:#x} (one step and one back)"
            assert got[qm.ERR_CNT] == before[qm.ERR_CNT], f"edge {b.edge}: {tag}: ERR_CNT changed"


@cocotb.test()
async def test_filter__isolated(dut):
    """孤立毛刺：宽度 1..FILT 被滤掉（位置、方向、错误、索引都不变），宽度 FILT+1 被采纳；FILT 取 0..255 两端和中间。"""
    rng = random.Random(0xF117E201)
    b = await new_bench(dut)
    for filt in (0, 1, 2, 3, 4, 7, 15, 64, 254, 255):
        if filt <= 7:
            widths = list(range(1, filt + 3))
        else:
            widths = sorted({1, 2, filt // 2, filt - 1, filt, filt + 1, filt + 2})
        for ch in (0, 1, 2):
            for w in widths:
                await isolated_glitch(b, rng, filt, ch, w, cycle_watch=filt <= 15)


@cocotb.test()
async def test_filter__noise(dut):
    """非孤立的情况（紧挨真实跳变、几相同时乱跳、运行中改 FILT）：每拍对照模型的逐拍规则。"""
    rng = random.Random(0xF117E202)
    b = await new_bench(dut)
    for filt in (0, 1, 2, 3, 5, 9):
        await b.config(ctrl=qm.ctrl_word(1, rng.randint(0, 1), filt), manual=0)
        await b.write(qm.INIT, qm.init_word(rng.getrandbits(32), 1))
        level = 0
        for _ in range(2500):
            r = rng.random()
            if r < 0.3:
                # 改一相（偶尔两相或 Z）
                k = rng.choice([1, 2, 1, 2, 4, 3, 5, 6, 7])
                level ^= k
                await b.write(qm.MANUAL, level)
            elif r < 0.33:
                nf = max(0, min(255, filt + rng.randint(-2, 2)))
                await b.write(qm.CTRL, qm.ctrl_word(1, rng.randint(0, 1), nf))
            else:
                await b.read(rng.choice(OBS))
        await b.idle(300)
        await b.read_all()


@cocotb.test()
async def test_filter__gen_glitch(dut):
    """发生器插入的毛刺：宽度在 FILT 两侧，放在步中间、紧挨跳变、跨步、最后一步之后；每拍读 STATUS 对照。"""
    rng = random.Random(0xF117E203)
    b = await new_bench(dut)
    for case in range(40):
        filt = rng.choice([1, 2, 3, 4, 6])
        per = rng.randint(filt + 1, filt + 12)
        steps = rng.randint(3, 12)
        gl = []
        for _ in range(rng.randint(1, 4)):
            w = max(1, filt + rng.choice([-1, 0, 0, 1, 1, 2]))
            gl.append(qm.glitch_word(rng.randint(0, steps - 1), rng.randint(0, 3 * per), w, rng.randint(0, 1)))
        await b.config(ctrl=qm.ctrl_word(0, 0, filt), vel_win=0, steps=steps, per=per,
                       cfg=qm.cfg_word(rng.randint(0, 1)), phase=rng.randint(0, 3), glitches=gl, illegals=[],
                       init=qm.init_word(rng.getrandbits(32), rng.randint(0, 1)), start=True)
        n = b.m.expected_D_minus_s() + 2
        await b.watch(n, [qm.STATUS, qm.STATUS, qm.POS, qm.STATUS, qm.DIR, qm.ERR_CNT])
        await b.wait_done()
        await b.read_all()
