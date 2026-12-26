"""生成 tests/board_vectors.json（spec 第 7 节），期望值全由 tests/qd_model.py 逐拍算出。

python3 tests/gen_board_vectors.py            # 写文件并做全部自检

组的构成（合同 assumptions“板测向量的构成”）：
- 没有只读的复位值组（board_check 判它不能失败）；复位值由 test_regs 在仿真里证明。
- 合同点名的 11 个固定组各一组（BOARD_REVERSE 紧跟一个预置了位置的正转组 REV_PRE）。
- 随机场景：发生器组（随机速度、方向、步数、FILT、毛刺、非法跳变、Z 间隔与 ZCLR、窗口长度）、
  MANUAL 组（FILT=0）、少量“接着上一组走”的组（不写 INIT/GEN_PHASE，同 BOARD_REVERSE 的规则）。
自检（任何一条不成立就报错，不写文件）：
1. 每个固定组的内容符合合同文字（assert_fixed）；
2. 两个 GLITCH 组：毛刺宽度 FILT 与 FILT+1 的模型期望在 reads/first 实际比对的值上不同，且差别落在 DIR 或 ERR_CNT 上
   （不依赖一拍级时间的痕迹，spec 第 7 节末）；
3. 从写出的 JSON 本身重放 3 遍：按两种节奏（每个访问紧挨着；随机间隔、完成后随机延迟）在模型上施加 writes/poll/reads，
   每个比对值都和文件里的期望相同，poll 次数不超过 most_reads（按每次读 2 拍算）；
4. 每组至少有一个比对值不是 0、不是全 1、也不等于上一次对同一寄存器的期望（循环到下一遍），所以什么都不做的板一定失败；
5. 每遍发生器运行总拍数不超过 3,000 万拍。
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import qd_model as qm  # noqa: E402
from qd_model import QuadDec, GRAY  # noqa: E402

OUT = os.path.join(HERE, "board_vectors.json")
SEED = 0x92D4CF
N_RANDOM_GEN = 270
N_RANDOM_MAN = 40
N_RANDOM_CONT = 12
CYCLE_BUDGET = 30_000_000
STATUS_REGS = {"STATUS": qm.STATUS, "GEN_STEP": qm.GEN_STEP, "POS": qm.POS, "ERR_CNT": qm.ERR_CNT}

GEN_READS = [qm.POS, qm.DIR, qm.ERR_CNT, qm.IDX_CNT, qm.STATUS, qm.GEN_STEP, qm.GEN_PHASE, qm.VEL_CNT] + \
    list(range(qm.VEL_BUF0, qm.VEL_BUF0 + 16))
MAN_READS = [qm.POS, qm.DIR, qm.ERR_CNT, qm.IDX_CNT, qm.STATUS]
MAN_STATUS_MASK = 0x75          # BUSY、QUIET、f_A/f_B/f_Z；DONE 属于上一次 START（循环到下一遍时不同），不比


# --------------------------------------------------------------------------- 组的描述
class Gen:
    """一个发生器组的配置。cont=True：BOARD_REVERSE 式，不写 MANUAL/GEN_PHASE/INIT。"""

    def __init__(self, gid, filt=0, zclr=0, vel_win=0, steps=0, per=1, gdir=0, zn=0, zw=0, phase=0,
                 glitches=(), illegals=(), pos=0, d=1, manual=0, cont=False):
        self.gid = gid
        self.filt, self.zclr, self.vel_win = filt, zclr, vel_win
        self.steps, self.per, self.gdir, self.zn, self.zw, self.phase = steps, per, gdir, zn, zw, phase
        self.glitches = [tuple(g) for g in glitches] + [(0, 0, 0, 0)] * (4 - len(glitches))
        self.illegals = [tuple(i) for i in illegals] + [(0, 0)] * (4 - len(illegals))
        self.pos, self.d, self.manual, self.cont = pos, d, manual, cont

    def writes(self):
        w = [(qm.CTRL, qm.ctrl_word(0, self.zclr, self.filt))]
        if not self.cont:
            w.append((qm.MANUAL, self.manual))
        w += [(qm.VEL_WIN, self.vel_win), (qm.GEN_STEPS, self.steps), (qm.GEN_PER, self.per),
              (qm.GEN_CFG, qm.cfg_word(self.gdir, self.zn, self.zw))]
        if not self.cont:
            w.append((qm.GEN_PHASE, self.phase))
        w += [(qm.GLITCH0 + i, qm.glitch_word(*g)) for i, g in enumerate(self.glitches)]
        w += [(qm.ILLEGAL0 + i, qm.illegal_word(*x)) for i, x in enumerate(self.illegals)]
        if not self.cont:
            w.append((qm.INIT, qm.init_word(self.pos, self.d)))
        w.append((qm.GEN_CTRL, 1))
        return w

    def with_widths(self, w):
        g = Gen(self.gid, self.filt, self.zclr, self.vel_win, self.steps, self.per, self.gdir, self.zn, self.zw,
                self.phase, [(G, O, w if W else 0, ph) for G, O, W, ph in self.glitches], self.illegals,
                self.pos, self.d, self.manual, self.cont)
        return g


class Man:
    """MANUAL 组：SRC=1、FILT=0，初始电平、INIT，再一串电平（spec 第 7 节规则 3）。"""

    def __init__(self, gid, zclr, levels, pos, d):
        self.gid, self.zclr, self.levels, self.pos, self.d = gid, zclr, levels, pos, d

    def writes(self):
        w = [(qm.CTRL, qm.ctrl_word(1, self.zclr, 0)), (qm.MANUAL, self.levels[0]),
             (qm.INIT, qm.init_word(self.pos, self.d))]
        w += [(qm.MANUAL, lv) for lv in self.levels[1:]]
        return w


# --------------------------------------------------------------------------- 模型上跑一组
def run_group(m: QuadDec, grp, gap=lambda: 0):
    """在模型 m 上施加组的写，等完成（或 QUIET），返回 (比对值 dict, 运行拍数 D)。"""
    D = 0
    for a, v in grp.writes():
        m.edge(write=1, addr=a, wdata=v)
        m.idle(gap())
    if isinstance(grp, Gen):
        s = m.start_edge
        assert m.busy or m.done, f"{grp.gid}: START not accepted"
        m.run_until(lambda x: x.done and not x.busy, 10_000_000)
        D = m.cyc - s
        assert D == m.run.E + grp.filt + 6, f"{grp.gid}: D={D}, spec formula {m.run.E + grp.filt + 6}"
        regs = GEN_READS
    else:
        m.run_until(lambda x: x.quiet(), 1000)
        regs = MAN_READS
    m.idle(gap())
    vals = {a: m.read_reg(a) for a in regs}
    if isinstance(grp, Man):
        vals[qm.STATUS] &= MAN_STATUS_MASK
    return vals, D


def fresh_after(grp_prev_state: QuadDec, grp):
    m = grp_prev_state.clone()
    return run_group(m, grp)


# --------------------------------------------------------------------------- 随机组
def rand_gen(rng, gid, cap=120_000):
    while True:
        r = rng.random()
        if r < 0.55:
            filt = rng.randint(0, 6)
        elif r < 0.9:
            filt = rng.randint(7, 40)
        elif r < 0.97:
            filt = rng.randint(41, 254)
        else:
            filt = 255
        r = rng.random()
        if r < 0.12:
            per = rng.randint(0, max(1, filt))                 # 比滤波短：步被滤掉或乱
        elif r < 0.4:
            per = rng.randint(filt + 1, filt + 4)              # 滤波极限附近
        elif r < 0.9:
            per = rng.randint(filt + 5, filt + 200)
        else:
            per = rng.randint(200, 3000)
        P = max(per, 1)
        steps = 0 if rng.random() < 0.03 else rng.randint(1, max(1, min(600, cap // P)))
        gdir = rng.randint(0, 1)
        zn = 0 if rng.random() < 0.45 else rng.randint(1, 60)
        zw = rng.choice([0, 1, 2, 3, rng.randint(1, 40), filt, filt + 1, rng.randint(1, 255)]) & 0xFF
        gls = []
        for _ in range(4):
            if steps and rng.random() < 0.45:
                W = rng.choice([1, max(1, filt), filt + 1, rng.randint(1, 2 * filt + 3)])
                gls.append((rng.randint(0, steps + 1), rng.randint(0, 3 * P), min(255, W), rng.randint(0, 1)))
            else:
                gls.append((rng.randint(0, 100), rng.randint(0, 100), 0, rng.randint(0, 1)))
        ils = []
        for _ in range(4):
            ils.append((rng.randint(0, steps + 2), int(rng.random() < 0.35)))
        if rng.random() < 0.15:
            pos = rng.choice([0x7FFFFF00, 0x80000000, 0xFFFFFF80, 0x0]) + rng.randint(0, 255)
        else:
            pos = rng.getrandbits(32)
        g = Gen(gid, filt=filt, zclr=rng.randint(0, 1), vel_win=0, steps=steps, per=per, gdir=gdir, zn=zn, zw=zw,
                phase=rng.randint(0, 3), glitches=gls, illegals=ils, pos=pos & qm.M32, d=rng.randint(0, 1),
                manual=rng.randint(0, 7))
        m = QuadDec()
        _, D = run_group(m, g)
        if D > cap:
            continue
        r = rng.random()
        if r < 0.1:
            g.vel_win = 0
        elif r < 0.15:
            g.vel_win = rng.randint(D + 1, 1 << 24)
        else:
            g.vel_win = rng.randint(1, max(1, D // rng.choice([3, 8, 16, 20])))
        return g


def rand_levels(rng, n, start=None):
    lv = rng.randint(0, 7) if start is None else start
    out = [lv]
    for _ in range(n):
        r = rng.random()
        ph = qm.GIDX[(lv & 1, (lv >> 1) & 1)]
        z = (lv >> 2) & 1
        if r < 0.55:
            ph = (ph + rng.choice([1, 1, 3])) & 3
        elif r < 0.7:
            ph = (ph + 2) & 3
        elif r < 0.85:
            z ^= 1
        else:
            ph = (ph + rng.choice([1, 3])) & 3
            z ^= 1
        a, b = GRAY[ph]
        lv = a | (b << 1) | (z << 2)
        out.append(lv)
    return out


def rand_man(rng, gid):
    return Man(gid, rng.randint(0, 1), rand_levels(rng, rng.randint(5, 60)), rng.getrandbits(32), rng.randint(0, 1))


# --------------------------------------------------------------------------- 固定组
def phase_after(g: Gen):
    """无非法槽、无毛刺影响时运行结束后的相位。"""
    return (g.phase + (-g.steps if g.gdir else g.steps)) & 3


def fwd_phase_toggles(p):
    """从相位 p 正转一步翻的是哪一相（0=A，1=B）。"""
    return 0 if p % 2 == 0 else 1


def glitch_group(gid, filt, W, P, steps, phase):
    """毛刺组：槽 0 在最后一步之后、翻“正转那一相”（穿过去：进一步退一步，DIR 变反转）；
    槽 1 回沿与另一相的跳变同拍（穿过去：一次非法跳变，ERR_CNT+1）；槽 2 孤立在步中间；槽 3 跨测速窗口边界。"""
    assert P >= W + filt + 2, "slot 1 needs room before the glitch"
    pf = (phase + steps) & 3
    g0 = (steps - 1, P + filt + 6, W, fwd_phase_toggles(pf))
    j1 = steps // 2
    pb = (phase + j1) & 3                         # 第 j1 步之前的相位
    y = fwd_phase_toggles(pb)                     # 第 j1 步翻的相
    O1 = P - (filt + 1) - 1                       # 宽 FILT+1 时 a + FILT+1 = (j1+1)·P：穿过去的宽度与跳变同拍
    g1 = (j1, O1, W, 1 - y)
    j2 = steps // 4
    pb2 = (phase + j2 + 1) & 3
    g2 = (j2, (P - W) // 2, W, rng_free_phase(pb2))
    wv = 5 * P
    j3 = (3 * steps) // 4
    O3 = 0
    g3 = (j3, O3, W, 0)
    return Gen(gid, filt=filt, zclr=0, vel_win=wv, steps=steps, per=P, gdir=0, zn=0, zw=0, phase=phase,
               glitches=[g0, g1, g2, g3], illegals=[], pos=0x00C0FFEE, d=1, manual=0)


def rng_free_phase(p):
    return p & 1


def compared_diff(a: dict, b: dict):
    return sorted(k for k in a if a[k] != b[k])


def fixed_groups(rng):
    fx = {}
    fx["BOARD_SPEED_SLOW"] = Gen("BOARD_SPEED_SLOW", filt=3, zclr=0, vel_win=10_000, steps=120, per=1500, gdir=0,
                                 phase=1, illegals=[(70, 1)], pos=0x00012345, d=0, manual=5)
    fx["BOARD_SPEED_MID"] = Gen("BOARD_SPEED_MID", filt=5, zclr=0, vel_win=3_000, steps=900, per=60, gdir=1,
                                zn=50, zw=8, phase=2, glitches=[(100, 7, 3, 0)], illegals=[(400, 1)],
                                pos=0x10000000, d=1, manual=2)
    fx["BOARD_SPEED_FAST"] = Gen("BOARD_SPEED_FAST", filt=6, zclr=0, vel_win=1_000, steps=3000, per=7, gdir=0,
                                 phase=0, pos=0xFFFF0000, d=0, manual=1)
    fx["REV_PRE"] = Gen("REV_PRE", filt=2, zclr=0, vel_win=1_500, steps=300, per=20, gdir=0, phase=3,
                        pos=1000, d=0, manual=0)
    fx["BOARD_REVERSE"] = Gen("BOARD_REVERSE", filt=2, zclr=0, vel_win=1_500, steps=500, per=25, gdir=1,
                              cont=True)
    fx["BOARD_GLITCH_FILTERED"] = glitch_group("BOARD_GLITCH_FILTERED", filt=5, W=5, P=24, steps=40, phase=1)
    fx["BOARD_GLITCH_PASS"] = glitch_group("BOARD_GLITCH_PASS", filt=3, W=4, P=20, steps=40, phase=2)
    fx["BOARD_ILLEGAL"] = Gen("BOARD_ILLEGAL", filt=2, zclr=0, vel_win=400, steps=200, per=10, gdir=0, phase=0,
                              illegals=[(17, 1), (63, 1), (64, 1), (150, 1)], pos=0x2000, d=0, manual=3)
    fx["BOARD_INDEX_CLR"] = Gen("BOARD_INDEX_CLR", filt=2, zclr=1, vel_win=500, steps=200, per=8, gdir=0, zn=37,
                                zw=5, phase=0, pos=0x5A5A5A5A, d=1, manual=0)
    fx["BOARD_INDEX_NOCLR"] = Gen("BOARD_INDEX_NOCLR", filt=2, zclr=0, vel_win=500, steps=200, per=8, gdir=0,
                                  zn=37, zw=5, phase=0, pos=0x5A5A5A5A, d=1, manual=0)
    fx["BOARD_WRAP"] = Gen("BOARD_WRAP", filt=1, zclr=0, vel_win=200, steps=100, per=6, gdir=0, phase=2,
                           pos=0x7FFFFFF0, d=0, manual=0)
    levels = [0]
    seq_rng = random.Random(0xA11)
    levels = rand_levels(seq_rng, 80, start=0)
    fx["BOARD_MANUAL"] = Man("BOARD_MANUAL", 0, levels, 0x00FACE00, 0)
    return fx


def assert_fixed(fx, pre_states):
    """合同文字的断言（生成器自己核对每个固定组）。pre_states[gid]：该组施加之前的模型状态。"""
    def res(gid):
        return run_group(pre_states[gid].clone(), fx[gid])

    s = fx["BOARD_SPEED_SLOW"]
    assert s.per >= 1000 and s.steps >= 50, "BOARD_SPEED_SLOW: at least 1,000 cycles per step"
    v, D = res("BOARD_SPEED_SLOW")
    assert v[qm.VEL_CNT] >= 4 and any(v[qm.VEL_BUF0 + k] for k in range(16)), "SLOW: velocity buffers compared"
    m = fx["BOARD_SPEED_MID"]
    assert 20 <= m.per <= 200, "BOARD_SPEED_MID: 20 to 200 cycles per step"
    f = fx["BOARD_SPEED_FAST"]
    assert f.filt >= 1 and max(f.per, 1) <= f.filt + 4 and max(f.per, 1) >= f.filt + 1, "BOARD_SPEED_FAST: PER <= FILT+4"
    v, _ = res("BOARD_SPEED_FAST")
    want = (f.pos + f.steps) & qm.M32
    assert v[qm.POS] == qm.sext32(want), "FAST: every step must pass the filter at PER = FILT+1"
    # REVERSE
    pre, rev = fx["REV_PRE"], fx["BOARD_REVERSE"]
    assert pre.gdir == 0 and not pre.cont and pre.steps > 0, "REV_PRE: a forward run with INIT"
    assert any(a == qm.INIT for a, _ in pre.writes()), "REV_PRE presets the position"
    ws = [a for a, _ in rev.writes()]
    assert rev.gdir == 1 and qm.INIT not in ws and qm.GEN_PHASE not in ws and qm.POS not in ws and \
        qm.MANUAL not in ws, "BOARD_REVERSE: GDIR=1, no INIT/GEN_PHASE/POS/MANUAL write"
    v, _ = res("BOARD_REVERSE")
    assert v[qm.DIR] == 0, "REVERSE: direction reverse at the end"
    negs = [k for k in range(16) if v[qm.VEL_BUF0 + k] >> 63]
    assert len(negs) >= 4, f"REVERSE: negative windows in the velocity buffer ({negs})"
    want = (pre.pos + pre.steps - rev.steps) & qm.M32
    assert v[qm.POS] == qm.sext32(want), "REVERSE: position continues from REV_PRE"
    # GLITCH
    for gid, filtered in (("BOARD_GLITCH_FILTERED", True), ("BOARD_GLITCH_PASS", False)):
        g = fx[gid]
        ws = [W for _, _, W, _ in g.glitches if W]
        assert ws, gid
        if filtered:
            assert g.filt >= 1 and all(W == g.filt for W in ws), f"{gid}: widths <= FILT, FILT >= 1"
            alt = g.with_widths(g.filt + 1)
        else:
            assert all(W == g.filt + 1 for W in ws), f"{gid}: widths > FILT"
            alt = g.with_widths(g.filt)
        v0 = run_group(pre_states[gid].clone(), g)[0]
        v1 = run_group(pre_states[gid].clone(), alt)[0]
        diff = compared_diff(v0, v1)
        assert qm.DIR in diff and qm.ERR_CNT in diff, \
            f"{gid}: widths FILT vs FILT+1 must differ in DIR and ERR_CNT (not timing-dependent traces): differ in {[qm.name(r) for r in diff]}"
        nog = g.with_widths(0)
        v2 = run_group(pre_states[gid].clone(), nog)[0]
        if filtered:
            assert v0 == v2, f"{gid}: with the glitches filtered the reads equal a run with no glitch"
        print(f"  {gid}: FILT={g.filt} widths {ws}; FILT/FILT+1 differ in {[qm.name(r) for r in diff]}")
    il = fx["BOARD_ILLEGAL"]
    eff = {K for K, en in il.illegals if en and K < il.steps}
    assert len(eff) >= 3, "BOARD_ILLEGAL: several illegal changes"
    v, _ = res("BOARD_ILLEGAL")
    assert v[qm.ERR_CNT] == len(eff), "ILLEGAL: ERR_CNT"
    for gid, zclr in (("BOARD_INDEX_CLR", 1), ("BOARD_INDEX_NOCLR", 0)):
        g = fx[gid]
        assert g.zclr == zclr and g.zn > 0 and g.zw >= g.filt + 1 and g.steps // g.zn >= 2, gid
        v, _ = res(gid)
        n = g.steps // g.zn
        assert v[qm.IDX_CNT] == n, f"{gid}: IDX_CNT"
        want = (g.steps - n * g.zn) if zclr else (g.pos + g.steps)
        assert v[qm.POS] == qm.sext32(want & qm.M32), f"{gid}: POS {v[qm.POS]:#x} want {want:#x}"
    w = fx["BOARD_WRAP"]
    assert 0x7FFFFF00 <= w.pos <= 0x7FFFFFFF and w.gdir == 0 and w.pos + w.steps > 0x7FFFFFFF, "BOARD_WRAP"
    v, _ = res("BOARD_WRAP")
    assert v[qm.POS] >> 63 and v[qm.POS] == qm.sext32(w.pos + w.steps), "WRAP: position wrapped negative"
    mn = fx["BOARD_MANUAL"]
    assert not hasattr(mn, "filt")
    v, _ = res("BOARD_MANUAL")
    assert v[qm.ERR_CNT] >= 3 and v[qm.POS] != qm.sext32(mn.pos), "BOARD_MANUAL: steps and illegal changes"


# --------------------------------------------------------------------------- 文件
def hx(v):
    return f"0x{v & qm.M64:x}"


def build():
    rng = random.Random(SEED)
    fx = fixed_groups(rng)
    seq = []
    rnd = []
    for i in range(N_RANDOM_GEN):
        rnd.append(rand_gen(rng, f"RAND_GEN_{i:03d}"))
    for i in range(N_RANDOM_MAN):
        rnd.append(rand_man(rng, f"RAND_MAN_{i:03d}"))
    rng.shuffle(rnd)
    # 接着走的组：放在一个发生器组后面（不能放在第一组）
    conts = []
    for i in range(N_RANDOM_CONT):
        c = rand_gen(rng, f"RAND_CONT_{i:02d}", cap=40_000)
        c.cont = True
        conts.append(c)
    fixed_order = ["BOARD_SPEED_SLOW", "BOARD_SPEED_MID", "BOARD_SPEED_FAST", "REV_PRE", "BOARD_GLITCH_FILTERED",
                   "BOARD_GLITCH_PASS", "BOARD_ILLEGAL", "BOARD_INDEX_CLR", "BOARD_INDEX_NOCLR", "BOARD_WRAP",
                   "BOARD_MANUAL"]
    # 固定组均匀插入
    body = list(rnd)
    step = len(body) // (len(fixed_order) + 1)
    for k, gid in enumerate(fixed_order):
        body.insert((k + 1) * step + k, fx[gid])
    i = body.index(fx["REV_PRE"])
    body.insert(i + 1, fx["BOARD_REVERSE"])
    for c in conts:
        while True:
            j = rng.randrange(1, len(body))
            if isinstance(body[j - 1], Gen) and not isinstance(body[j], Gen) or \
                    (isinstance(body[j - 1], Gen) and body[j].gid != "BOARD_REVERSE" and not body[j].cont
                     and body[j - 1].gid != "REV_PRE"):
                body.insert(j, c)
                break
    seq = body

    # ---- 模型：从复位起跑一遍，算期望（第 1 遍），再继续跑两遍核对相同
    m = QuadDec()
    pre_states = {}
    first_vals = {a: m.read_reg(a) for a in qm.DEFINED}
    for a in qm.DEFINED:
        assert first_vals[a] == qm.RESET_VALUES[a]
    exp = {}
    Ds = {}
    for g in seq:
        pre_states[g.gid] = m.clone()
        vals, D = run_group(m, g)
        exp[g.gid] = vals
        Ds[g.gid] = D
    for pas in (2, 3):
        for g in seq:
            vals, _ = run_group(m, g)
            assert vals == exp[g.gid], f"{g.gid}: pass {pas} reads differ from pass 1: " \
                f"{[qm.name(r) for r in compared_diff(vals, exp[g.gid])]}"
    assert_fixed(fx, pre_states)
    total = sum(Ds.values())
    assert total <= CYCLE_BUDGET, f"generator cycles per pass {total} > {CYCLE_BUDGET}"

    # 不设只读的复位值组：[engine job] 判它“静止的板也会通过”（not_measured），会让
    # vector_groups_not_passed 不为 0；复位值由 test_regs 在仿真里证明（spec 第 7 节规则 6 的复位值组因此不放）。
    groups = []
    for g in seq:
        e = exp[g.gid]
        grp = {"id": g.gid, "writes": [[a, hx(v)] for a, v in g.writes()]}
        if isinstance(g, Gen):
            grp["poll"] = [{"register": qm.STATUS, "expect": "0x2", "mask": "0x3", "most_reads": Ds[g.gid] // 2 + 200}]
            grp["reads"] = [[a, hx(e[a])] for a in GEN_READS]
            grp["observe"] = [qm.VEL_LAST]
        else:
            grp["poll"] = [{"register": qm.STATUS, "expect": "0x4", "mask": "0x4", "most_reads": 400}]
            grp["reads"] = [[a, hx(e[a]), hx(MAN_STATUS_MASK)] if a == qm.STATUS else [a, hx(e[a])] for a in MAN_READS]
            grp["observe"] = [qm.VEL_LAST]
        groups.append(grp)
    doc = {"runs": 3, "groups": groups, "status": STATUS_REGS}
    return doc, total, seq


# --------------------------------------------------------------------------- 从文件本身重放
def num(x):
    return int(x, 0) if isinstance(x, str) else int(x)


def replay(doc, pace_rng=None, runs=3):
    """在模型上按文件施加：pace_rng None = 每个访问紧挨着（写后紧跟访问）；否则随机间隔。"""
    m = QuadDec()

    def gap():
        return 0 if pace_rng is None else pace_rng.choice([0, 0, 1, 2, 5, 16, 40, 300])

    def pgap():
        return 1 if pace_rng is None else pace_rng.choice([1, 2, 16, 40, 400, 3000])

    bad = []
    for run in range(runs):
        for g in doc["groups"]:
            for a, v in g.get("writes", []):
                m.edge(write=1, addr=num(a), wdata=num(v))
                m.idle(gap())
            for p in g.get("poll", []):
                n = 0
                mask = num(p["mask"])
                while True:
                    _, rd = m.edge(read=1, addr=num(p["register"]))
                    n += 1
                    if rd & mask == num(p["expect"]) & mask:
                        break
                    assert n < p["most_reads"], f"{g['id']}: poll not met within most_reads={p['most_reads']}"
                    m.idle(pgap() if n > 3 else 1)
                m.idle(gap())
            if pace_rng is not None and pace_rng.random() < 0.2:
                m.idle(pace_rng.randint(1, 20000))
            for r in g.get("reads", []):
                _, rd = m.edge(read=1, addr=num(r[0]))
                mask = num(r[2]) if len(r) > 2 else qm.M64
                if rd & mask != num(r[1]) & mask:
                    bad.append((run, g["id"], qm.name(num(r[0])), hex(rd), r[1]))
                m.idle(gap())
            if run == 0:
                for r in g.get("first", []):
                    _, rd = m.edge(read=1, addr=num(r[0]))
                    if rd != num(r[1]):
                        bad.append((run, g["id"], "first " + qm.name(num(r[0])), hex(rd), r[1]))
            for a in g.get("observe", []):
                m.edge(read=1, addr=num(a))
            for a in doc["status"].values():
                m.edge(read=1, addr=num(a))
    assert not bad, f"replay mismatches: {bad[:10]} ({len(bad)} in all)"


def can_fail_check(doc):
    """每组至少一个比对值：不是 0、不是全 1（掩码下）、不等于上一次对同一寄存器的期望（循环）。"""
    last = {}
    weak = []
    for pas in range(2):
        for g in doc["groups"]:
            ok = False
            entries = list(g.get("reads", [])) + (list(g.get("first", [])) if pas == 0 else [])
            for r in entries:
                a, v = num(r[0]), num(r[1])
                mask = num(r[2]) if len(r) > 2 else qm.M64
                mv = v & mask
                if mv != 0 and mv != mask and last.get(a) != mv:
                    ok = True
            for r in entries:
                a, v = num(r[0]), num(r[1])
                mask = num(r[2]) if len(r) > 2 else qm.M64
                last[a] = v & mask
            if pas == 1 and not ok and g["id"] != "RESET_STATE":
                weak.append(g["id"])
    assert not weak, f"groups a do-nothing board might pass: {weak}"


def main():
    selfcheck = qm.selfcheck(100)
    assert selfcheck
    doc, total, seq = build()
    replay(doc, None)
    replay(doc, random.Random(7))
    replay(doc, random.Random(8), runs=2)
    can_fail_check(doc)
    text = json.dumps(doc, separators=(",", ":"))
    with open(OUT, "w") as f:
        f.write(text)
    n_gen = sum(isinstance(g, Gen) for g in seq)
    acc = sum(len(g.get("writes", [])) + len(g.get("reads", [])) + len(g.get("first", [])) +
              len(g.get("observe", [])) + 4 for g in doc["groups"])
    print(f"groups {len(doc['groups'])} (generator {n_gen}, manual {len(seq) - n_gen}); "
          f"generator cycles per pass {total:,}; accesses per run without polls {acc:,}; "
          f"bytes {len(text):,}; sha256 {hashlib.sha256(text.encode()).hexdigest()}")


if __name__ == "__main__":
    main()
