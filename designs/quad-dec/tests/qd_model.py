"""quad_dec 的逐拍参考模型（按 spec/architecture.md 第 3 到 6 节写，Verifier 独立编写，不读 RTL）。

一次 edge() 调用 = clk 的一个上升沿：参数是该沿采到的总线输入，返回该沿之后的 (reg_rvalid, reg_rdata)。
idle(n) 是 n 个没有总线访问的沿，安静段按算术快进（结果与逐拍完全相同，selfcheck() 对拍验证）。

滤波、解码的写法参考 IP 库 ip:vulcan/ip/quadrature_decoder/tests/ref_quadrature.py，
但复位、INIT、写优先级、方向复位值（1）、32 位补码回绕、错误/索引计数和测速都按本单 spec。
"""

from __future__ import annotations

import copy
import random

GRAY = [(0, 0), (1, 0), (1, 1), (0, 1)]          # {A,B} 在相位 0..3
GIDX = {g: i for i, g in enumerate(GRAY)}
M32 = 0xFFFFFFFF
M64 = (1 << 64) - 1
ID_VALUE = 0x5155414400000001

# 寄存器索引（spec 第 6 节）
ID, CTRL, MANUAL, STATUS, POS, DIR, ERR_CNT, IDX_CNT, INIT, VEL_WIN, VEL_CNT, VEL_LAST = range(12)
GEN_CTRL, GEN_STEPS, GEN_PER, GEN_CFG, GEN_PHASE, GEN_STEP = 16, 17, 18, 19, 20, 21
GLITCH0, ILLEGAL0, VEL_BUF0 = 24, 28, 32

NAMES = {ID: "ID", CTRL: "CTRL", MANUAL: "MANUAL", STATUS: "STATUS", POS: "POS", DIR: "DIR",
         ERR_CNT: "ERR_CNT", IDX_CNT: "IDX_CNT", INIT: "INIT", VEL_WIN: "VEL_WIN", VEL_CNT: "VEL_CNT",
         VEL_LAST: "VEL_LAST", GEN_CTRL: "GEN_CTRL", GEN_STEPS: "GEN_STEPS", GEN_PER: "GEN_PER",
         GEN_CFG: "GEN_CFG", GEN_PHASE: "GEN_PHASE", GEN_STEP: "GEN_STEP"}
for _i in range(4):
    NAMES[GLITCH0 + _i] = f"GLITCH{_i}"
    NAMES[ILLEGAL0 + _i] = f"ILLEGAL{_i}"
for _i in range(16):
    NAMES[VEL_BUF0 + _i] = f"VEL_BUF{_i}"
DEFINED = sorted(NAMES)

# 可写寄存器读回的位（spec 第 6 节）
RW_MASK = {CTRL: 0xFF03, MANUAL: 0x7, VEL_WIN: 0x1FFFFFF, GEN_STEPS: M32, GEN_PER: 0xFFFF,
           GEN_CFG: 0xFFFFFF01, GEN_PHASE: 0x3,
           **{GLITCH0 + i: (1 << 57) - 1 for i in range(4)},
           **{ILLEGAL0 + i: (1 << 33) - 1 for i in range(4)}}
GEN_CFG_REGS = {GEN_STEPS, GEN_PER, GEN_CFG, GEN_PHASE} | {GLITCH0 + i for i in range(4)} | \
    {ILLEGAL0 + i for i in range(4)} | {VEL_WIN}

# 复位值（spec 第 6 节表），与模型无关地写出，test_regs 用它核对
RESET_VALUES = {a: 0 for a in DEFINED}
RESET_VALUES[ID] = ID_VALUE
RESET_VALUES[STATUS] = 0x4
RESET_VALUES[DIR] = 1

INF = 1 << 62


def name(a: int) -> str:
    return NAMES.get(a, f"reg[{a:#x}]")


def sext32(x: int) -> int:
    x &= M32
    return (x | 0xFFFFFFFF00000000) if x & 0x80000000 else x


def s64(v: int) -> int:
    return v & M64


def to_signed32(x: int) -> int:
    x &= M32
    return x - (1 << 32) if x & 0x80000000 else x


def glitch_word(G=0, O=0, W=0, ph=0) -> int:
    return (G & M32) | ((O & 0xFFFF) << 32) | ((W & 0xFF) << 48) | ((ph & 1) << 56)


def illegal_word(K=0, en=0) -> int:
    return (K & M32) | ((en & 1) << 32)


def cfg_word(gdir=0, zn=0, zw=0) -> int:
    return (gdir & 1) | ((zn & 0xFFFF) << 8) | ((zw & 0xFF) << 24)


def ctrl_word(src=0, zclr=0, filt=0) -> int:
    return (src & 1) | ((zclr & 1) << 1) | ((filt & 0xFF) << 8)


def init_word(pos=0, d=1) -> int:
    return (pos & M32) | ((d & 1) << 32)


class Run:
    """一次被接受的 START 的常量（忙时配置写被忽略，所以运行中不变）。"""

    __slots__ = ("P", "steps", "dstep", "ill", "gl", "zper", "zmax", "zw", "E")

    def __init__(self, m: "QuadDec"):
        self.P = max(m.per, 1)
        self.steps = m.steps
        self.dstep = 3 if m.gdir else 1
        self.ill = {w & M32 for w in m.illegal if (w >> 32) & 1 and (w & M32) < m.steps}
        gl = []
        for w in m.glitch:
            G, O, W, ph = w & M32, (w >> 32) & 0xFFFF, (w >> 48) & 0xFF, (w >> 56) & 1
            if W and G < m.steps:
                a = G * self.P + O + 1
                gl.append((a, a + W, ph))
        self.gl = gl
        if m.zn and m.zw and m.steps:
            self.zper = m.zn * self.P
            self.zmax = m.steps // m.zn
        else:
            self.zper = 0
            self.zmax = 0
        self.zw = m.zw
        if m.steps == 0:
            self.E = 0
        else:
            E = m.steps * self.P
            for a, b, _ in gl:
                E = max(E, b)
            if self.zper and self.zmax >= 1:
                E = max(E, self.zmax * self.zper + self.zw)
            self.E = E


class QuadDec:
    def __init__(self):
        self.cyc = 0
        self.stats = {"edges": 0, "single": 0, "skipped": 0, "steps": 0, "illegal": 0, "index": 0,
                      "closures": 0, "starts": 0, "init": 0}
        self.reset_state()

    # ------------------------------------------------------------------ 状态
    def reset_state(self):
        self.src_sel = 0
        self.zclr = 0
        self.filt = 0
        self.manual = 0
        self.vel_win = 0
        self.steps = 0
        self.per = 0
        self.gdir = 0
        self.zn = 0
        self.zw = 0
        self.p = 0
        self.glitch = [0, 0, 0, 0]
        self.illegal = [0, 0, 0, 0]
        self.s1 = [0, 0, 0]
        self.s2 = [0, 0, 0]
        self.f = [0, 0, 0]
        self.fc = [0, 0, 0]
        self.pos = 0
        self.dir = 1
        self.err = 0
        self.idx = 0
        self.wc = 0
        self.net = 0
        self.vcnt = 0
        self.vbuf = [0] * 16
        self.vlast = 0
        self.busy = 0
        self.done = 0
        self.gstep = 0
        self.t = 0
        self.tc = None
        self.run = None
        self.start_edge = None

    def clone(self) -> "QuadDec":
        return copy.deepcopy(self)

    # ------------------------------------------------------------------ 组合量
    def gen_out(self):
        a, b = GRAY[self.p]
        z = 0
        if self.busy:
            r = self.run
            t = self.t
            gla = glb = 0                      # 同一相的毛刺重叠时取或，再异或到基本电平上（spec 第 4.2 节）
            for g0, g1, ph in r.gl:
                if g0 <= t < g1:
                    if ph:
                        glb = 1
                    else:
                        gla = 1
            a ^= gla
            b ^= glb
            if r.zper and t >= r.zper:
                mm = t // r.zper
                if mm > r.zmax:
                    mm = r.zmax
                if mm >= 1 and t < mm * r.zper + r.zw:
                    z = 1
        return [a, b, z]

    def src(self):
        if self.src_sel:
            m = self.manual
            return [m & 1, (m >> 1) & 1, (m >> 2) & 1]
        return self.gen_out()

    def quiet(self, src=None) -> int:
        if src is None:
            src = self.src()
        return int(src == self.s1 == self.s2 == self.f)

    def status(self, src=None) -> int:
        f = self.f
        return (self.busy | (self.done << 1) | (self.quiet(src) << 2) |
                (f[0] << 4) | (f[1] << 5) | (f[2] << 6))

    def read_reg(self, a: int, src=None) -> int:
        """沿之前的寄存器值（读请求那个沿之前）。"""
        if a == ID:
            return ID_VALUE
        if a == CTRL:
            return self.src_sel | (self.zclr << 1) | (self.filt << 8)
        if a == MANUAL:
            return self.manual
        if a == STATUS:
            return self.status(src)
        if a == POS:
            return sext32(self.pos)
        if a == DIR:
            return self.dir
        if a == ERR_CNT:
            return self.err
        if a == IDX_CNT:
            return self.idx
        if a == VEL_WIN:
            return self.vel_win
        if a == VEL_CNT:
            return self.vcnt
        if a == VEL_LAST:
            return s64(self.vlast)
        if a == GEN_STEPS:
            return self.steps
        if a == GEN_PER:
            return self.per
        if a == GEN_CFG:
            return self.gdir | (self.zn << 8) | (self.zw << 24)
        if a == GEN_PHASE:
            return self.p
        if a == GEN_STEP:
            return self.gstep
        if GLITCH0 <= a < GLITCH0 + 4:
            return self.glitch[a - GLITCH0]
        if ILLEGAL0 <= a < ILLEGAL0 + 4:
            return self.illegal[a - ILLEGAL0]
        if VEL_BUF0 <= a < VEL_BUF0 + 16:
            return s64(self.vbuf[a - VEL_BUF0])
        return 0          # INIT、GEN_CTRL 读 0；未定义地址读 0

    # ------------------------------------------------------------------ 一个沿
    def edge(self, read=0, write=0, addr=0, wdata=0, rst_n=1):
        self.cyc += 1
        st = self.stats
        st["edges"] += 1
        st["single"] += 1
        if not rst_n:
            self.reset_state()
            return 0, 0
        src = self.src()
        filt = self.filt
        busy0 = self.busy
        if read:
            rv, rd = 1, self.read_reg(addr, src)
        else:
            rv, rd = 0, 0
        w = addr if write else -1

        # ---- 解码核（第 3 节）
        d = 0
        if w == INIT:
            self.s1 = list(src)
            self.s2 = list(src)
            self.f = list(src)
            self.fc = [0, 0, 0]
            self.pos = wdata & M32
            self.dir = (wdata >> 32) & 1
            self.err = 0
            self.idx = 0
            st["init"] += 1
        else:
            s2 = self.s2
            f = self.f
            fc = self.fc
            fn = [f[0], f[1], f[2]]
            for i in (0, 1, 2):
                if s2[i] != f[i]:
                    if fc[i] >= filt:
                        fn[i] = s2[i]
                        fc[i] = 0
                    else:
                        fc[i] += 1
                else:
                    fc[i] = 0
            self.s2 = self.s1
            self.s1 = src
            da = fn[0] != f[0]
            db = fn[1] != f[1]
            step = da != db
            illegal = da and db
            up = 0
            if step:
                up = int(GIDX[(fn[0], fn[1])] == (GIDX[(f[0], f[1])] + 1) % 4)
                st["steps"] += 1
            if illegal:
                st["illegal"] += 1
            idxev = f[2] == 0 and fn[2] == 1
            if idxev:
                st["index"] += 1
            if w == POS:
                self.pos = wdata & M32
            elif idxev and self.zclr:
                self.pos = 0
            elif step:
                self.pos = (self.pos + (1 if up else -1)) & M32
            if step:
                self.dir = up
                d = 1 if up else -1
            if w == ERR_CNT:
                self.err = 0
            elif illegal:
                self.err = (self.err + 1) & M32
            if w == IDX_CNT:
                self.idx = 0
            elif idxev:
                self.idx = (self.idx + 1) & M32
            self.f = fn

        # ---- 测速（第 5 节）
        start_acc = w == GEN_CTRL and (wdata & 1) and not busy0
        if start_acc:
            self.wc = 0
            self.net = 0
            self.vcnt = 0
            self.vbuf = [0] * 16
            self.vlast = 0
        elif w == VEL_WIN and not busy0:
            # 被接受的 VEL_WIN 写：wc、net 清 0，这一沿不关窗，本沿步事件丢弃（spec 第 5 节）
            self.wc = 0
            self.net = 0
        else:
            wv = self.vel_win
            if wv == 0:
                self.wc = 0
                self.net = 0
            elif self.wc == wv - 1:
                v = self.net + d
                self.vlast = v
                st["closures"] += 1
                if busy0 and self.vcnt < 16:
                    self.vbuf[self.vcnt] = v
                    self.vcnt += 1
                self.wc = 0
                self.net = 0
            else:
                self.wc += 1
                self.net += d

        # ---- 发生器（第 4 节）
        if start_acc:
            self.run = Run(self)
            self.busy = 1
            self.done = 0
            self.gstep = 0
            self.t = 0
            self.tc = None
            self.start_edge = self.cyc
            st["starts"] += 1
        elif busy0:
            r = self.run
            t = self.t + 1
            self.t = t
            P = r.P
            if t % P == 0:
                j = t // P - 1
                if 0 <= j < r.steps:
                    self.p = (self.p + (2 if j in r.ill else r.dstep)) & 3
                    self.gstep = j + 1
            if t == r.E + 1:
                self.tc = 0
            elif t > r.E + 1:
                if self.tc >= filt + 4:
                    self.done = 1
                    self.busy = 0
                else:
                    self.tc += 1

        # ---- 其余寄存器写
        if w == CTRL:
            self.src_sel = wdata & 1
            self.zclr = (wdata >> 1) & 1
            self.filt = (wdata >> 8) & 0xFF
        elif w == MANUAL:
            self.manual = wdata & 7
        elif w in GEN_CFG_REGS and not busy0:
            if w == VEL_WIN:
                self.vel_win = wdata & 0x1FFFFFF
            elif w == GEN_STEPS:
                self.steps = wdata & M32
            elif w == GEN_PER:
                self.per = wdata & 0xFFFF
            elif w == GEN_CFG:
                self.gdir = wdata & 1
                self.zn = (wdata >> 8) & 0xFFFF
                self.zw = (wdata >> 24) & 0xFF
            elif w == GEN_PHASE:
                self.p = wdata & 3
            elif GLITCH0 <= w < GLITCH0 + 4:
                self.glitch[w - GLITCH0] = wdata & ((1 << 57) - 1)
            elif ILLEGAL0 <= w < ILLEGAL0 + 4:
                self.illegal[w - ILLEGAL0] = wdata & ((1 << 33) - 1)
        return rv, rd

    # ------------------------------------------------------------------ 快进
    def _skippable(self, n: int) -> int:
        """从现在起最多能按“什么都不发生”快进多少个沿（不含会发生事件的那个沿）。"""
        src = self.src()
        s1, s2, f = self.s1, self.s2, self.f
        if src != s1 or s1 != s2:
            return 0
        k = n
        filt = self.filt
        for i in (0, 1, 2):
            if f[i] != s2[i]:
                m = max(0, filt - self.fc[i])        # 第 m+1 个沿采纳
                if m < k:
                    k = m
        if k <= 0:
            return 0
        if self.busy:
            r = self.run
            t = self.t
            te = INF
            if self.gstep < r.steps:
                te = (self.gstep + 1) * r.P
            for g0, g1, _ in r.gl:
                if g0 > t:
                    te = min(te, g0)
                elif g1 > t:
                    te = min(te, g1)
            if r.zper and r.zmax >= 1:
                mm = t // r.zper
                if mm < r.zmax:
                    te = min(te, (mm + 1) * r.zper)
                mm = min(mm, r.zmax)
                if mm >= 1 and mm * r.zper + r.zw > t:
                    te = min(te, mm * r.zper + r.zw)
            if t < r.E + 1:
                te = min(te, r.E + 1)
            else:
                te = min(te, t + 1 + max(0, filt + 4 - self.tc))
            kg = te - t - 1
            if kg < k:
                k = kg
        return max(k, 0)

    def _skip(self, k: int):
        """k 个沿：信号链稳定、发生器输出不变、没有采纳、没有总线访问、busy 不变。"""
        self.cyc += k
        st = self.stats
        st["edges"] += k
        st["skipped"] += k
        f, s2, fc = self.f, self.s2, self.fc
        for i in (0, 1, 2):
            if f[i] != s2[i]:
                fc[i] += k
            else:
                fc[i] = 0
        wv = self.vel_win
        if wv == 0:
            self.wc = 0
            self.net = 0
        elif self.wc > wv - 1:
            self.wc += k
        else:
            e1 = wv - self.wc
            if k < e1:
                self.wc += k
            else:
                c = 1 + (k - e1) // wv
                st["closures"] += c
                self.vlast = self.net if c == 1 else 0
                if self.busy:
                    for i in range(c):
                        if self.vcnt >= 16:
                            break
                        self.vbuf[self.vcnt] = self.net if i == 0 else 0
                        self.vcnt += 1
                self.wc = (k - e1) % wv
                self.net = 0
        if self.busy:
            self.t += k
            if self.tc is not None:
                self.tc += k

    def idle(self, n: int, stop=None, fast=True):
        """n 个没有总线访问的沿（stop(model) 为真时提前停，返回实际走过的沿数）。"""
        done = 0
        while done < n:
            if stop is not None and stop(self):
                break
            k = self._skippable(n - done) if fast else 0
            if k > 0:
                self._skip(k)
                done += k
            else:
                self.edge()
                done += 1
        return done

    def run_until(self, stop, limit: int, fast=True) -> int:
        n = self.idle(limit, stop=stop, fast=fast)
        if not stop(self):
            raise RuntimeError(f"model: condition not reached within {limit} edges")
        return n

    # ------------------------------------------------------------------ 工具
    def expected_D_minus_s(self) -> int:
        """一次运行的完成沿相对 START 沿（FILT 不变时，spec 第 4.2 节公式）。"""
        return self.run.E + self.filt + 6


def selfcheck(n_cases=300, seed=1):
    """快进与逐拍对拍；再核对 spec 第 4.2 节的例子。"""
    # spec 的例子：FILT=1，P=3，STEPS=2，GDIR=0，p=0：解码器在 s+7、s+10 各计 +1，D=s+13
    m = QuadDec()
    m.edge(write=1, addr=CTRL, wdata=ctrl_word(0, 0, 1))
    m.edge(write=1, addr=GEN_STEPS, wdata=2)
    m.edge(write=1, addr=GEN_PER, wdata=3)
    m.edge(write=1, addr=INIT, wdata=init_word(0, 1))
    m.edge(write=1, addr=GEN_CTRL, wdata=1)
    s = m.cyc
    seen = []
    while not m.done:
        before = m.pos
        m.edge()
        if m.pos != before:
            seen.append(m.cyc - s)
    assert seen == [7, 10], f"spec 4.2 example: steps at {seen}, want [7, 10]"
    assert m.cyc - s == 13, f"spec 4.2 example: D = s+{m.cyc - s}, want s+13"

    # 同相两个重叠毛刺：取或（B 相在 t=3..5 反相一次，不是 3..4 反相、5 又回去）
    m = QuadDec()
    m.edge(write=1, addr=GEN_STEPS, wdata=1)
    m.edge(write=1, addr=GEN_PER, wdata=20)
    m.edge(write=1, addr=GLITCH0, wdata=glitch_word(0, 2, 2, 1))       # a=3，沿 3..4
    m.edge(write=1, addr=GLITCH0 + 1, wdata=glitch_word(0, 2, 3, 1))   # a=3，沿 3..5
    m.edge(write=1, addr=GEN_CTRL, wdata=1)
    outs = []
    for _ in range(8):
        m.edge()
        outs.append(m.gen_out()[1])
    assert outs == [0, 0, 1, 1, 1, 0, 0, 0], f"overlapping glitches: B after edges s+1..s+8 = {outs}"

    rng = random.Random(seed)
    for case in range(n_cases):
        a = QuadDec()
        for _ in range(rng.randint(0, 3)):
            a.edge()
        ops = random_program(rng)
        b = a.clone()
        for op in ops:
            if op[0] == "idle":
                a.idle(op[1], fast=True)
                b.idle(op[1], fast=False)
            else:
                a.edge(*op)
                b.edge(*op)
            sa = {r: a.read_reg(r) for r in DEFINED}
            sb = {r: b.read_reg(r) for r in DEFINED}
            if sa != sb or a.cyc != b.cyc:
                diff = {name(r): (hex(sa[r]), hex(sb[r])) for r in DEFINED if sa[r] != sb[r]}
                raise AssertionError(f"selfcheck case {case}: fast != slow after {op}: {diff}")
    return True


def random_program(rng: random.Random):
    """自检用的随机操作序列：配置、启动、空闲、MANUAL 乱写。"""
    ops = []
    filt = rng.choice([0, 0, 1, 2, 3, 5, 9])
    ops.append((0, 1, CTRL, ctrl_word(rng.randint(0, 1), rng.randint(0, 1), filt)))
    ops.append((0, 1, VEL_WIN, rng.choice([0, 1, 2, 3, 5, 17, 64, 200])))
    ops.append((0, 1, GEN_STEPS, rng.randint(0, 12)))
    ops.append((0, 1, GEN_PER, rng.randint(0, 9)))
    ops.append((0, 1, GEN_CFG, cfg_word(rng.randint(0, 1), rng.randint(0, 4), rng.randint(0, 7))))
    ops.append((0, 1, GEN_PHASE, rng.randint(0, 3)))
    for g in range(4):
        ops.append((0, 1, GLITCH0 + g, glitch_word(rng.randint(0, 14), rng.randint(0, 20),
                                                    rng.choice([0, 0, 1, 2, 3, 6]), rng.randint(0, 1))))
        ops.append((0, 1, ILLEGAL0 + g, illegal_word(rng.randint(0, 14), rng.randint(0, 1))))
    ops.append((0, 1, INIT, init_word(rng.getrandbits(32), rng.randint(0, 1))))
    ops.append((0, 1, GEN_CTRL, 1))
    for _ in range(rng.randint(5, 40)):
        r = rng.random()
        if r < 0.5:
            ops.append(("idle", rng.randint(1, 60)))
        elif r < 0.7:
            ops.append((0, 1, MANUAL, rng.randint(0, 7)))
        elif r < 0.8:
            ops.append((0, 1, CTRL, ctrl_word(rng.randint(0, 1), rng.randint(0, 1), rng.choice([0, 1, 2, 4]))))
        elif r < 0.9:
            ops.append((0, 1, GEN_CTRL, 1))
        else:
            ops.append((0, 1, rng.choice([POS, ERR_CNT, IDX_CNT, VEL_WIN]), rng.randint(0, 9)))
    ops.append(("idle", rng.randint(50, 400)))
    return ops


if __name__ == "__main__":
    import time
    t0 = time.time()
    selfcheck()
    print(f"selfcheck ok in {time.time() - t0:.1f} s")
