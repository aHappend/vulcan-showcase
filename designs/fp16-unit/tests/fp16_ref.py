"""fp16_unit 的 Python 参考模型（Verifier 按合同的数值规则独立写出）。

两条独立实现：
- ``ref_fast(op, a, b)``：整数实现（所有有限 binary16 值都是 2^-24 的整数倍，积是 2^-48 的整数倍），
  测试和上板向量生成器用它算期望值；
- ``ref_frac(op, a, b)``：用 fractions.Fraction 精确有理数，按合同的定义逐字写出
  （指数无界舍入判微小、舍入后不等于精确值即 NX、超过 0x7BFF 即 OF）；
- ``numpy_bits(op, a, b)``：numpy float16（float32 中算完再舍入，24 ≥ 2×11+2，加减乘的结果位正确），
  只核对结果位，NaN 统一成 0x7E00。

返回 (R, flags)，flags 的位序同 RESULT[19:16]：bit0 NX，bit1 UF，bit2 OF，bit3 NV。
操作码：1 ADD，2 SUB，3 MUL。
"""

from fractions import Fraction

ADD, SUB, MUL = 1, 2, 3
OPNAME = {ADD: "ADD", SUB: "SUB", MUL: "MUL"}
NX, UF, OF, NV = 1, 2, 4, 8
QNAN = 0x7E00
ID_VALUE = 0x0000_0001_4650_3136


def flag_str(f):
    s = [n for n, m in (("NV", NV), ("OF", OF), ("UF", UF), ("NX", NX)) if f & m]
    return "|".join(s) if s else "-"


def result_word(op, a, b, r, flags):
    """RESULT 整字 = {B, A, 5'b0, OPC, 4'b0, NV, OF, UF, NX, R}。"""
    return (b << 48) | (a << 32) | (op << 24) | (flags << 16) | r


def is_nan(x):
    return (x & 0x7C00) == 0x7C00 and (x & 0x3FF) != 0


def is_snan(x):
    return is_nan(x) and not (x & 0x200)


def is_inf(x):
    return (x & 0x7FFF) == 0x7C00


# ---------------------------------------------------------------- 整数实现

def _mag24(x):
    """有限 x 的绝对值，以 2^-24 为单位的整数。"""
    e = (x >> 10) & 0x1F
    m = x & 0x3FF
    if e == 0:
        return m
    return (m | 0x400) << (e - 1)


def _round_pack(sign, n, f):
    """把正的精确值 n·2^-f 舍入成 binary16（就近偶数），返回 (bits, flags)。"""
    # floor(log2(value)) = bitlen(n)-1-f
    e = n.bit_length() - 1 - f
    # 无界舍入到 11 位有效位：量子 2^(e-10)
    sh_u = e - 10 + f              # 丢掉的位数（以 n 的位计）
    if sh_u <= 0:
        ru_n, ru_sh, inexact_u = n << (-sh_u), 0, False
        ru = n << (-sh_u)           # 以 2^(e-10) 为单位
        ru_exp = e - 10
    else:
        q = n >> sh_u
        rem = n & ((1 << sh_u) - 1)
        half = 1 << (sh_u - 1)
        if rem > half or (rem == half and (q & 1)):
            q += 1
        ru = q
        ru_exp = e - 10
    # 无界舍入后的值 = ru · 2^ru_exp；微小：< 2^-14
    tiny = ru.bit_length() - 1 + ru_exp < -14
    # 溢出：> 65504 即 ≥ 2^16（无界舍入后值落在 2^k 的 11 位网格上）
    if ru.bit_length() - 1 + ru_exp >= 16:
        return (sign << 15) | 0x7C00, OF | NX
    # 有界舍入：量子 max(2^(e-10), 2^-24)
    qe = max(e - 10, -24)
    sh = qe + f
    if sh <= 0:
        q = n << (-sh)
        inexact = False
    else:
        q = n >> sh
        rem = n & ((1 << sh) - 1)
        half = 1 << (sh - 1)
        inexact = rem != 0
        if rem > half or (rem == half and (q & 1)):
            q += 1
    # 值 = q · 2^qe
    if qe == -24:
        # 次正规区（或进位到最小正规数）：q 就是 2^-24 的个数，q ≤ 1024 时编码就是 q
        # （q = 1024 编成 0x0400，指数 1 尾数 0，恰好成立）；q > 1024 时 e ≥ -14，下面处理
        if q <= 0x400:
            bits = q
        else:
            # e-10 == -24 时 e = -14，q ∈ (1024, 2048]
            bits = _pack_normal(q, qe)
    else:
        bits = _pack_normal(q, qe)
    flags = 0
    if inexact:
        flags |= NX
        if tiny:
            flags |= UF
    return (sign << 15) | bits, flags


def _pack_normal(q, qe):
    """q·2^qe，q ∈ [1024, 2048]（2048 表示进位），返回无符号编码。"""
    if q == 0x800:
        q = 0x400
        qe += 1
    # 值 = 1.m · 2^(qe+10)
    exp = qe + 10 + 15
    if exp >= 31:
        raise AssertionError("overflow must have been handled")
    return (exp << 10) | (q - 0x400)


def ref_fast(op, a, b):
    if op == SUB:
        b2 = b ^ 0x8000
        op2 = ADD
    else:
        b2 = b
        op2 = op
    if is_nan(a) or is_nan(b):
        return QNAN, (NV if (is_snan(a) or is_snan(b)) else 0)
    sa, sb = a >> 15, b2 >> 15
    if op2 == ADD:
        ia, ib = is_inf(a), is_inf(b2)
        if ia and ib:
            if sa != sb:
                return QNAN, NV
            return a, 0
        if ia:
            return a, 0
        if ib:
            return b2, 0
        va = _mag24(a) * (-1 if sa else 1)
        vb = _mag24(b2) * (-1 if sb else 1)
        s = va + vb
        if s == 0:
            if (a & 0x7FFF) == 0 and (b2 & 0x7FFF) == 0 and sa and sb:
                return 0x8000, 0
            return 0x0000, 0
        sign = 1 if s < 0 else 0
        return _round_pack(sign, abs(s), 24)
    # MUL
    sign = sa ^ sb
    ia, ib = is_inf(a), is_inf(b)
    za, zb = (a & 0x7FFF) == 0, (b & 0x7FFF) == 0
    if (ia and zb) or (ib and za):
        return QNAN, NV
    if ia or ib:
        return (sign << 15) | 0x7C00, 0
    if za or zb:
        return sign << 15, 0
    p = _mag24(a) * _mag24(b)
    return _round_pack(sign, p, 48)


# ---------------------------------------------------------------- 有理数实现

def _value(x):
    """binary16 x 的精确值（Fraction），x 有限。"""
    s = -1 if (x >> 15) else 1
    e = (x >> 10) & 0x1F
    m = x & 0x3FF
    if e == 0:
        return s * Fraction(m, 1 << 24)
    return s * Fraction(1024 + m, 1) * Fraction(2) ** (e - 25)


def _floor_log2(v):
    """v > 0 的 floor(log2 v)。"""
    e = v.numerator.bit_length() - v.denominator.bit_length()
    p = Fraction(2) ** e
    if v < p:
        e -= 1
    elif v >= 2 * p:
        e += 1
    return e


def _rne(v, quantum):
    """把 v ≥ 0 舍入到 quantum 的整数倍（就近偶数），返回 Fraction。"""
    t = v / quantum
    fl = t.numerator // t.denominator
    frac = t - fl
    if frac > Fraction(1, 2) or (frac == Fraction(1, 2) and fl % 2 == 1):
        fl += 1
    return fl * quantum


MAXF = Fraction(65504)
MIN_NORMAL = Fraction(1, 1 << 14)


def _encode(sign, r):
    """把可表示的有限非负值 r 编成 binary16。"""
    if r == 0:
        return sign << 15
    if r < MIN_NORMAL:
        m = r * (1 << 24)
        assert m.denominator == 1 and 0 < m < 1024
        return (sign << 15) | int(m)
    e = _floor_log2(r)
    mant = r / Fraction(2) ** (e - 10) - 1024
    assert mant.denominator == 1 and 0 <= mant < 1024
    exp = e + 15
    assert 1 <= exp <= 30
    return (sign << 15) | (exp << 10) | int(mant)


def _round_exact(v, zero_bits):
    """按合同的定义舍入精确值 v（Fraction），v == 0 时返回 zero_bits。"""
    if v == 0:
        return zero_bits, 0
    sign = 1 if v < 0 else 0
    m = abs(v)
    e = _floor_log2(m)
    # 指数无界、11 位有效位
    ru = _rne(m, Fraction(2) ** (e - 10))
    if ru > MAXF:
        return (sign << 15) | 0x7C00, OF | NX
    tiny = ru < MIN_NORMAL
    q = Fraction(2) ** max(e - 10, -24)
    r = _rne(m, q)
    assert r <= MAXF
    flags = 0
    if r != m:
        flags |= NX
        if tiny:
            flags |= UF
    return _encode(sign, r), flags


def ref_frac(op, a, b):
    if is_nan(a) or is_nan(b):
        return QNAN, (NV if (is_snan(a) or is_snan(b)) else 0)
    if op == SUB:
        b = b ^ 0x8000
        op = ADD
    sa, sb = a >> 15, b >> 15
    if op == ADD:
        if is_inf(a) and is_inf(b):
            return (QNAN, NV) if sa != sb else (a, 0)
        if is_inf(a):
            return a, 0
        if is_inf(b):
            return b, 0
        v = _value(a) + _value(b)
        # 精确和为 0：+0，只有两个都是 -0 时为 -0
        zero = 0x8000 if (a == 0x8000 and b == 0x8000) else 0x0000
        return _round_exact(v, zero)
    sign = sa ^ sb
    if is_inf(a) or is_inf(b):
        if (a & 0x7FFF) == 0 or (b & 0x7FFF) == 0:
            return QNAN, NV
        return (sign << 15) | 0x7C00, 0
    v = _value(a) * _value(b)
    if v == 0:
        return sign << 15, 0
    r, f = _round_exact(v, None)
    # 乘积的符号是异或（舍成 0 时也带这个符号）：v 的符号已等于异或
    return r, f


# ---------------------------------------------------------------- numpy 交叉核对

def numpy_bits(ops, As, Bs):
    """批量算结果位（NaN 统一 0x7E00），ops/As/Bs 是等长序列，返回 list[int]。"""
    import numpy as np
    ops = np.asarray(ops, dtype=np.int64)
    a = np.asarray(As, dtype=np.uint16).view(np.float16).astype(np.float32)
    b = np.asarray(Bs, dtype=np.uint16).view(np.float16).astype(np.float32)
    with np.errstate(all="ignore"):
        r_add = (a + b).astype(np.float16)
        r_sub = (a - b).astype(np.float16)
        r_mul = (a * b).astype(np.float16)
    r = np.where(ops == ADD, r_add, np.where(ops == SUB, r_sub, r_mul))
    bits = r.view(np.uint16).astype(np.int64)
    nan = np.isnan(r)
    bits = np.where(nan, QNAN, bits)
    return [int(x) for x in bits]


def crosscheck(triples, frac_every=1, with_numpy=True):
    """核对一批 (op, a, b)：ref_fast 与 numpy 的结果位（with_numpy）、与 ref_frac 的结果和标志（每 frac_every 个查一个）。
    返回 (numpy 核对数, fractions 核对数)；不一致时抛 AssertionError，消息写明哪一次。
    仿真测试里 with_numpy=False（不在 cocotb 进程里 import numpy），numpy 核对由 tests/check_ref.py 的 compute 作业做。"""
    ops = [t[0] for t in triples]
    As = [t[1] for t in triples]
    Bs = [t[2] for t in triples]
    nb = numpy_bits(ops, As, Bs) if with_numpy else None
    nf = 0
    for i, (op, a, b) in enumerate(triples):
        r, f = ref_fast(op, a, b)
        assert nb is None or r == nb[i], (
            f"参考模型自检失败：{OPNAME[op]} {a:#06x},{b:#06x}：整数模型 R={r:#06x}，numpy float16 给 {nb[i]:#06x}")
        if frac_every and i % frac_every == 0:
            r2, f2 = ref_frac(op, a, b)
            assert (r, f) == (r2, f2), (
                f"参考模型自检失败：{OPNAME[op]} {a:#06x},{b:#06x}：整数模型 R={r:#06x} {flag_str(f)}，"
                f"有理数模型 R={r2:#06x} {flag_str(f2)}")
            nf += 1
    return (len(triples) if with_numpy else 0), nf


# ---------------------------------------------------------------- 合同的边界值和定向用例

EDGE_VALUES = [
    0x0000, 0x8000, 0x7C00, 0xFC00, 0x7E00, 0xFE01, 0x7C01, 0xFD00, 0x0001, 0x8001,
    0x0002, 0x0200, 0x03FF, 0x83FF, 0x0400, 0x8400, 0x0401, 0x2400, 0x3800, 0xB800,
    0x3BFF, 0x3C00, 0xBC00, 0x3C01, 0x4000, 0xC000, 0x7800, 0x7BFE, 0x7BFF, 0xFBFF,
]
assert len(EDGE_VALUES) == 30 and len(set(EDGE_VALUES)) == 30


def edge_triples():
    """§6 的顺序：op ∈ (ADD, SUB, MUL)，a ∈ 清单，b ∈ 清单。"""
    return [(op, a, b) for op in (ADD, SUB, MUL) for a in EDGE_VALUES for b in EDGE_VALUES]


# 合同和 spec §5 的 16 条定向用例：(op, A, B, 期望 R, 期望标志)
DIRECTED = [
    (MUL, 0x3DA8, 0x02D4, 0x0400, NX),
    (MUL, 0x3BFF, 0x0400, 0x0400, UF | NX),
    (MUL, 0x0001, 0x3C00, 0x0001, 0),
    (MUL, 0x7BFF, 0x4000, 0x7C00, OF | NX),
    (ADD, 0x7BFF, 0x7BFF, 0x7C00, OF | NX),
    (MUL, 0x0001, 0x3800, 0x0000, UF | NX),
    (MUL, 0x0001, 0x3E00, 0x0002, UF | NX),
    (ADD, 0x03FF, 0x0001, 0x0400, 0),
    (SUB, 0x3C00, 0x3C00, 0x0000, 0),
    (ADD, 0x3C00, 0xBC00, 0x0000, 0),
    (ADD, 0x8000, 0x8000, 0x8000, 0),
    (SUB, 0x3C01, 0x3C00, 0x1400, 0),
    (SUB, 0x7C00, 0x7C00, 0x7E00, NV),
    (MUL, 0x0000, 0x7C00, 0x7E00, NV),
    (ADD, 0x7C01, 0x3C00, 0x7E00, NV),
    (MUL, 0xFE01, 0x3C00, 0x7E00, 0),
]
assert len(DIRECTED) == 16


def check_directed():
    """两条实现都必须给出合同写明的 16 条期望；不一致时抛 AssertionError。"""
    for op, a, b, r, f in DIRECTED:
        for name, fn in (("整数", ref_fast), ("有理数", ref_frac)):
            got = fn(op, a, b)
            assert got == (r, f), (
                f"参考模型自检失败（{name}实现）：{OPNAME[op]} {a:#06x},{b:#06x} 给 R={got[0]:#06x} "
                f"{flag_str(got[1])}，合同写的是 R={r:#06x} {flag_str(f)}")
    return len(DIRECTED)


# ---------------------------------------------------------------- spec §7 的随机分布

CATS = ("U", "C", "T", "L", "R", "B")


def category_list(n, rng):
    """配额：U 恰好 ceil(n/2)，C 12%、T/L/R 各 10% 取整（向下），余数给 B；再用同一个 rng 打乱。"""
    u = (n + 1) // 2
    c = n * 12 // 100
    t = n * 10 // 100
    l = n * 10 // 100
    r = n * 10 // 100
    bq = n - u - c - t - l - r
    cats = ["U"] * u + ["C"] * c + ["T"] * t + ["L"] * l + ["R"] * r + ["B"] * bq
    rng.shuffle(cats)
    return cats


def _mk(s, e, m):
    return (s << 15) | (e << 10) | m


def _split(rng, s):
    """把指数和 s 拆成 eA + eB，两者都在 [0, 30]。"""
    ea = rng.randint(max(0, s - 30), min(30, s))
    return ea, s - ea


R_MUL_MANT = (0x000, 0x001, 0x3FF, 0x200, 0x155, 0x2AA, 0x3FE)


def draw(rng, op, cat):
    """按 spec §7 在类别 cat 里为操作码 op 抽 (A, B)。"""
    gb = rng.getrandbits
    if cat == "U":
        return gb(16), gb(16)
    if cat == "B":
        e = EDGE_VALUES[rng.randrange(30)]
        o = gb(16)
        return (e, o) if gb(1) else (o, e)
    if op in (ADD, SUB):
        if cat == "C":
            sa, ea, ma = gb(1), rng.randrange(31), gb(10)
            if gb(1):
                # 抵消：尾数只差低 0–3 位，符号让有效运算成为相减；d 偏向 0（在 −2..2 内细化）
                d = rng.choice((-2, -1, -1, 0, 0, 0, 0, 1, 1, 2))
                eb = min(30, max(0, ea + d))
                k = rng.randrange(4)
                mb = ma ^ (gb(k) if k else 0)
                sb = (sa ^ 1) if op == ADD else sa
            else:
                d = rng.randint(-2, 2)
                eb = min(30, max(0, ea + d))
                mb, sb = gb(10), gb(1)
            return _mk(sa, ea, ma), _mk(sb, eb, mb)
        if cat == "T":
            return (_mk(gb(1), rng.randrange(3), gb(10)), _mk(gb(1), rng.randrange(3), gb(10)))
        if cat == "L":
            return (_mk(gb(1), rng.randint(28, 30), gb(10)), _mk(gb(1), rng.randint(28, 30), gb(10)))
        if cat == "R":
            d = rng.randint(1, 13)
            ea = rng.randint(d, 30)
            eb = ea - d
            k = min(d, 10)                     # B 的尾数里被移出的低 k 位
            half = 1 << (k - 1)
            pats = (0, 1, (1 << k) - 1, half, half - 1, half + 1, 1 << rng.randrange(k))
            p = pats[rng.randrange(7)] & ((1 << k) - 1)
            mb = (gb(10) & ~((1 << k) - 1) & 0x3FF) | p
            return _mk(gb(1), ea, gb(10)), _mk(gb(1), eb, mb)
        raise ValueError(cat)
    # MUL
    if cat == "C":
        ea, eb = _split(rng, rng.randint(41, 46))
        return _mk(gb(1), ea, gb(10)), _mk(gb(1), eb, gb(10))
    if cat == "T":
        ea, eb = _split(rng, rng.randint(3, 17))
        return _mk(gb(1), ea, gb(10)), _mk(gb(1), eb, gb(10))
    if cat == "L":
        big = _mk(gb(1), rng.randint(28, 30), gb(10))
        mid = _mk(gb(1), rng.randint(13, 17), gb(10))
        return (big, mid) if gb(1) else (mid, big)
    if cat == "R":
        ea, eb = _split(rng, rng.randint(3, 46))

        def mant():
            i = rng.randrange(8)
            return R_MUL_MANT[i] if i < 7 else gb(3)
        return _mk(gb(1), ea, mant()), _mk(gb(1), eb, mant())
    raise ValueError(cat)


def random_ops(seed, n, op):
    """单一操作码的 n 次随机运算（RAND_ADD/SUB/MUL）：返回 [(op, a, b, cat)]。"""
    import random
    rng = random.Random(seed)
    cats = category_list(n, rng)
    return [(op,) + draw(rng, op, c) + (c,) for c in cats]


def cycle_ops(seed, n, ops=(ADD, SUB, MUL)):
    """操作码依次循环（test_power）：返回 [(op, a, b, cat)]。"""
    import random
    rng = random.Random(seed)
    cats = category_list(n, rng)
    out = []
    for i, c in enumerate(cats):
        op = ops[i % len(ops)]
        out.append((op,) + draw(rng, op, c) + (c,))
    return out


if __name__ == "__main__":
    import random
    import sys
    import time
    print("定向用例自检：", check_directed(), "条一致")
    n, nf = crosscheck(edge_triples(), 1)
    print(f"边界 2,700：numpy 核对 {n}，有理数核对 {nf}")
    t0 = time.time()
    rng = random.Random(1)
    tri = [(rng.choice((1, 2, 3)), rng.getrandbits(16), rng.getrandbits(16)) for _ in range(200000)]
    n, nf = crosscheck(tri, 1)
    print(f"均匀随机：numpy {n}，有理数 {nf}，{time.time()-t0:.1f}s")
    for op in (1, 2, 3):
        t0 = time.time()
        ops = random_ops(0x647EC200 + op, 200000, op)
        n, nf = crosscheck([o[:3] for o in ops], 1)
        print(f"{OPNAME[op]} 分布：numpy {n}，有理数 {nf}，{time.time()-t0:.1f}s")
    sys.exit(0)
