"""sort8 的数据类别（仿真 test_func 和板测生成器共用）。

类别（合同 FUNC/BOARD）：
- random：均匀随机 16 位。
- all_same：8 个数全相同。
- sorted：已按该模式排好序（一半输入互不相同，一半带重复）。
- reversed：该模式排好序后逆序。
- many_dup：只取自 1 到 3 个值的池（池里一部分是极值或符号边界对）。
- extremes：只取 0x0000/0x7FFF/0x8000/0xFFFF（一半保证四个都在）。
- extremes_mixed：4 到 6 个极值混随机值。
- near_boundary：0x0000、0x7FFF/0x8000、0xFFFF 各 ±3 以内，有符号与无符号次序在这里分开。
"""

from sort8_ref import MASK16, EXTREMES, MODES, sort8, key_of

CATS = ("random", "all_same", "sorted", "reversed", "many_dup", "extremes", "extremes_mixed",
        "near_boundary")
DIRECTED = ("all_same", "sorted", "reversed", "many_dup", "extremes", "extremes_mixed",
            "near_boundary")


def rand_vals(rng, n=8):
    return [rng.getrandbits(16) for _ in range(n)]


def near_boundary(rng):
    centers = (0x0000, 0x7FFF, 0x8000, 0xFFFF)
    return [(rng.choice(centers) + rng.randint(-3, 3)) & MASK16 for _ in range(8)]


def dup_pool(rng):
    k = rng.choice((1, 2, 2, 3, 3))
    r = rng.random()
    if r < 0.25:
        pool = rng.sample(EXTREMES, k)
    elif r < 0.45:
        pool = list(rng.choice(((0x7FFF, 0x8000), (0x0001, 0xFFFF), (0x0000, 0xFFFF),
                                (0x8000, 0x8001), (0x0000, 0x0001))))
    else:
        pool = [rng.getrandbits(16) for _ in range(k)]
    return [rng.choice(pool) for _ in range(8)]


def extremes(rng, mixed):
    if not mixed:
        xs = [rng.choice(EXTREMES) for _ in range(8)]
        if rng.random() < 0.5:  # 一半保证四个极值都在
            for v, i in zip(EXTREMES, rng.sample(range(8), 4)):
                xs[i] = v
        return xs
    xs = rand_vals(rng)
    for i in rng.sample(range(8), rng.randint(4, 6)):
        xs[i] = rng.choice(EXTREMES)
    return xs


def is_sorted_for(xs, mode):
    ks = [key_of(x, mode) for x in xs]
    return all(ks[i] <= ks[i + 1] for i in range(len(ks) - 1))


def make_case(rng, cat, mode, same_value=None):
    if cat == "random":
        return rand_vals(rng)
    if cat == "all_same":
        v = rng.getrandbits(16) if same_value is None else same_value
        return [v] * 8
    if cat in ("sorted", "reversed"):
        src = rand_vals(rng) if rng.random() < 0.5 else dup_pool(rng)
        s = sort8(src, mode)[0]
        return s if cat == "sorted" else list(reversed(s))
    if cat == "many_dup":
        return dup_pool(rng)
    if cat == "extremes":
        return extremes(rng, False)
    if cat == "extremes_mixed":
        return extremes(rng, True)
    if cat == "near_boundary":
        return near_boundary(rng)
    raise ValueError(cat)


def check_case(xs, mode, cat):
    """断言一组数据确实是它声称的类别。"""
    assert len(xs) == 8 and all(0 <= x <= MASK16 for x in xs)
    if cat == "all_same":
        assert len(set(xs)) == 1, (cat, xs)
    elif cat == "sorted":
        assert is_sorted_for(xs, mode), (cat, mode, xs)
    elif cat == "reversed":
        assert is_sorted_for(list(reversed(xs)), mode), (cat, mode, xs)
    elif cat == "many_dup":
        assert len(set(xs)) <= 3, (cat, xs)
    elif cat == "extremes":
        assert set(xs) <= set(EXTREMES), (cat, xs)
    elif cat == "extremes_mixed":
        assert sum(1 for x in xs if x in EXTREMES) >= 4, (cat, xs)
    elif cat == "near_boundary":
        def dist(a, b):
            d = (a - b) & MASK16
            return min(d, 0x10000 - d)
        assert all(min(dist(x, c) for c in (0x0000, 0x7FFF, 0x8000, 0xFFFF)) <= 3 for x in xs), xs


def make_cases(rng, per_mode, same_values):
    """per_mode：{类别: 每种模式的组数}。same_values：全相同类依次取的值（全文件不重复）。
    返回 [(xs, mode, cat)]，已打乱。"""
    cases = []
    sv = iter(same_values)
    for mode in MODES:
        for cat in CATS:
            for _ in range(per_mode[cat]):
                xs = make_case(rng, cat, mode, next(sv) if cat == "all_same" else None)
                check_case(xs, mode, cat)
                cases.append((xs, mode, cat))
    rng.shuffle(cases)
    return cases


def distinct_same_values(rng, n):
    """n 个互不相同的值，极值和符号边界值在前。"""
    first = [0x0000, 0x7FFF, 0x8000, 0xFFFF, 0x0001, 0xFFFE, 0x8001, 0x7FFE]
    vals = list(first)
    seen = set(vals)
    while len(vals) < n:
        v = rng.getrandbits(16)
        if v not in seen:
            seen.add(v)
            vals.append(v)
    vals = vals[:n]
    # 让每种模式都分到极值：按模式轮流取（make_cases 按模式顺序消耗）
    per = n // 4
    out = []
    for m in range(4):
        chunk = [vals[i] for i in range(m, n, 4)][:per]
        out.extend(chunk)
    out.extend(v for v in vals if v not in set(out))
    return out[:n]
