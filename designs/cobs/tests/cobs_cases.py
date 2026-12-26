"""测试用例（固定种子）：ENC/LOOP 的包、DEC_DIRECT 的合法流、ERR 的坏流。仿真测试和板测向量生成器共用。

每个用例都带类别名，生成器和测试按类别统计并断言规模（不只是总数）。
"""

import random

from cobs_ref import (encode, encode_short, stuff_data, decode_stream,
                      ERR_NONE, ERR_TRUNC, ERR_LONG, ERR_EMPTY)

SEED = 20261225
N_RANDOM = 3000


def _nz(rng, n):
    """n 个非 0 字节；偶尔偏向 01 / FF（码字的值）。"""
    mode = rng.random()
    if mode < 0.1:
        return [rng.choice((0x01, 0xFF)) for _ in range(n)]
    return [rng.randint(1, 255) for _ in range(n)]


def _packet(rng, n, p0):
    out = []
    for _ in range(n):
        if rng.random() < p0:
            out.append(0)
        else:
            out.append(0xFF if rng.random() < 0.05 else (0x01 if rng.random() < 0.05 else rng.randint(1, 255)))
    return out


def specified_packets():
    """合同列出的指定类别：[(类别, 字节)]。"""
    rng = random.Random(SEED + 1)
    out = []
    for n in (1, 254, 255, 1024):
        out.append((f"zeros_{n}", [0] * n))
    for n in (1, 253, 254, 255, 508, 509, 762, 763, 1016, 1017, 1024):
        out.append((f"nonzero_{n}", _nz(rng, n)))
    # 254 的整数倍附近放一个 0
    seen = set()
    for m in (254, 508, 762, 1016):
        for d in (-2, -1, 0, 1, 2):
            pos = m + d
            for L in (pos + 1, pos + 2, 1024):
                if pos < L <= 1024 and (pos, L) not in seen:
                    seen.add((pos, L))
                    p = _nz(rng, L)
                    p[pos] = 0
                    out.append((f"zero_near_254k", p))
    # 开头一个 0，然后恰好 254 / 508 个非 0（结尾的块是 254 个非 0）
    for n in (254, 508, 762):
        out.append(("zero_then_254k", [0] + _nz(rng, n)))
    # 码字值的字节：全 01、全 FF
    for n in (254, 1024):
        out.append(("all_ff", [0xFF] * n))
        out.append(("all_01", [0x01] * n))
    # 0 和非 0 交替、每个块都是 1 字节
    out.append(("alternating", [0, 0x55] * 512))
    return out


SPEC_CATS = ["zeros_1", "zeros_254", "zeros_255", "zeros_1024", "nonzero_1", "nonzero_253", "nonzero_254",
             "nonzero_255", "nonzero_508", "nonzero_509", "nonzero_1024", "zero_near_254k"]


def random_packets(n=N_RANDOM):
    rng = random.Random(SEED)
    out = []
    for _ in range(n):
        r = rng.random()
        if r < 0.5:
            L = rng.randint(1, 1024)
        elif r < 0.7:
            L = min(1024, max(1, 254 * rng.randint(1, 4) + rng.randint(-3, 3)))
        elif r < 0.85:
            L = rng.randint(1, 16)
        else:
            L = rng.randint(1000, 1024)
        r = rng.random()
        if r < 0.2:
            p0 = 0.0
        elif r < 0.4:
            p0 = rng.uniform(0, 0.02)
        elif r < 0.8:
            p0 = rng.random()
        elif r < 0.85:
            p0 = 1.0
        else:
            p0 = rng.uniform(0.9, 1.0)
        out.append(("random", _packet(rng, L, p0)))
    return out


def enc_packets():
    """ENC 和 LOOP 用的包（同一份）：指定类别在前，再 3,000 个随机包。"""
    return specified_packets() + random_packets()


# ---------------------------------------------------------------- 解码端的流

def _enc_any(rng, p):
    return encode(p) if rng.random() < 0.5 else encode_short(p)


def _good(rng, maxlen=300):
    L = rng.randint(1, maxlen)
    return _packet(rng, L, rng.choice((0.0, 0.01, 0.2, 0.6, 1.0)))


def _zeros(rng, kmax=3):
    return [0] * rng.randint(0, kmax)


def direct_streams():
    """DEC_DIRECT 的合法流：[(类别, 流, 还原出的包)]，每条流一次 DEC_GO，正确包不超过 4 个、长度 ≤ 8192。"""
    rng = random.Random(SEED + 2)
    out = []

    def add(cat, pkts, forms=None, gaps=None):
        s = []
        for i, p in enumerate(pkts):
            s += (gaps[i] if gaps else [])
            f = forms[i] if forms else "paper"
            s += encode(p) if f == "paper" else encode_short(p)
        s += (gaps[len(pkts)] if gaps and len(gaps) > len(pkts) else [])
        assert len(s) <= 8192
        out.append((cat, s, [list(p) for p in pkts]))

    # 两种 254 结尾写法
    for n in (254, 508, 762, 1016):
        p = _nz(rng, n)
        add("end254_paper", [p], ["paper"])
        add("end254_short", [p], ["short"])
        q = [0] + _nz(rng, n) if n < 1024 else p
        add("end254_paper", [q], ["paper"])
        add("end254_short", [q], ["short"])
        r = _packet(rng, 100, 0.3) + [0] + _nz(rng, n) if n + 101 <= 1024 else p
        add("end254_short", [r], ["short"])
    # 两种写法的包放在同一次 GO 里
    for _ in range(6):
        pk = [_nz(rng, 254 * rng.randint(1, 4)) for _ in range(rng.randint(2, 4))]
        add("end254_mixed_multi", pk, [rng.choice(("paper", "short")) for _ in pk],
            [_zeros(rng) for _ in range(len(pk) + 1)])
    # 边界上的合法包：1024 个 0 写成 01 × 1025、1024 个非 0、1 字节
    out.append(("len1024_zeros_ones", [1] * 1025 + [0], [[0] * 1024]))
    add("len1024", [_nz(rng, 1024)])
    add("len1024", [[0] * 1024])
    add("len1", [[0]])
    add("len1", [[0x37]])
    # 包间多余的 00
    for _ in range(20):
        pk = [_good(rng) for _ in range(rng.randint(1, 4))]
        add("extra_zeros", pk, [rng.choice(("paper", "short")) for _ in pk],
            [[0] * rng.randint(1, 5) for _ in range(len(pk) + 1)])
    add("extra_zeros", [[0x42]], None, [[0] * 40, [0] * 40])
    # 一次 GO 多包
    for _ in range(120):
        k = rng.randint(2, 4)
        pk = [_good(rng, rng.choice((16, 300, 1024))) for _ in range(k)]
        add("multi", pk, [rng.choice(("paper", "short")) for _ in pk],
            [_zeros(rng, 2) if rng.random() < 0.5 else [] for _ in range(k + 1)])
    add("multi_max", [_nz(rng, 1024) for _ in range(4)])
    add("multi_max", [[0] * 1024 for _ in range(3)] + [_packet(rng, 1024, 0.5)])
    # 单包，随机写法
    for _ in range(60):
        p = _good(rng, 1024)
        add("single", [p], [rng.choice(("paper", "short"))])
    for cat, s, pk in out:
        r = decode_stream(s)
        assert [e for e, _ in r] == [ERR_NONE] * len(pk) and [d for _, d in r] == pk, cat
    return out


def overflow_streams():
    """D-9：一次 GO 里 5..8 个正确包（多出 4 个的计 OVF）。"""
    rng = random.Random(SEED + 3)
    out = []
    for k in (5, 6, 8):
        pk = [_good(rng, 200) for _ in range(k)]
        s = []
        for p in pk:
            s += _zeros(rng, 1) + _enc_any(rng, p)
        out.append((f"overflow_{k}", s, pk))
    return out


# ---------------------------------------------------------------- 坏流

def _trunc_frame(rng, kind):
    if kind == "trunc_first":
        c = rng.randint(2, 255)
        return [c] + _nz(rng, rng.randint(0, c - 2)) + [0]
    if kind == "trunc_code2":
        return [2, 0]
    if kind == "trunc_ff":
        return [0xFF] + _nz(rng, rng.randint(0, 253)) + [0]
    if kind == "trunc_after_ff":
        c = rng.randint(2, 255)
        return [0xFF] + _nz(rng, 254) + [c] + _nz(rng, rng.randint(0, c - 2)) + [0]
    if kind == "trunc_later":
        while True:
            p = _packet(rng, rng.randint(2, 1024), rng.choice((0.0, 0.01, 0.1, 0.5)))
            s = stuff_data(p)
            starts, i = [], 0
            while i < len(s):
                starts.append(i)
                i += s[i]
            cands = [st for st in starts if s[st] >= 2]
            if len(cands) >= 1 and (len(starts) >= 2 or rng.random() < 0.3):
                st = rng.choice(cands[1:] if len(cands) > 1 else cands)
                j = rng.randint(0, s[st] - 2)
                return s[:st + 1 + j] + [0]
    if kind == "trunc_user":        # 用户的例子：03 11 00 22 00，两次截断
        return [0x03, 0x11, 0x00, 0x22, 0x00]
    if kind == "long_trunc":        # 还原超过 1024 后被截断：按 D-4 的优先顺序判截断
        c = rng.randint(3, 255)
        return ([0xFF] + _nz(rng, 254)) * rng.randint(5, 6) + [c] + _nz(rng, rng.randint(0, c - 2)) + [0]
    raise ValueError(kind)


def _long_frame(rng, kind):
    if kind == "long_ff5":
        return ([0xFF] + _nz(rng, 254)) * rng.randint(5, 7) + [0]
    if kind == "long_1025":
        return rng.choice((encode, encode_short))(_nz(rng, 1025)) if rng.random() < 0.5 else encode([0] * 1025)
    if kind == "long_zeros":        # 01 × n：n−1 个 0
        return [1] * rng.randint(1026, 1300) + [0]
    if kind == "long_random":
        return rng.choice((encode, encode_short))(_packet(rng, rng.randint(1025, 2400),
                                                          rng.choice((0.0, 0.01, 0.3, 0.9))))
    if kind == "long_ff_end":       # 以 FF 块结尾的过长包（不带 01）
        return encode_short(_packet(rng, 100, 0.2) + [0] + _nz(rng, 1016))
    raise ValueError(kind)


def _empty_frame(rng, kind):
    if kind == "empty":
        return [1, 0]
    if kind == "empty_after_zeros":
        return [0] * rng.randint(1, 4) + [1, 0]
    if kind == "empty_twice":
        return [1, 0, 1, 0]
    raise ValueError(kind)


TRUNC_KINDS = ["trunc_first", "trunc_code2", "trunc_ff", "trunc_after_ff", "trunc_later", "trunc_user", "long_trunc"]
LONG_KINDS = ["long_ff5", "long_1025", "long_zeros", "long_random", "long_ff_end"]
EMPTY_KINDS = ["empty", "empty_after_zeros", "empty_twice"]


def bad_streams():
    """ERR 的坏流：[dict(cls, kind, stream, n_bad, n_good, prefix_good)]。

    每类 72 条（共 216 条），每个 kind 按轮转分配，且轮转覆盖每类的全部 kind（断言）；
    前缀 0..3 个正确包（过长包放在 RES_COUNT 为 1、2、3 之后的情形都有），坏包后多数紧跟一个正确包。
    """
    rng = random.Random(SEED + 4)
    per_class = 72
    out = []
    for cls, kinds, mk in ((ERR_TRUNC, TRUNC_KINDS, _trunc_frame), (ERR_LONG, LONG_KINDS, _long_frame),
                           (ERR_EMPTY, EMPTY_KINDS, _empty_frame)):
        for i in range(per_class):
            kind = kinds[i % len(kinds)]
            npre = i % 4                                   # 0,1,2,3 个前缀正确包
            pre_pk = [_good(rng, rng.choice((8, 200, 1024))) for _ in range(npre)]
            s = []
            for p in pre_pk:
                s += _zeros(rng, 1) + _enc_any(rng, p)
            if rng.random() < 0.3:
                s += [0] * rng.randint(1, 3)               # 坏包前多余的 00
            s += mk(rng, kind)
            post_pk = []
            r = rng.random()
            if r < 0.8 and npre < 4:                         # 坏包后紧跟一个正确包
                if rng.random() < 0.25:
                    s += [0] * rng.randint(1, 2)
                q = _good(rng, rng.choice((4, 64, 300)))
                post_pk.append(q)
                s += _enc_any(rng, q)
            res = decode_stream(s)
            bad = [e for e, _ in res if e != ERR_NONE]
            goods = [d for e, d in res if e == ERR_NONE]
            assert bad and all(e == cls for e in bad), (kind, bad)
            assert goods == pre_pk + post_pk, kind
            assert len(s) <= 8192
            out.append(dict(cls=cls, kind=kind, stream=s, n_bad=len(bad), n_good=len(goods), prefix_good=npre,
                            follow_good=bool(post_pk)))
    # 三类混在一次 GO 里
    for i in range(12):
        s, kinds = [], []
        for cls, kl, mk in ((ERR_TRUNC, TRUNC_KINDS, _trunc_frame), (ERR_LONG, LONG_KINDS, _long_frame),
                            (ERR_EMPTY, EMPTY_KINDS, _empty_frame)):
            k = kl[(i + len(kinds)) % len(kl)]
            s += mk(rng, k) + _enc_any(rng, _good(rng, 50))
            kinds.append(k)
        res = decode_stream(s)
        out.append(dict(cls="mixed", kind="mixed:" + "+".join(kinds), stream=s,
                        n_bad=sum(1 for e, _ in res if e != ERR_NONE), n_good=sum(1 for e, _ in res if e == ERR_NONE),
                        prefix_good=0, follow_good=True))
    for cls, kinds in ((ERR_TRUNC, TRUNC_KINDS), (ERR_LONG, LONG_KINDS), (ERR_EMPTY, EMPTY_KINDS)):
        used = {d["kind"] for d in out if d["cls"] == cls}
        assert used == set(kinds), (cls, used)
        for npre in range(4):
            assert any(d["cls"] == cls and d["prefix_good"] == npre for d in out)
    return out


def summary():
    """每类的数目（生成器和测试都打印并断言它）。"""
    from collections import Counter
    pk = enc_packets()
    c = Counter(cat for cat, _ in pk)
    b = bad_streams()
    bc = Counter(d["cls"] for d in b)
    bk = Counter(d["kind"] for d in b)
    ds = direct_streams()
    dc = Counter(cat for cat, _, _ in ds)
    return dict(packets=c, bad_by_class=bc, bad_by_kind=bk, direct=dc)


if __name__ == "__main__":
    s = summary()
    for k, v in s.items():
        print(k, dict(v))
