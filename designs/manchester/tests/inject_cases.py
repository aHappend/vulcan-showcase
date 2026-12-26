"""INJECT 和板测向量共用的翻转组合生成器（spec §6；合同 INJECT 的保证条件）。

每个生成器返回 8 个 (pos, en)。未启用的寄存器给随机位置（常在帧内），必须不起作用。
"""
import mc_model as m

KINDS = ["guaranteed", "start", "last", "out_of_range", "duplicate", "adjacent", "both_halves",
         "disabled_only", "random8", "flat"]



def _pad(rng, flips, B):
    flips = list(flips)
    while len(flips) < 8:
        pos = rng.choice([rng.randrange(2 * B), rng.randrange(65536)])
        flips.append((pos, 0))
    rng.shuffle(flips)
    return flips


def _spaced_bits(rng, N, k, lo=1, hi=None):
    """数据位 lo..hi（默认 1..8N−1，不含最后一个数据位）里取至多 k 个、两两相隔 ≥ 2 的位。"""
    hi = 8 * N - 1 if hi is None else hi
    cand = list(range(lo, hi + 1))
    rng.shuffle(cand)
    bits = []
    for b in cand:
        if len(bits) >= k:
            break
        if all(abs(b - x) >= 2 for x in bits):
            bits.append(b)
    return bits


def make(rng, kind, N):
    B = 8 * N + 1
    if kind == "guaranteed":
        k = rng.randint(1, 8)
        bits = _spaced_bits(rng, N, k)
        if N == 1 and rng.random() < 0.3:
            bits = _spaced_bits(rng, N, 4)
        fl = [(2 * b + rng.randint(0, 1), 1) for b in bits]
        if N >= 2 and rng.random() < 0.3:
            # 边界：第一个数据位、倒数第二个数据位
            ends = [b for b in (1, 8 * N - 1) if all(abs(b - x) >= 2 for x in bits)]
            fl = fl[:8 - len(ends)] + [(2 * b + rng.randint(0, 1), 1) for b in ends]
        flips = _pad(rng, fl, B)
        assert m.flips_guaranteed(N, flips) is not None
        return flips
    if kind == "start":
        fl = [(rng.choice([0, 1]), 1)]
        if rng.random() < 0.5:
            fl.append((1 - fl[0][0], 1))
        fl += [(2 * b + rng.randint(0, 1), 1) for b in _spaced_bits(rng, N, rng.randint(0, 3), lo=3)]
        return _pad(rng, fl, B)
    if kind == "last":
        fl = [(2 * B - rng.choice([1, 2]), 1)]
        if rng.random() < 0.3:
            fl.append((2 * B - 1 if fl[0][0] == 2 * B - 2 else 2 * B - 2, 1))
        fl += [(2 * b + rng.randint(0, 1), 1) for b in _spaced_bits(rng, N, rng.randint(0, 3), hi=max(1, 8 * N - 3))]
        return _pad(rng, fl, B)
    if kind == "out_of_range":
        outs = [2 * B, 2 * B + 1, 2 * B + rng.randint(2, 50), 65535, rng.randint(2 * B, 65535),
                32768 + rng.randrange(2 * B)]          # 低 15 位落在帧内：必须按 16 位比较
        fl = [(p, 1) for p in rng.sample(outs, rng.randint(1, 4)) if p <= 65535]
        fl += [(2 * b + rng.randint(0, 1), 1) for b in _spaced_bits(rng, N, rng.randint(0, 3))]
        return _pad(rng, fl, B)
    if kind == "duplicate":
        bits = _spaced_bits(rng, N, rng.randint(1, 3))
        p = 2 * bits[0] + rng.randint(0, 1)
        fl = [(p, 1)] * rng.randint(2, 3) + [(2 * b + rng.randint(0, 1), 1) for b in bits[1:]]
        fl.append((p, 0))
        return _pad(rng, fl[:8], B)
    if kind == "adjacent":
        if 8 * N - 1 < 2:
            b = 1
        else:
            b = rng.randint(1, 8 * N - 1)
        run = rng.randint(2, 4)
        fl = [(2 * k + rng.randint(0, 1), 1) for k in range(b, min(b + run, B))]
        return _pad(rng, fl[:8], B)
    if kind == "both_halves":
        bits = _spaced_bits(rng, N, rng.randint(1, 3))
        fl = [(2 * bits[0], 1), (2 * bits[0] + 1, 1)] + [(2 * b + rng.randint(0, 1), 1) for b in bits[1:]]
        return _pad(rng, fl, B)
    if kind == "disabled_only":
        return [(rng.randrange(2 * B), 0) for _ in range(8)]
    if kind == "flat":
        raise ValueError("flat 要用 make_flat（需要帧数据）")
    if kind == "random8":
        return [(rng.randrange(min(65536, 2 * B + 4)), 1) for _ in range(8)]
    raise ValueError(kind)


def flat_runs(levels):
    """电平序列里每段相同电平的长度（半位）。"""
    runs, cur = [], 1
    for a, b in zip(levels, levels[1:]):
        if a == b:
            cur += 1
        else:
            runs.append(cur)
            cur = 1
    runs.append(cur)
    return runs


def classify(N, flips, data):
    """一帧翻转组合的类别标签（用于覆盖统计）。flat5+：帧内（去掉首尾两段）有 ≥ 5 个半位的无跳变段。"""
    B = 8 * N + 1
    en = [p for p, e in flips if e]
    tags = set()
    if not en:
        return {"none"}
    if m.flips_guaranteed(N, flips) is not None:
        tags.add("guaranteed")
    if any(p in (0, 1) for p in en):
        tags.add("start")
    if any(p in (2 * B - 2, 2 * B - 1) for p in en):
        tags.add("last")
    if any(p >= 2 * B for p in en):
        tags.add("out_of_range")
    if any(32768 <= p and (p & 0x7FFF) < 2 * B for p in en):
        tags.add("out_of_range_low15_in_frame")
    if len(set(en)) != len(en):
        tags.add("duplicate")
    bits = sorted({p // 2 for p in en if p < 2 * B})
    if any(b - a == 1 for a, b in zip(bits, bits[1:])):
        tags.add("adjacent")
    halves = [p for p in set(en) if p < 2 * B]
    if any(p % 2 == 0 and p + 1 in halves for p in halves):
        tags.add("both_halves")
    runs = flat_runs(m.loop_levels(16, data, flips))[1:-1]
    if runs and max(runs) >= 5:
        tags.add("flat5+")
    return tags


def make_flat(rng, data, R):
    """造一个翻转组合，使帧内出现恰好 R 个半位的无跳变段（R = 4, 5, 6, 7），两端都是跳变。

    4 个半位 = 2D（保证条件下最长的平段）；5 个半位 = 2.5D，D 为偶数时恰好等于帧结束门限 E = ⌊5D/2⌋，
    用来区分 E 取得对不对。返回 8 个 (pos, en)，找不到时返回 None。"""
    N = len(data)
    B = 8 * N + 1
    base = m.loop_levels(16, data, [])
    for _ in range(4000):
        h = rng.randrange(3, max(4, 2 * B - R))      # 平段占半位 h−1 .. h+R−2
        want = base[h - 1]
        fl = [(x, 1) for x in range(h, h + R - 1) if base[x] != want]
        if not 1 <= len(fl) <= 8 or h + R - 1 >= 2 * B:
            continue
        lv = list(base)
        for x, _e in fl:
            lv[x] ^= 1
        if lv[h - 2] != want and lv[h + R - 1] != want:
            flips = list(fl)
            while len(flips) < 8:
                flips.append((rng.randrange(65536), 0))
            rng.shuffle(flips)
            return flips
    return None
