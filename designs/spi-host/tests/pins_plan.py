"""PINS 的激励与期望：先把整段输入时间线和每个输出的期望变化表算好，台架只按时间线驱动、记录变化、比对。

记号：“沿 v 起可见”的输入在时刻 10v ns（沿 v-1 之后的下降沿）驱动，被沿 v 第一次采样。
寄存器输出在沿 e（时刻 10e+5 ns）变化。期望表 = [(沿, 变化后的值)]，只列值真正改变的沿，
起点是复位值，所以比对变化表等于逐拍比对每个输出的值。

对端模型（独立于 RTL，按合同 + spec P-2..P-8）：
- 每帧 e0 由输入算出：tx_valid 与 tx_ready 同为 1 的第一个沿，tx_ready = 不在帧中（沿 e0+1..e_end+1 之外）且 rx_ready。
- cs_n：e0 拉低所选一路，e_end = e0 + S + (2N-1)·D + H 拉高。
- sck：T_k = e0 + S + k·D 翻转；帧间每个沿装入 cfg_cpol（P-1）。
- mosi：CPHA=0 第 0 位在 e0、第 j 位在 T_{2j-1}；CPHA=1 第 j 位在 T_{2j}；e_end 变 0；帧间 0。
- miso：只在周期 [A_j-1, A_j) 给对端第 j 位；周期 [A_j, A_j+1) 和 [A_j-2, A_j-1) 给它的反码，其余周期随机。
- rx_valid：e_end 拉高一拍；rx_data 在那一拍等于对端发的 N 位（按位序放置，高位 0）。
- busy：e0 到 e_end。
"""

import bisect
import random

import spi_ref as R

R0 = 20          # 第一个不在复位中的沿（rst_n=1 在时刻 10*R0 驱动）
CHECK_TXREADY_FROM = R0 + 2


def _rand_div(rng):
    x = rng.random()
    if x < 0.35:
        return rng.randint(0, 255)
    if x < 0.70:
        return rng.randint(0, 7)
    return rng.randint(8, 63)


def _rand_sh(rng):
    x = rng.random()
    if x < 0.40:
        return rng.randint(1, 4)
    if x < 0.70:
        return rng.randint(5, 32)
    return rng.randint(1, 255)


def rand_cfg(rng):
    return R.Cfg(cpol=rng.getrandbits(1), cpha=rng.getrandbits(1), n=rng.choice((8, 16, 32)),
                 lsb=rng.getrandbits(1), path=0, cs=rng.randint(0, 3), div=_rand_div(rng),
                 setup=_rand_sh(rng), hold=_rand_sh(rng))


def junk_cfg(rng):
    """帧中途给出的无关配置（合法值，P-9：不得影响本帧）。"""
    return R.Cfg(cpol=rng.getrandbits(1), cpha=rng.getrandbits(1), n=rng.choice((8, 16, 32)),
                 lsb=rng.getrandbits(1), path=0, cs=rng.randint(0, 3), div=rng.randint(0, 255),
                 setup=rng.randint(1, 255), hold=rng.randint(1, 255))


def directed_cfgs():
    """端点：DIV 0/1/2/255 × 四模式 × 三帧长 × 两位序 × (S,H) ∈ {1,255}²，片选轮换。"""
    out = []
    i = 0
    for div in (0, 1, 2, 255):
        for mode in range(4):
            for n in (8, 16, 32):
                for lsb in (0, 1):
                    for s, h in ((1, 1), (1, 255), (255, 1), (255, 255)):
                        out.append(R.Cfg(cpol=mode >> 1, cpha=mode & 1, n=n, lsb=lsb, cs=i % 4,
                                         div=div, setup=s, hold=h))
                        i += 1
    for div in (3, 127, 128, 254):
        for mode in range(4):
            out.append(R.Cfg(cpol=mode >> 1, cpha=mode & 1, n=32, lsb=mode & 1, cs=mode, div=div,
                             setup=1 + mode, hold=255 - mode))
    return out


class Frame:
    __slots__ = ("idx", "cfg", "tx", "peer", "e0", "e_end", "kind", "amb", "directed")


class Plan:
    pass


def build(seed=20261225, n_random=20000):
    rng = random.Random(seed)
    cfgs = [(c, True) for c in directed_cfgs()] + [(rand_cfg(rng), False) for _ in range(n_random)]
    rng.shuffle(cfgs)

    inputs = []          # (v, order, kind, val)
    init_cfg = R.Cfg(cpol=1, cpha=0, n=8, lsb=0, cs=0, div=0, setup=1, hold=1)
    cpol_tl = [(0, init_cfg.cpol)]
    frames = []
    rx_low = []          # [lo, hi)：rx_ready 在沿 lo..hi-1 为 0
    rx_free = R0         # 新的 rx_ready 事件只能放在这个沿之后
    miso_last = 0
    stats = {"b2b": 0, "gap": 0, "junk_mid": 0, "rx_block": 0, "rx_toggle_mid": 0}

    def put(v, order, kind, val):
        inputs.append((v, order, kind, val))
        if kind == "cfg":
            cpol_tl.append((v, val.cpol))

    prev = None
    for idx, (c, directed) in enumerate(cfgs):
        f = Frame()
        f.idx, f.cfg, f.directed = idx, c, directed
        f.tx = rng.getrandbits(32)
        f.peer = rng.getrandbits(c.n)
        if prev is None:
            v_cfg = R0 + 2
            put(v_cfg, 0, "cfg", c)
            v_tv = v_cfg + 2 + rng.randint(0, 3)
            put(v_tv, 1, "tx", (1, f.tx))
            earliest = v_tv
            f.kind = "first"
        else:
            p0, pend = prev.e0, prev.e_end
            x = rng.random()
            if x < 0.30:
                f.kind = "b2b"
                stats["b2b"] += 1
                put(p0 + 1, 1, "tx", (1, f.tx))
                lo_v, hi_v = p0 + 1, pend - 1
                vs = sorted(rng.sample(range(lo_v, hi_v + 1), min(3, hi_v - lo_v + 1)))
                for v in vs[:-1]:
                    if rng.random() < 0.5:
                        put(v, 0, "cfg", junk_cfg(rng))
                        stats["junk_mid"] += 1
                put(vs[-1], 0, "cfg", c)
                v_tv = p0 + 1
            else:
                f.kind = "gap"
                stats["gap"] += 1
                put(p0 + 1, 1, "tx", (0, rng.getrandbits(32)))
                g = rng.randint(0, 12)
                if x > 0.80:
                    v = rng.randint(p0 + 1, pend - 1)
                    put(v, 0, "cfg", junk_cfg(rng))
                    stats["junk_mid"] += 1
                    lo_cfg = v + 1
                else:
                    lo_cfg = p0 + 1
                if rng.random() < 0.5:
                    v_cfg = rng.randint(max(lo_cfg, pend - 4), pend + 1 + g)   # 帧尾或帧间
                else:
                    v_cfg = rng.randint(lo_cfg, pend + 1 + g)
                put(v_cfg, 0, "cfg", c)
                v_tv = max(pend + 2 + g, v_cfg + 2)
                put(v_tv, 1, "tx", (1, f.tx))
            earliest = max(v_tv, pend + 2)
        # rx_ready=0 阻塞起始
        e0 = earliest
        if prev is not None and rng.random() < 0.15:
            lo_min = max(prev.e0 + 1, rx_free)
            lo = max(lo_min, earliest - rng.randint(0, 20))
            hi = lo + rng.randint(1, 40)
            put(lo, 2, "rx_ready", 0)
            put(hi, 2, "rx_ready", 1)
            rx_low.append((lo, hi))
            rx_free = hi + 1
            if lo <= earliest < hi:
                e0 = hi
                stats["rx_block"] += 1
        f.e0 = e0
        f.e_end = e0 + R.frame_len(c)
        # 帧中途 rx_ready 抖动（不得影响本帧）
        if rng.random() < 0.10 and f.e_end - 2 > max(e0 + 2, rx_free):
            lo = rng.randint(max(e0 + 2, rx_free), f.e_end - 2)
            hi = rng.randint(lo + 1, f.e_end - 1)
            put(lo, 2, "rx_ready", 0)
            put(hi, 2, "rx_ready", 1)
            rx_low.append((lo, hi))
            rx_free = hi + 1
            stats["rx_toggle_mid"] += 1
        rx_free = max(rx_free, e0 + 1)
        # miso
        A = R.sample_edges(c, e0)
        bits = [R.bit_j(f.peer, j, c.n, c.lsb) for j in range(c.n)]
        val = {}
        for j, a in enumerate(A):
            val[a] = bits[j]
        for j, a in enumerate(A):
            val.setdefault(a + 1, 1 - bits[j])
        for j, a in enumerate(A):
            val.setdefault(a - 1, 1 - bits[j])
        keys = sorted(val)
        for i, k in enumerate(keys):
            seq = [(k, val[k])]
            if i + 1 < len(keys) and keys[i + 1] - k >= 2:
                seq.append((rng.randint(k + 1, keys[i + 1] - 1), rng.getrandbits(1)))
            for v, b in seq:
                if b != miso_last:
                    put(v, 3, "miso", b)
                    miso_last = b
        frames.append(f)
        prev = f
    put(prev.e0 + 1, 1, "tx", (0, 0))
    end_edge = prev.e_end + 30

    inputs.sort(key=lambda t: (t[0], t[1]))
    cpol_tl.sort(key=lambda t: t[0])
    cpol_v = [v for v, _ in cpol_tl]

    def cpol_at(t):
        i = bisect.bisect_right(cpol_v, t) - 1
        return cpol_tl[i][1]

    # ---- 期望变化表
    exp = {"cs_n": [], "sck": [], "mosi": [], "busy": [], "rx_valid": []}
    exp_rx = []
    amb_ends = set()
    sck = 0
    mosi = 0
    seg_a = R0
    for f in frames:
        c = f.cfg
        # 帧间：每个沿装入 cfg_cpol
        b = f.e0 - 1
        if cpol_at(seg_a) != sck:
            sck = cpol_at(seg_a)
            exp["sck"].append((seg_a, sck))
        i = bisect.bisect_right(cpol_v, seg_a)
        while i < len(cpol_v) and cpol_v[i] <= b:
            if cpol_tl[i][1] != sck:
                sck = cpol_tl[i][1]
                exp["sck"].append((cpol_v[i], sck))
            i += 1
        assert sck == c.cpol and cpol_at(f.e0) == c.cpol and cpol_at(f.e0 - 1) == c.cpol, \
            f"计划自检：帧 {f.idx} 起始时 cfg_cpol 不稳定"
        # 帧
        exp["cs_n"].append((f.e0, 0xF & ~(1 << c.cs)))
        exp["cs_n"].append((f.e_end, 0xF))
        exp["busy"].append((f.e0, 1))
        exp["busy"].append((f.e_end + 1, 0))
        exp["rx_valid"].append((f.e_end, 1))
        exp["rx_valid"].append((f.e_end + 1, 0))
        exp_rx.append((f.e_end, f.peer))
        for t, v in R.sck_edges(c, f.e0):
            exp["sck"].append((t, v))
            sck = v
        for t, v in R.mosi_values(c, f.e0, f.tx):
            if v != mosi:
                exp["mosi"].append((t, v))
                mosi = v
        f.amb = cpol_at(f.e_end) != c.cpol
        if f.amb:
            amb_ends.add(f.e_end)
        seg_a = f.e_end + 1
    # 最后一段帧间
    if cpol_at(seg_a) != sck:
        sck = cpol_at(seg_a)
        exp["sck"].append((seg_a, sck))
    for v, p in cpol_tl:
        if seg_a < v <= end_edge and p != sck:
            sck = p
            exp["sck"].append((v, sck))

    # tx_ready（按被采样的沿）：在帧中（e0+1..e_end+1）或 rx_ready=0 时为 0
    zeros = sorted([(f.e0 + 1, f.e_end + 1) for f in frames] + [(lo, hi - 1) for lo, hi in rx_low])
    merged = []
    for a, b in zeros:
        if merged and a <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    exp_txr = []        # 沿 > CHECK_TXREADY_FROM 的变化；CHECK_TXREADY_FROM 处的值为 1
    for a, b in merged:
        assert a > CHECK_TXREADY_FROM, "计划自检：tx_ready 的第一个 0 区间太早"
        exp_txr.append((a, 0))
        exp_txr.append((b + 1, 1))

    p = Plan()
    p.frames, p.inputs, p.exp, p.exp_rx, p.exp_txr = frames, inputs, exp, exp_rx, exp_txr
    p.amb_ends, p.end_edge, p.stats, p.init_cfg = amb_ends, end_edge, stats, init_cfg
    p.e0s = [f.e0 for f in frames]
    p.rx_low = rx_low
    # 覆盖统计
    cov = {"div": set(), "setup": set(), "hold": set(), "mode": set(), "n": set(), "lsb": set(), "cs": set()}
    for f in frames:
        c = f.cfg
        cov["div"].add(c.div); cov["setup"].add(c.setup); cov["hold"].add(c.hold)
        cov["mode"].add(c.mode); cov["n"].add(c.n); cov["lsb"].add(c.lsb); cov["cs"].add(c.cs)
    p.cov = cov
    p.n_random = n_random
    p.cycles = end_edge
    # busy 期望：背靠背帧 busy 在 e_end+1 落、e_end+2 起，变化表里两项相邻，保持原样
    return p


def describe(plan, edge):
    """把沿号翻成“第几帧、帧内哪个位置”，供失败消息用。"""
    i = bisect.bisect_right(plan.e0s, edge) - 1
    if i < 0:
        return f"沿 {edge}（第一帧 e0={plan.e0s[0]} 之前）"
    f = plan.frames[i]
    c = f.cfg
    rel = edge - f.e0
    where = f"e0+{rel}"
    base = f.e0 + c.setup
    if edge > f.e_end + 1:
        where += f"（帧后，e_end={f.e_end}）"
    elif edge == f.e_end:
        where += "（= e_end）"
    elif edge >= base and (edge - base) % c.d == 0 and (edge - base) // c.d < 2 * c.n:
        where += f"（= T_{(edge - base) // c.d}）"
    return (f"沿 {edge}，帧 #{f.idx}（{f.kind}{'，端点' if f.directed else ''}）{c}，"
            f"tx={f.tx:#010x} 对端={f.peer:#x}，e0={f.e0} e_end={f.e_end}，该沿 = {where}")
