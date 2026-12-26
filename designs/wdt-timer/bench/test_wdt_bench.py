# Builder 自己的 bench：按 spec/architecture.md 的逐拍 Python 模型，逐拍比对 wdt_timer 的输出与内部状态。
# 不证明任何要求（证明来自 Verifier 的 tests/）。
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, ReadOnly

TOP = "wdt_timer"

M32 = 0xFFFFFFFF
M64 = (1 << 64) - 1
MAGIC = 0x5AFEC0DE
W = 1000

A_ID, A_VER = 0x000, 0x001
A_TCTRL, A_PSC, A_CMP0, A_CMP1, A_TCNT, A_TFLG = 0x20, 0x21, 0x22, 0x23, 0x24, 0x25
A_WCTRL, A_WTO, A_FEED, A_WCNT, A_WFLG, A_WRST = 0x30, 0x31, 0x32, 0x33, 0x34, 0x35


class Model:
    """spec 第 2–7 节的逐拍模型：step() 给出沿 t 的更新（用 X[t-1] 算 X[t]）。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.run = 0; self.os = 0; self.psc = 0; self.pcnt = 0
        self.cmp0 = 0; self.cmp1 = M32; self.cnt = 0; self.f0 = 0; self.f1 = 0
        self.en = 0; self.to = M32; self.wcnt = 0; self.resets = 0
        self.wflag = 0; self.bad = 0; self.exp = 0
        self.pend = 0; self.pk = 0
        self.rvalid = 0; self.rdata = 0

    def read_val(self, a):
        return {
            A_ID: 0x5744_5454_494D_4552, A_VER: 1,
            A_TCTRL: (self.os << 1) | self.run, A_PSC: self.psc,
            A_CMP0: self.cmp0, A_CMP1: self.cmp1, A_TCNT: self.cnt,
            A_TFLG: (self.f1 << 1) | self.f0,
            A_WCTRL: self.en, A_WTO: self.to, A_WCNT: self.wcnt,
            A_WFLG: (self.exp << 2) | (self.bad << 1) | self.wflag,
            A_WRST: self.resets,
        }.get(a, 0)

    def step(self, rst_n, rd, wr, a, d):
        if not rst_n:
            self.reset()
            return
        s = self
        # ---- 总线 R2..R4（用旧状态读）
        rvalid, rdata = 0, s.rdata
        npend, npk = s.pend, s.pk
        if s.pend:
            npk = s.pk + 1
            if npk == W:
                rvalid, rdata, npend = 1, W, 0
        elif rd:
            if 0x1000 <= a <= 0x1FFF:
                npend, npk = 1, 0
            else:
                rvalid, rdata = 1, s.read_val(a)
        # ---- 定时器 T1..T7
        wctrl = wr and a == A_TCTRL
        nrun, nos, ncnt, npcnt = s.run, s.os, s.cnt, s.pcnt
        take = None
        if wctrl and not (d & 1):                      # T1
            nrun, nos = 0, (d >> 1) & 1
        elif wctrl and not s.run:                      # T2
            ncnt, npcnt, nrun, nos, take = 0, 0, 1, (d >> 1) & 1, 0
            if nos and s.cmp1 == 0:
                nrun = 0
        else:                                          # T3/T4
            if s.run:
                if s.pcnt < s.psc:
                    npcnt = s.pcnt + 1
                else:
                    npcnt = 0
                    if s.cnt >= s.cmp1:
                        if not s.os:
                            ncnt, take = 0, 0
                        else:
                            nrun = 0
                    else:
                        ncnt = s.cnt + 1
                        take = ncnt
                        if s.os and ncnt == s.cmp1:
                            nrun = 0
            if wctrl:
                nos = (d >> 1) & 1
        nf0, nf1 = s.f0, s.f1
        if wr and a == A_TFLG:
            if d & 1: nf0 = 0
            if d & 2: nf1 = 0
        if take is not None:
            if take == s.cmp0: nf0 = 1
            if take == s.cmp1: nf1 = 1
        npsc = (d & 0xFFFF) if (wr and a == A_PSC) else s.psc
        ncmp0 = (d & M32) if (wr and a == A_CMP0) else s.cmp0
        ncmp1 = (d & M32) if (wr and a == A_CMP1) else s.cmp1
        # ---- 看门狗 W1..W9
        wc = wr and a == A_WCTRL
        nen, nwcnt = s.en, s.wcnt
        ev = bad = exp = 0
        if wc and (d & 1) and not s.en:                # W1
            nen, nwcnt = 1, 0
        elif wc and not (d & 1):                       # W2
            nen = 0
        elif s.en:                                     # W5
            full = (s.wcnt + 1) >= s.to
            if wr and a == A_FEED and d == MAGIC:
                nwcnt = 0
            elif wr and a == A_FEED:
                ev, bad, exp, nwcnt = 1, 1, int(full), 0
            elif full:
                ev, exp, nwcnt = 1, 1, 0
            else:
                nwcnt = s.wcnt + 1
        nwflag, nbad, nexp = s.wflag, s.bad, s.exp
        if wr and a == A_WFLG:
            if d & 1: nwflag = 0
            if d & 2: nbad = 0
            if d & 4: nexp = 0
        if ev: nwflag = 1
        if bad: nbad = 1
        if exp: nexp = 1
        if wr and a == A_WRST:
            nres = 1 if ev else 0
        else:
            nres = (s.resets + ev) & M32
        nto = (d & M32) if (wr and a == A_WTO) else s.to
        # ---- 提交
        s.rvalid, s.rdata, s.pend, s.pk = rvalid, rdata, npend, npk
        s.run, s.os, s.cnt, s.pcnt = nrun, nos, ncnt, npcnt
        s.f0, s.f1, s.psc, s.cmp0, s.cmp1 = nf0, nf1, npsc, ncmp0, ncmp1
        s.en, s.wcnt, s.wflag, s.bad, s.exp, s.resets, s.to = nen, nwcnt, nwflag, nbad, nexp, nres, nto
        s.last_ev = ev
        s.last_take = take


INTERNAL = [
    ("t_run", "run"), ("t_os", "os"), ("t_psc", "psc"), ("t_pcnt", "pcnt"),
    ("t_cmp0", "cmp0"), ("t_cmp1", "cmp1"), ("t_cnt", "cnt"), ("t_f0", "f0"), ("t_f1", "f1"),
    ("w_en", "en"), ("w_to", "to"), ("w_cnt", "wcnt"), ("w_resets", "resets"),
    ("w_flag", "wflag"), ("w_bad", "bad"), ("w_exp", "exp"), ("d_pend", "pend"),
]


class Harness:
    def __init__(self, dut, check_internal=True):
        self.dut = dut
        self.m = Model()
        self.cyc = 0
        self.reads = 0
        self.check_internal = check_internal

    async def start(self):
        d = self.dut
        cocotb.start_soon(Clock(d.clk, 10, unit="ns").start())
        d.rst_n.value = 0; d.reg_read.value = 0; d.reg_write.value = 0
        d.reg_addr.value = 0; d.reg_wdata.value = 0
        for _ in range(3):
            await self.cycle(rst_n=0)

    async def cycle(self, rst_n=1, rd=0, wr=0, a=0, dat=0):
        d = self.dut
        await FallingEdge(d.clk)
        d.rst_n.value = rst_n; d.reg_read.value = rd; d.reg_write.value = wr
        d.reg_addr.value = a; d.reg_wdata.value = dat
        self.m.step(rst_n, rd, wr, a, dat)
        await RisingEdge(d.clk)
        await ReadOnly()
        self.cyc += 1
        rv = int(d.reg_rvalid.value)
        assert rv == self.m.rvalid, f"cyc {self.cyc}: rvalid {rv} != model {self.m.rvalid}"
        if rv:
            self.reads += 1
            got = int(d.reg_rdata.value)
            assert got == self.m.rdata, f"cyc {self.cyc}: rdata {got:#x} != model {self.m.rdata:#x}"
        if self.check_internal:
            for sig, attr in INTERNAL:
                got = int(getattr(d, sig).value)
                want = getattr(self.m, attr)
                assert got == want, f"cyc {self.cyc}: {sig} {got:#x} != model {want:#x}"

    async def wr(self, a, dat):
        await self.cycle(wr=1, a=a, dat=dat)

    async def rd(self, a):
        await self.cycle(rd=1, a=a)

    async def idle(self, n=1):
        for _ in range(n):
            await self.cycle()


@cocotb.test()
async def test_directed(dut):
    h = Harness(dut)
    await h.start()
    m = h.m
    # 复位值
    for a, want in [(A_ID, 0x5744_5454_494D_4552), (A_VER, 1), (A_TCTRL, 0), (A_PSC, 0), (A_CMP0, 0),
                    (A_CMP1, M32), (A_TCNT, 0), (A_TFLG, 0), (A_WCTRL, 0), (A_WTO, M32), (A_FEED, 0),
                    (A_WCNT, 0), (A_WFLG, 0), (A_WRST, 0), (0x2, 0), (0x1FF00, 0), (0x3FFFF, 0)]:
        await h.rd(a)
        assert m.rvalid and m.rdata == want, (hex(a), hex(m.rdata))
        await h.idle()
    # 延时读：rvalid 正好在沿 T+W 之后
    await h.rd(0x1ABC)
    n = 0
    while not m.rvalid:
        await h.rd(A_ID)  # 挂起期间的读被忽略
        n += 1
    assert n == W and m.rdata == 0x3E8, n
    # 定时器例子：CMP0=100，CMP1=250，PSC=0，自动重装，周期 251
    await h.wr(A_CMP0, 100); await h.wr(A_CMP1, 250); await h.wr(A_PSC, 0)
    await h.wr(A_TFLG, 3)
    await h.wr(A_TCTRL, 1)
    start = h.cyc
    wraps = []
    for _ in range(800):
        prev = m.cnt
        await h.idle()
        if prev == 250 and m.cnt == 0:
            wraps.append(h.cyc - start)
    assert wraps[:3] == [251, 502, 753], wraps
    # 单次 + PSC=9
    await h.wr(A_TCTRL, 0); await h.wr(A_TFLG, 3); await h.wr(A_PSC, 9); await h.wr(A_CMP1, 5)
    await h.wr(A_TCTRL, 3)
    s = h.cyc
    while m.run:
        await h.idle()
    assert h.cyc - s == 5 * 10 and m.cnt == 5 and m.f1 == 1, (h.cyc - s, m.cnt)
    await h.idle(30)
    assert m.cnt == 5
    # 看门狗边界：T=10
    await h.wr(A_WTO, 10); await h.wr(A_WRST, 0); await h.wr(A_WFLG, 7)
    await h.wr(A_WCTRL, 1)
    F = h.cyc
    await h.idle(10 - 2)
    await h.wr(A_FEED, MAGIC)          # 沿 F+T-1
    assert h.cyc - F == 9 and m.resets == 0
    F = h.cyc
    await h.idle(10 - 1)
    await h.wr(A_FEED, MAGIC)          # 沿 F+T（超时那一拍）
    assert h.cyc - F == 10 and m.resets == 0
    F = h.cyc
    await h.idle(10)                   # 沿 F+T 超时
    assert m.resets == 1 and m.exp == 1
    await h.wr(A_FEED, MAGIC)          # 沿 F+T+1
    assert m.resets == 1
    await h.wr(A_FEED, MAGIC | (1 << 32))   # 写错（高位非 0）
    assert m.resets == 2 and m.bad == 1
    # 写错与计满同沿：只加 1
    await h.idle(9)
    await h.wr(A_FEED, 0x1234)
    assert m.resets == 3 and m.exp and m.bad
    # 清复位次数与超时同沿
    await h.wr(A_WFLG, 7)
    await h.idle(8)
    await h.wr(A_WRST, 0xDEAD)
    assert m.resets == 1 and m.last_ev == 1
    # T=0：每拍超时
    await h.wr(A_WTO, 0)
    await h.wr(A_WRST, 0)              # T=0：这一沿也超时，清零后为 1
    assert m.resets == 1
    await h.idle(5)
    assert m.resets == 6
    await h.wr(A_WCTRL, 0)
    await h.idle(5)
    await h.wr(A_FEED, 1)              # 未使能：忽略
    assert m.resets == 6 and m.wcnt == 0
    dut._log.info(f"directed ok, {h.cyc} cycles, {h.reads} reads")


def rand_small32(r):
    x = r.random()
    if x < 0.6:
        return r.randint(0, 20)
    if x < 0.8:
        return r.randint(0, 300)
    if x < 0.9:
        return M32 - r.randint(0, 3)
    return r.getrandbits(32)


@cocotb.test()
async def test_random(dut):
    r = random.Random(12345)
    h = Harness(dut)
    await h.start()
    m = h.m
    ncyc = 200_000
    regs_rd = [A_ID, A_VER, A_TCTRL, A_PSC, A_CMP0, A_CMP1, A_TCNT, A_TFLG, A_WCTRL, A_WTO,
               A_FEED, A_WCNT, A_WFLG, A_WRST]
    while h.cyc < ncyc:
        x = r.random()
        if x < 0.0005:
            for _ in range(r.randint(1, 3)):
                await h.cycle(rst_n=0, rd=r.randint(0, 1), wr=r.randint(0, 1), a=A_TCTRL, dat=1)
            continue
        if x < 0.45:
            await h.idle(r.choice([1, 1, 1, 2, 5]))
            continue
        if x < 0.75:
            # 写
            hi = r.getrandbits(32) << 32 if r.random() < 0.3 else 0
            a = r.choice([A_TCTRL, A_TCTRL, A_PSC, A_CMP0, A_CMP1, A_TFLG, A_WCTRL, A_WCTRL, A_WTO,
                          A_FEED, A_FEED, A_FEED, A_WFLG, A_WRST, A_ID, A_TCNT, A_WCNT,
                          0x1000 + r.getrandbits(12), r.getrandbits(18)])
            if a == A_PSC:
                v = r.choice([0, 0, 1, 2, 3, r.getrandbits(16)])
            elif a in (A_CMP0, A_CMP1, A_WTO):
                v = rand_small32(r)
            elif a == A_FEED:
                y = r.random()
                if y < 0.75:
                    v, hi = MAGIC, 0
                elif y < 0.85:
                    v, hi = MAGIC, (1 << (32 + r.randint(0, 31)))
                elif y < 0.95:
                    v = MAGIC ^ (1 << r.randint(0, 31))
                else:
                    v = r.getrandbits(32)
            else:
                v = r.getrandbits(4) if r.random() < 0.8 else r.getrandbits(32)
            await h.wr(a, (v | hi) & M64)
            continue
        if x < 0.752:
            await h.rd(0x1000 + r.getrandbits(12))
            continue
        a = r.choice(regs_rd + [r.getrandbits(18)])
        await h.rd(a)
    dut._log.info(f"random ok, {h.cyc} cycles, {h.reads} reads, resets={m.resets}")
