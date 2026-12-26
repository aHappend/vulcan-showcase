"""u_pwm（模块 pwm3_core）的单元测试：NO_OVERLAP、PWM_WAVE、DEAD_TIME、SHADOW、ESTOP。

只经端口：每拍在下降沿读全部输出（第 n 拍的值，在沿 n 更新），与 pwm3_model.Core 的逐沿模型逐拍比对；
同时做两项不依赖模型的检查：同一对 H&L 永不同时为 1；一边关断到另一边打开的间隔 >= 打开那一拍的 act_dead。
输入在下降沿驱动，在下一个上升沿被采样（spec 第 0 节）。
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

from pwm3_model import Core, HI, LO

TOP = "pwm3_core"
METRICS = {}

INPUTS = ("rst_n", "en", "period", "cmp0", "cmp1", "cmp2", "dead", "estop")


def pe(P):
    return P or 1


def closed_form(P, c, D):
    """稳态下一个周期内（K=0..2Pe-1）每一拍 H、L 的值（spec 3.2、3.3 推出的闭式，不用逐拍模型）。"""
    Pe = pe(P)
    n = 2 * Pe
    if c == 0:
        return [0] * n, [1] * n
    if c >= Pe:
        return [1] * n, [0] * n
    H = [0] * n
    L = [0] * n
    if 2 * c > D:
        for K in range(Pe - c + D, Pe + c):
            H[K] = 1
    if 2 * (Pe - c) > D:
        for K in range(n):
            in_lo = K >= Pe + c or K < Pe - c
            if in_lo and ((K - (Pe + c)) % n) >= D:
                L[K] = 1
    return H, L


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.m = Core()
        self.n = -1                # 已处理的沿数 - 1 = 当前拍号
        self.inp = dict(rst_n=0, en=0, period=0, cmp0=0, cmp1=0, cmp2=0, dead=0, estop=0)
        self.cur = {}
        self.valid = False
        self.hist = []             # 每拍：h | l<<3 | zero<<6 | run<<7 | active<<8
        self.act = []              # 每拍：(act_period, act_cmp, act_dead)
        self.rises = [0] * 6
        self.prev_hl = 0
        self.side = [None] * 3
        self.alast = [0] * 3
        self.gaps = []             # (拍, 对, 方向, 间隔, act_dead)
        self.direct = [0] * 3      # D=0 的直接切换（间隔 0）次数
        self.tag = ""
        for k in INPUTS:
            self._w(k, self.inp[k])

    def _w(self, k, v):
        if self.cur.get(k) != v:
            getattr(self.dut, k).value = v
            self.cur[k] = v

    def set(self, **kw):
        for k, v in kw.items():
            if k == "cmp":
                for i in range(3):
                    self.inp[f"cmp{i}"] = v[i]
                    self._w(f"cmp{i}", v[i])
            else:
                self.inp[k] = v
                self._w(k, v)

    def cfg(self, P, C, D):
        self.set(period=P, cmp=C, dead=D)

    def ctx(self):
        i, m = self.inp, self.m
        return (f"[{self.tag}] 输入 P={i['period']} C={i['cmp0']},{i['cmp1']},{i['cmp2']} D={i['dead']} "
                f"en={i['en']} estop={i['estop']} rst_n={i['rst_n']}；模型 K={m.K} 生效 aP={m.aP} "
                f"aC={m.aC} aD={m.aD} hold={m.hold}")

    async def tick(self, k=1, **kw):
        if kw:
            self.set(**kw)
        dut = self.dut
        for _ in range(k):
            await FallingEdge(dut.clk)
            self.n += 1
            n = self.n
            i = self.inp
            if not i["rst_n"]:
                self.m.reset()
                self.valid = True
            else:
                self.m.step(i["en"], i["period"], [i["cmp0"], i["cmp1"], i["cmp2"]], i["dead"], i["estop"])
            h = int(dut.pwm_h.value)
            lo = int(dut.pwm_l.value)
            z = int(dut.zero.value)
            r = int(dut.run.value)
            a = int(dut.active.value)
            ap = int(dut.act_period.value)
            ac = int(dut.act_cmp.value)
            ad = int(dut.act_dead.value)
            if not self.valid:
                continue
            m = self.m
            wh = m.H[0] | (m.H[1] << 1) | (m.H[2] << 2)
            wl = m.L[0] | (m.L[1] << 1) | (m.L[2] << 2)
            wac = m.aC[0] | (m.aC[1] << 16) | (m.aC[2] << 32)
            # 互锁：不依赖模型
            assert (h & lo) == 0, (f"第 {n} 拍 同一对高低边同时为 1：pwm_h={h:03b} pwm_l={lo:03b}（重叠位 "
                                   f"{h & lo:03b}）。{self.ctx()}")
            bad = []
            if h != wh:
                bad.append(f"pwm_h={h:03b} 期望 {wh:03b}")
            if lo != wl:
                bad.append(f"pwm_l={lo:03b} 期望 {wl:03b}")
            if z != m.zero:
                bad.append(f"zero={z} 期望 {m.zero}")
            if r != m.run:
                bad.append(f"run={r} 期望 {m.run}")
            if a != m.active:
                bad.append(f"active={a} 期望 {m.active}")
            if ap != m.aP:
                bad.append(f"act_period={ap} 期望 {m.aP}")
            if ac != wac:
                bad.append(f"act_cmp={ac:#014x} 期望 {wac:#014x}")
            if ad != m.aD:
                bad.append(f"act_dead={ad} 期望 {m.aD}")
            assert not bad, f"第 {n} 拍（第 {n} 个上升沿之后）：" + "；".join(bad) + "。" + self.ctx()
            # 死区：一边关断后另一边打开前的间隔 >= 打开那一拍的 act_dead（只经端口）
            for p in range(3):
                hb, lb = (h >> p) & 1, (lo >> p) & 1
                if not a:
                    self.side[p] = None
                elif hb or lb:
                    s = "H" if hb else "L"
                    if self.side[p] is not None and self.side[p] != s:
                        g = n - self.alast[p] - 1
                        assert g >= ad, (f"第 {n} 拍 第 {p} 对 {'低边关断->高边打开' if hb else '高边关断->低边打开'}"
                                         f"：间隔 {g} 拍，小于 act_dead={ad}。{self.ctx()}")
                        self.gaps.append((n, p, "LH" if hb else "HL", g, ad))
                        if g == 0:
                            self.direct[p] += 1
                    self.side[p] = s
                    self.alast[p] = n
            hl = h | (lo << 3)
            rose = hl & ~self.prev_hl
            if rose:
                for j in range(6):
                    if (rose >> j) & 1:
                        self.rises[j] += 1
            self.prev_hl = hl
            self.hist.append(hl | (z << 6) | (r << 7) | (a << 8))
            self.act.append((ap, ac, ad))

    async def reset(self, k=3):
        self.set(rst_n=0)
        await self.tick(k)
        self.set(rst_n=1)

    async def restart(self, P, C, D, estop=0):
        """停止 2 拍，设配置，使能：返回启动边界那一拍的拍号。"""
        await self.tick(2, en=0, estop=estop)
        self.cfg(P, C, D)
        await self.tick(1, en=1)
        assert self.hist[-1] >> 6 & 1, f"第 {self.n} 拍 采样到 en=1 的那一拍应是启动边界（zero=1）。{self.ctx()}"
        return self.n

    def idx(self, n):
        return n - (self.n - len(self.hist) + 1)

    def periods_from(self, n0):
        """从拍 n0 起，按 zero 切分完整周期：[(起始拍, 长度)]。"""
        out = []
        start = None
        for n in range(n0, self.n + 1):
            if self.hist[self.idx(n)] >> 6 & 1:
                if start is not None:
                    out.append((start, n - start))
                start = n
        return out

    def check_steady(self, n0, P, C, D, first_steady):
        """从启动边界 n0 起的第 first_steady 个完整周期开始：周期长度 2Pe，6 路逐拍等于闭式。"""
        Pe = pe(P)
        pers = self.periods_from(n0)
        assert len(pers) > first_steady, f"[{self.tag}] 从第 {n0} 拍起只看到 {len(pers)} 个完整周期"
        for k, (s, ln) in enumerate(pers):
            assert ln == 2 * Pe, f"[{self.tag}] 第 {s} 拍起的周期长 {ln} 拍，期望 2·Pe = {2 * Pe}（P={P}）"
            if k < first_steady:
                continue
            for p in range(3):
                Hx, Lx = closed_form(P, C[p], D)
                for K in range(ln):
                    v = self.hist[self.idx(s + K)]
                    hb, lb = (v >> p) & 1, (v >> (3 + p)) & 1
                    assert hb == Hx[K] and lb == Lx[K], (
                        f"[{self.tag}] 稳态周期（起于第 {s} 拍）K={K} 第 {p} 对 H={hb} L={lb}，"
                        f"闭式期望 H={Hx[K]} L={Lx[K]}（P={P} C={C[p]} D={D}）")
        return pers

    def counts(self, s, ln):
        H = [0] * 3
        L = [0] * 3
        for n in range(s, s + ln):
            v = self.hist[self.idx(n)]
            for p in range(3):
                H[p] += (v >> p) & 1
                L[p] += (v >> (3 + p)) & 1
        return H, L

    def trim(self):
        """只保留最近 2 拍的历史（长测试省内存）。"""
        if len(self.hist) > 2:
            self.hist = self.hist[-2:]
            self.act = self.act[-2:]


async def start(dut):
    b = Bench(dut)
    Clock(dut.clk, 10, unit="ns").start(start_high=False)
    await b.reset()
    return b


def first_steady_period(P, D):
    """闭式在第几个完整周期起成立：启动周期之后，且参考已连续超过 D 拍（小 P 大 D 时要等 runlen 饱和）。"""
    # 启动后恒定的参考在第 n0+D 拍打开；第 k 个周期起于 n0+2Pe·k，k·2Pe > D 时整周期是稳态
    return D // (2 * pe(P)) + 1


# ====================================================================== PWM_WAVE
@cocotb.test()
async def test_pwm_wave(dut):
    b = await start(dut)
    # --- spec 3.5 例 1，逐行对表（不用模型）
    b.tag = "例1 P=4 C=1,0,4 D=1"
    n0 = await b.restart(4, (1, 0, 4), 1)
    await b.tick(12)
    table = {0: (1, 1, 0, 0, 0, 0, 0, 0), 1: (0, 1, 0, 1, 0, 1, 1, 0), 2: (0, 1, 0, 1, 0, 1, 1, 0),
             3: (0, 1, 0, 0, 0, 1, 1, 0), 4: (0, 1, 1, 0, 0, 1, 1, 0), 5: (0, 1, 0, 0, 0, 1, 1, 0),
             6: (0, 1, 0, 1, 0, 1, 1, 0), 7: (0, 1, 0, 1, 0, 1, 1, 0), 8: (1, 1, 0, 1, 0, 1, 1, 0),
             11: (0, 1, 0, 0, 0, 1, 1, 0), 12: (0, 1, 1, 0, 0, 1, 1, 0)}
    for k, w in table.items():
        v = b.hist[b.idx(n0 + k)]
        got = ((v >> 6) & 1, (v >> 8) & 1, v & 1, (v >> 3) & 1, (v >> 1) & 1, (v >> 4) & 1, (v >> 2) & 1, (v >> 5) & 1)
        assert got == w, f"例 1 第 {k} 拍 (zero,active,H0,L0,H1,L1,H2,L2)={got}，spec 表中为 {w}"
    # --- 合同的例子 P=100 C=30 D=5（另两对 C=0、C=P）
    b.tag = "合同例 P=100 C=30 D=5"
    n0 = await b.restart(100, (30, 0, 100), 5)
    await b.tick(200 * 5)
    pers = b.check_steady(n0, 100, (30, 0, 100), 5, 1)
    H, L = b.counts(*pers[0])
    assert H == [55, 0, 195] and L == [130, 195, 0], f"合同例 启动后第一个周期 H={H} L={L}，期望 H=[55,0,195] L=[130,195,0]"
    for s, ln in pers[1:]:
        H, L = b.counts(s, ln)
        assert H == [55, 0, 200] and L == [135, 200, 0], f"合同例 第 {s} 拍起的周期 H={H} L={L}，期望 H=[55,0,200] L=[135,200,0]"
    s = pers[1][0]
    gaps = [K for K in range(200) if not (b.hist[b.idx(s + K)] & 0b1001)]
    assert gaps == list(range(70, 75)) + list(range(130, 135)), f"合同例 第 0 对两边都为 0 的 K={gaps}，期望 70..74 和 130..134"
    # --- 边界和三相不同的配置：稳态逐拍等于闭式
    rng = random.Random(7)
    cfgs = [
        (50, (0, 49, 50), 4), (50, (51, 65535, 25), 4), (1, (0, 1, 2), 0), (1, (0, 1, 2), 5), (1, (1, 0, 0), 255),
        (2, (0, 1, 2), 1), (2, (1, 2, 3), 0), (0, (0, 1, 5), 0), (0, (1, 0, 2), 3), (3, (1, 2, 3), 1),
        (500, (50, 450, 250), 100), (500, (51, 449, 250), 101), (400, (127, 273, 200), 254),
        (400, (128, 272, 200), 255), (37, (5, 17, 30), 2), (300, (150, 128, 172), 255), (300, (1, 299, 2), 0),
        (65535, (32768, 1, 65534), 255),
    ]
    for _ in range(12):
        P = rng.randint(3, 200)
        D = rng.choice([0, 1, rng.randint(0, 40), rng.randint(0, 255)])
        cfgs.append((P, tuple(rng.choice([0, 1, P - 1, P, P + 1, rng.randint(1, P)]) for _ in range(3)), D))
    for P, C, D in cfgs:
        b.tag = f"PWM_WAVE P={P} C={C} D={D}"
        fs = first_steady_period(P, D)
        nper = fs + (1 if P > 10000 else 3)
        n0 = await b.restart(P, C, D)
        await b.tick(2 * pe(P) * nper + 2)
        b.check_steady(n0, P, C, D, fs)
        b.trim()
    for j in range(6):
        assert b.rises[j] >= 20, f"PWM_WAVE：第 {j % 3} 对{'高' if j < 3 else '低'}边只打开了 {b.rises[j]} 次"


# ====================================================================== DEAD_TIME
@cocotb.test()
async def test_dead_time(dut):
    b = await start(dut)
    rng = random.Random(11)
    Ds = [0, 1, 254, 255] + [rng.randint(2, 253) for _ in range(6)]
    for D in Ds:
        # 三对共用 D；C 选得让两边每周期都打开（D=255 时第 1 对高边 1 拍、第 2 对低边 1 拍）
        P, C = 300, (150, 128, 172)
        b.tag = f"DEAD_TIME P={P} C={C} D={D}"
        n0 = await b.restart(P, C, D)
        g0 = len(b.gaps)
        await b.tick(600 * 4 + 2)
        b.check_steady(n0, P, C, D, 1)
        steady_start = n0 + 600
        mine = [g for g in b.gaps[g0:] if g[0] >= steady_start]
        for p in range(3):
            for d in ("HL", "LH"):
                gs = [g[3] for g in mine if g[1] == p and g[2] == d]
                assert len(gs) >= 2, f"{b.tag}：第 {p} 对 {d} 方向只看到 {len(gs)} 个间隔"
                assert set(gs) == {D}, f"{b.tag}：第 {p} 对 {d} 方向的间隔 {sorted(set(gs))}，期望都等于 D={D}"
        b.trim()
    # 随机 P、C、D（两边都打开的对，间隔恰为 D；其余对不打开另一边）
    for _ in range(25):
        D = rng.randint(0, 255)
        P = rng.randint(D // 2 + 2, D + 260)
        C = tuple(rng.randint(1, P - 1) for _ in range(3))
        b.tag = f"DEAD_TIME 随机 P={P} C={C} D={D}"
        n0 = await b.restart(P, C, D)
        g0 = len(b.gaps)
        fs = first_steady_period(P, D)
        await b.tick(2 * P * (fs + 2) + 2)
        b.check_steady(n0, P, C, D, fs)
        for g in b.gaps[g0:]:
            if g[0] >= n0 + 2 * P * fs:
                assert g[3] == D, f"{b.tag}：第 {g[0]} 拍 第 {g[1]} 对 {g[2]} 间隔 {g[3]}，期望 D={D}"
        b.trim()
    # 窄脉冲丢弃：2C=D 时高边不打开，低边不算间隔
    b.tag = "DEAD_TIME 窄脉冲 P=300 C=127 D=254"
    n0 = await b.restart(300, (127, 173, 150), 254)
    r0 = list(b.rises)
    await b.tick(600 * 3)
    b.check_steady(n0, 300, (127, 173, 150), 254, 1)
    assert b.rises[0] == r0[0] and b.rises[4] == r0[4], f"{b.tag}：被丢弃的一边打开了（H0 {b.rises[0] - r0[0]} 次，L1 {b.rises[4] - r0[4]} 次）"
    # 运行中 D 在边界改变：254 -> 0 -> 255 -> 1（模型逐拍比对 + 间隔 >= act_dead）
    b.tag = "DEAD_TIME 中途改 D"
    await b.restart(140, (70, 30, 139), 254)
    for D in (0, 255, 1, 128, 0):
        await b.tick(rng.randint(100, 900), dead=D)
    b.trim()
    for p in range(3):
        assert b.direct[p] > 0, f"DEAD_TIME：第 {p} 对在 D=0 时没有看到直接切换（间隔 0）"


# ====================================================================== SHADOW
LANDINGS = ("上升段", "峰值", "下降段", "边界前一拍", "边界当拍", "边界后一拍", "死区计时中")


def landing_ok(m, cat):
    """m 是第 E1-1 拍之后的模型状态；新输入在沿 E1 第一次被采样。判断第 E1 拍属于哪类落点。"""
    if not m.run or m.hold:
        return False
    Pe = m.aP or 1
    K = m.K
    K1 = 0 if K == 2 * Pe - 1 else K + 1        # 第 E1 拍的 K
    if cat == "上升段":
        return 1 <= K1 <= Pe - 2
    if cat == "峰值":
        return K1 in (Pe - 1, Pe) and not (K == 2 * Pe - 1)
    if cat == "下降段":
        return Pe + 1 <= K1 <= 2 * Pe - 3
    if cat == "边界前一拍":
        return K1 == 2 * Pe - 1 and K != 2 * Pe - 1
    if cat == "边界当拍":
        return K == 2 * Pe - 1
    if cat == "边界后一拍":
        return K == 0 and m.zero
    if cat == "死区计时中":
        for p in range(3):
            r, rl = m.prev_r[p], m.runlen[p]
            if r == HI and not m.H[p] and rl < m.aD:
                return K != 2 * Pe - 1
            if r == LO and not m.L[p] and rl < m.aD:
                return K != 2 * Pe - 1
        return False
    raise ValueError(cat)


@cocotb.test()
async def test_shadow(dut):
    b = await start(dut)
    pairs = [
        ((40, (10, 25, 39), 6), (23, (5, 12, 30), 3)),
        ((23, (5, 12, 30), 3), (60, (59, 1, 30), 9)),
        ((15, (15, 0, 7), 4), (15, (0, 15, 8), 5)),
        ((30, (20, 5, 14), 12), (30, (20, 5, 14), 2)),          # 只改 D，变小
        ((20, (15, 15, 15), 10), (20, (15, 15, 15), 3)),        # 低边死区计时跨边界时 D 变小
        ((25, (25, 30, 12), 5), (25, (25, 30, 12), 200)),       # 高边恒开时 D 变大：不关掉
        ((50, (20, 30, 40), 8), (19, (20, 30, 40), 8)),         # 只改 P（C 变成 >P）
        ((50, (20, 30, 40), 8), (50, (49, 1, 0), 8)),           # 只改 C
        ((9, (4, 2, 7), 3), (64, (32, 60, 5), 7)),
    ]
    seen = {c: 0 for c in LANDINGS}
    for A, B in pairs:
        for cat in LANDINGS:
            b.tag = f"SHADOW {cat} A={A} B={B}"
            n0 = await b.restart(*A)
            await b.tick(2 * pe(A[0]) * 2 + 3)
            # 找落点：在第 E1-1 拍之后判断
            for _ in range(4 * pe(A[0]) + 600):
                if landing_ok(b.m, cat):
                    break
                await b.tick()
            else:
                continue                                  # 这一对配置没有这类落点（例如 D<2 时没有死区计时）
            seen[cat] += 1
            K_before = b.m.K
            boundary_now = (b.m.K == 2 * pe(b.m.aP) - 1)
            old_act = b.act[-1]
            b.cfg(*B)
            E1 = b.n + 1
            await b.tick()
            # 生效边界：沿 E1 若是边界就在 E1，否则是 E1 之后第一个边界
            for _ in range(2 * 65536):
                if b.hist[-1] >> 6 & 1:
                    break
                assert b.act[-1] == old_act, (f"{b.tag}：第 {b.n} 拍（不是边界）生效配置变了：{b.act[-1]}，"
                                              f"之前 {old_act}；写入在沿 E1={E1} 被采样")
                await b.tick()
            Bn = b.n
            if boundary_now:
                assert Bn == E1, f"{b.tag}：沿 E1={E1} 是边界，新配置应在第 E1 拍生效，实际第 {Bn} 拍"
            else:
                assert Bn > E1, f"{b.tag}：新配置在第 {Bn} 拍生效，写入沿 E1={E1}（落点前 K={K_before}）"
            wantac = B[1][0] | (B[1][1] << 16) | (B[1][2] << 32)
            assert b.act[-1] == (B[0], wantac, B[2]), (f"{b.tag}：边界第 {Bn} 拍生效配置 {b.act[-1]}，"
                                                       f"期望 {(B[0], wantac, B[2])}")
            fs = first_steady_period(B[0], max(A[2], B[2])) + 1
            await b.tick(2 * pe(B[0]) * (fs + 1) + 2)
            b.check_steady(Bn, B[0], B[1], B[2], fs)
            b.trim()
    # 一个周期内多次改写：只有边界前最后一次生效；跨边界分两次写：一个周期用部分新配置（模型逐拍比对）
    rng = random.Random(5)
    b.tag = "SHADOW 多次改写/分次改写"
    await b.restart(30, (10, 20, 29), 4)
    for _ in range(60):
        P = rng.randint(1, 40)
        await b.tick(rng.randint(0, 25), period=P)
        await b.tick(rng.randint(0, 25), cmp=(rng.randint(0, P + 1), rng.randint(0, P + 1), rng.randint(0, P + 1)))
        await b.tick(rng.randint(0, 25), dead=rng.choice([0, 1, 3, 9, 40]))
    b.trim()
    for c, k in seen.items():
        assert k >= 3, f"SHADOW：落点类别“{c}”只覆盖了 {k} 次"
    METRICS["shadow_landings"] = sum(seen.values())


# ====================================================================== ESTOP
@cocotb.test()
async def test_estop(dut):
    b = await start(dut)
    rng = random.Random(3)
    cut = [0] * 6               # 每路：急停第一次被采样前一拍为 1 的次数（E1 起变 0 的切换确实被测到）
    cats = {}

    async def assert_estop(cat):
        """在下一个沿 E1 第一次采样到 estop=1：检查第 E1-1 拍是定义值（已由逐拍比对），第 E1 拍起全 0。"""
        before = b.hist[-1] & 0x3F
        for j in range(6):
            if (before >> j) & 1:
                cut[j] += 1
        E1 = b.n + 1
        await b.tick(estop=1)
        v = b.hist[-1]
        assert v & 0x3F == 0, f"[{cat}] 沿 E1={E1} 第一次采样到 estop=1，第 E1 拍输出 H={v & 7:03b} L={(v >> 3) & 7:03b}，期望全 0"
        assert not (v >> 8) & 1, f"[{cat}] 第 E1={E1} 拍 active=1，期望 0"
        cats[cat] = cats.get(cat, 0) + 1

    async def hold_and_release(hold, rel_cat, P, D):
        for _ in range(hold):
            await b.tick()
            assert b.hist[-1] & 0x3F == 0, f"急停保持中第 {b.n} 拍输出不为 0：{b.hist[-1] & 0x3F:06b}"
        # 选释放的落点
        Pe = pe(b.m.aP)
        for _ in range(4 * Pe + 2):
            K = b.m.K
            if rel_cat == "任意" or (rel_cat == "边界当拍" and K == 2 * Pe - 1) or \
               (rel_cat == "边界前一拍" and K == 2 * Pe - 2) or (rel_cat == "边界后一拍" and b.m.zero):
                break
            await b.tick()
            assert b.hist[-1] & 0x3F == 0, f"急停保持中第 {b.n} 拍输出不为 0"
        R = b.n + 1
        await b.tick(estop=0)
        # 直到边界 m（含 R 本身）全 0
        while not (b.hist[-1] >> 6) & 1:
            assert b.hist[-1] & 0x3F == 0, f"[释放 {rel_cat}] 沿 R={R} 采样到 estop=0，第 {b.n} 拍在下一个边界前输出不为 0"
            await b.tick()
        m = b.n
        if rel_cat == "边界当拍":
            assert m == R, f"释放在边界沿 R={R} 被采样，应在第 R 拍恢复，实际第 {m} 拍"
        aD = b.m.aD
        # 恢复：每对各自等满 D 拍才打开（第一次打开的拍 - m >= D，逐拍值由模型比对）
        first_open = [None] * 6
        for k in range(min(2 * pe(b.m.aP), 600)):
            if k:
                await b.tick()
            v = b.hist[-1]
            for j in range(6):
                if (v >> j) & 1 and first_open[j] is None:
                    first_open[j] = b.n - m
        for j, f in enumerate(first_open):
            if f is not None:
                assert f >= aD, f"[释放 {rel_cat}] 恢复边界第 {m} 拍后，第 {j % 3} 对{'高' if j < 3 else '低'}边在 +{f} 拍打开，早于 D={aD}"
        # 低边在 K=0 的参考为低（0<C<P）：恰在 m+D 打开
        for p in range(3):
            c = b.m.aC[p]
            if 0 < c < pe(b.m.aP) and pe(b.m.aP) - c > aD and first_open[3 + p] is not None:
                assert first_open[3 + p] == aD, f"[释放] 第 {p} 对低边在恢复后 +{first_open[3 + p]} 拍打开，期望 +D={aD}"
        cats["释放" + rel_cat] = cats.get("释放" + rel_cat, 0) + 1

    configs = [(30, (10, 20, 22), 3), (12, (6, 0, 12), 0), (60, (25, 35, 44), 9), (8, (3, 5, 1), 1)]
    for P, C, D in configs:
        Pe = pe(P)
        for cat in ("H 开着", "L 开着", "死区计时中", "边界当拍", "边界前一拍", "边界后一拍"):
            b.tag = f"ESTOP {cat} P={P} C={C} D={D}"
            await b.restart(P, C, D)
            await b.tick(2 * Pe * 2)
            for _ in range(4 * Pe + 300):
                m = b.m
                K = m.K
                ok = {"H 开着": m.H[0] == 1 and K != 2 * Pe - 1,
                      "L 开着": m.L[1] == 1 or m.L[0] == 1,
                      "死区计时中": any(m.prev_r[p] in (HI, LO) and not (m.H[p] or m.L[p]) for p in range(3)),
                      "边界当拍": K == 2 * Pe - 1,
                      "边界前一拍": K == 2 * Pe - 2,
                      "边界后一拍": m.zero == 1}[cat]
                if ok:
                    break
                await b.tick()
            else:
                continue
            await assert_estop(cat)
            hold = rng.choice([0, 1, rng.randint(2, 80), 2 * Pe * 3])
            rel = rng.choice(["任意", "边界当拍", "边界前一拍", "边界后一拍"])
            await hold_and_release(hold, rel, P, D)
            await b.tick(rng.randint(0, 3 * Pe))
            b.trim()
    # 急停期间计数器照常走、边界照常出现、配置在边界锁存
    b.tag = "ESTOP 保持中改配置"
    await b.restart(20, (5, 10, 15), 2)
    await b.tick(80)
    await assert_estop("改配置前")
    z0 = len(b.hist)
    await b.tick(41)
    b.cfg(33, (11, 22, 33), 4)
    await b.tick(200)
    zs = [k for k in range(z0, len(b.hist)) if (b.hist[k] >> 6) & 1]
    sp = [zs[k + 1] - zs[k] for k in range(len(zs) - 1)]
    assert sp and sp[0] == 40 and sp[-1] == 66, f"ESTOP：急停期间边界间隔 {sp}，期望先 40（P=20）后 66（P=33）"
    assert b.act[-1][0] == 33, f"ESTOP：急停期间边界应锁存新 P=33，act_period={b.act[-1][0]}"
    await hold_and_release(0, "任意", 33, 4)
    # 启动与急停同时、停止中急停、急停跨复位、单拍急停
    b.tag = "ESTOP 停止中/启动时/复位"
    await b.tick(3, en=0)
    await b.tick(5, estop=1)
    b.cfg(10, (5, 5, 0), 1)
    await b.tick(30, en=1)
    for v in b.hist[-30:]:
        assert v & 0x3F == 0, "ESTOP：停止中置急停后启动，急停未清除前输出应全 0"
    await hold_and_release(0, "边界当拍", 10, 1)
    await b.tick(40)
    await assert_estop("复位前")
    await b.reset(2)
    await b.tick(5)
    await b.tick(30, estop=0, en=1)
    await b.tick(5)
    await assert_estop("单拍急停")
    await b.tick(1, estop=0)
    await b.tick(60)
    for j in range(6):
        assert cut[j] >= 2, f"ESTOP：第 {j % 3} 对{'高' if j < 3 else '低'}边只有 {cut[j]} 次在急停前一拍为 1（E1 起变 0 的切换没被测到）"
    for c in ("H 开着", "L 开着", "死区计时中", "边界当拍", "边界前一拍", "边界后一拍", "释放边界当拍", "释放任意"):
        assert cats.get(c, 0) >= 1, f"ESTOP：类别“{c}”没有覆盖，覆盖情况 {cats}"


# ====================================================================== NO_OVERLAP
@cocotb.test()
async def test_no_overlap(dut):
    b = await start(dut)
    rng = random.Random(1)
    b.tag = "NO_OVERLAP 随机"

    def rcfg():
        P = rng.choice([0, 1, 2, 3, rng.randint(4, 30), rng.randint(4, 120), rng.randint(100, 600)])
        Pe = pe(P)
        D = rng.choice([0, 0, 1, 2, 254, 255, rng.randint(0, 20), rng.randint(0, 255)])
        C = tuple(rng.choice([0, Pe - 1, P, P + 1, 65535, rng.randint(0, Pe), D // 2, Pe - D // 2 if Pe > D // 2 else 0])
                  for _ in range(3))
        return P, C, D

    cats = {"D=0": 0, "C=0": 0, "C>=P": 0, "P=1": 0, "急停": 0, "复位": 0, "停止": 0}
    await b.restart(*rcfg())
    for seg in range(260):
        act = rng.random()
        if act < 0.45:
            P, C, D = rcfg()
            b.cfg(P, C, D)
            cats["D=0"] += D == 0
            cats["C=0"] += 0 in C
            cats["C>=P"] += any(c >= pe(P) for c in C)
            cats["P=1"] += P == 1
        elif act < 0.6:
            b.set(estop=1)
            cats["急停"] += 1
            await b.tick(rng.randint(1, 300))
            b.set(estop=0)
        elif act < 0.7:
            b.set(en=0)
            cats["停止"] += 1
            await b.tick(rng.randint(1, 20))
            b.set(en=1)
        elif act < 0.75:
            cats["复位"] += 1
            await b.reset(rng.randint(1, 3))
            b.set(en=rng.choice([0, 1]))
            await b.tick(rng.randint(1, 5))
            b.set(en=1)
        else:
            b.set(dead=rng.choice([0, 1, 255, rng.randint(0, 255)]))
        await b.tick(rng.randint(1, 1500))
        b.trim()
    for j in range(6):
        assert b.rises[j] >= 30, f"NO_OVERLAP：第 {j % 3} 对{'高' if j < 3 else '低'}边只打开 {b.rises[j]} 次，切换不足"
    for p in range(3):
        assert b.direct[p] > 0, f"NO_OVERLAP：第 {p} 对没有出现 D=0 的直接切换"
    for c, k in cats.items():
        assert k > 0, f"NO_OVERLAP：情形 {c} 没有覆盖（{cats}）"
    METRICS["no_overlap_cycles"] = b.n
