"""gcd32 的参考：结果用 math.gcd，拍数用 spec/architecture.md 4.4 的模型；寄存器索引按 spec 第 3 节。

测试和上板向量生成器共用。期望值只来自合同和 spec，不来自 RTL。
"""
import math
import random

MASK32 = 0xFFFFFFFF
MASK64 = 0xFFFFFFFFFFFFFFFF

# spec 第 3 节寄存器表
REG_ID = 0
REG_A = 1
REG_B = 2
REG_CTRL = 3
REG_STATUS = 4
REG_RESULT = 5
REG_CYCLES = 6
ID_VALUE = 0x0000_0047_4344_3332  # ASCII "GCD32"
TABLE = range(0, 7)

ST_BUSY = 0x1
ST_DONE = 0x2

BOUND_CYCLES = 70  # 合同 BOUND


def gcd32_model(A, B):
    """spec 4.4 的参考定义：返回 (RESULT, n)。"""
    a, b, k, n = A, B, 0, 0
    while True:
        n += 1
        if a == 0 or b == 0:
            g = b if a == 0 else a
            break
        if a % 2 == 0 and b % 2 == 0:
            a >>= 1
            b >>= 1
            k += 1
        elif a % 2 == 0:
            a >>= 1
        elif b % 2 == 0:
            b >>= 1
        elif a > b:
            a = (a - b) >> 1
        else:
            b = (b - a) >> 1
    return g << k, n + k


def expect(A, B):
    """(math.gcd 结果, spec 模型拍数)，并自检模型结果与 math.gcd 一致。"""
    r, n = gcd32_model(A, B)
    g = math.gcd(A, B)
    if r != g:
        raise AssertionError(f"spec 4.4 模型与 math.gcd 不一致：A={A:#x} B={B:#x} 模型 {r:#x} math.gcd {g:#x}")
    return g, n


# spec 4.4 给出的样例 (A, B) -> (RESULT, n)
SPEC_EXAMPLES = [
    ((0, 0), (0, 1)),
    ((0, 5), (5, 1)),
    ((7, 0), (7, 1)),
    ((0xFFFFFFFF, 0xFFFFFFFF), (0xFFFFFFFF, 2)),
    ((1, 0xFFFFFFFF), (1, 33)),
    ((1 << 31, 1 << 31), (1 << 31, 64)),
    ((0xFFFFFFFF, 0x80000000), (1, 64)),
    ((0x80000000, 0x40000000), (0x40000000, 63)),
]

FIB = [1, 2]
while FIB[-1] + FIB[-2] <= MASK32:
    FIB.append(FIB[-1] + FIB[-2])

PRIMES = [2, 3, 5, 7, 13, 997, 65521, 65537, 2147483647, 4294967291, 4294967279]


def boundary_values():
    """边界类的数值集合：0、1、最大值、2 的幂、2^i-1、素数、交替位等。"""
    vals = {0, 1, 2, 3, MASK32, MASK32 - 1, 0x7FFFFFFF, 0x80000000, 0x80000001,
            0xAAAAAAAA, 0x55555555, 0xFFFF0000, 0x0000FFFF, 0x12345678, 0xDEADBEEF,
            65521 * 65519, 3 * 5 * 7 * 11 * 13 * 17 * 19 * 23 * 29}
    vals.update(1 << i for i in range(32))
    vals.update((1 << i) - 1 for i in range(1, 33))
    vals.update(PRIMES)
    vals.update(p << 16 for p in (3, 5, 7, 65521) if (p << 16) <= MASK32)
    return sorted(v for v in vals if 0 <= v <= MASK32)


def boundary_pairs():
    """边界类的输入对，带类名：(类, A, B)。"""
    out = []
    vals = boundary_values()
    for a in vals:
        for b in vals:
            if a == 0 or b == 0:
                cls = "zero"
            elif a == b:
                cls = "equal"
            elif a == 1 or b == 1:
                cls = "one"
            elif a == MASK32 or b == MASK32:
                cls = "max"
            elif a & (a - 1) == 0 and b & (b - 1) == 0:
                cls = "pow2"
            elif math.gcd(a, b) == 1:
                cls = "coprime"
            else:
                cls = "cross"
            out.append((cls, a, b))
    # 互质：相邻斐波那契数、相邻整数、两个不同的素数
    for i in range(len(FIB) - 1):
        out.append(("coprime", FIB[i + 1], FIB[i]))
        out.append(("coprime", FIB[i], FIB[i + 1]))
    for x in (2, 3, 0x7FFFFFFE, 0xFFFFFFFE, 0x80000000, 123456789):
        out.append(("coprime", x, x + 1))
        out.append(("coprime", x + 1, x))
    # spec 4.4 样例和 4.5 的构造最坏输入
    for (a, b), _ in SPEC_EXAMPLES:
        out.append(("spec_example", a, b))
    out.extend(("worst", a, b) for a, b in worst_pairs())
    return out


def worst_pairs():
    """spec 4.5 的构造最坏输入：(2^31, 2^31)、(0xFFFFFFFF, 2^31) 及交换、(2^31, 2^30)、
    (2^m - 1, 2^31) m=1..32 及交换，再加 (2^m - 1, 2^p) 和 (2^i, 2^j) 的全部组合。"""
    out = [(1 << 31, 1 << 31), (MASK32, 1 << 31), (1 << 31, MASK32), (1 << 31, 1 << 30), (1 << 30, 1 << 31)]
    for m in range(1, 33):
        out.append(((1 << m) - 1, 1 << 31))
        out.append((1 << 31, (1 << m) - 1))
    for m in range(1, 33):
        for p in range(32):
            out.append(((1 << m) - 1, 1 << p))
            out.append((1 << p, (1 << m) - 1))
    for i in range(32):
        for j in range(32):
            out.append((1 << i, 1 << j))
    return out


def searched_worst(rng, tries=40000, keep=300):
    """按 spec 4.4 模型在随机和结构化的候选里找拍数最多的输入（只是选激励，拍数仍从总线外部量）。"""
    cands = []
    for _ in range(tries):
        kind = rng.randrange(4)
        if kind == 0:
            a, b = rng.getrandbits(32), rng.getrandbits(32)
        elif kind == 1:
            sh = rng.randrange(32)
            a = ((rng.getrandbits(32) | 1) << sh) & MASK32
            b = ((rng.getrandbits(32) | 1) << sh) & MASK32
        elif kind == 2:
            a = rng.getrandbits(32) | 0x80000000
            b = 1 << rng.randrange(32)
        else:
            a = rng.getrandbits(32) | 0x80000001
            b = (rng.getrandbits(32) | 0x80000000) & ~1 & MASK32
        if rng.randrange(2):
            a, b = b, a
        cands.append((gcd32_model(a, b)[1], a, b))
    cands.sort(reverse=True)
    return [(a, b) for _, a, b in cands[:keep]]


def random_pair(rng):
    """随机输入：均匀 32 位为主，加上带公共因子、随机位长两类（都是随机数）。"""
    kind = rng.randrange(10)
    if kind < 7:
        return rng.getrandbits(32), rng.getrandbits(32)
    if kind < 9:
        g = rng.getrandbits(rng.randrange(1, 17)) | 1
        g <<= rng.randrange(8)
        lim = max(1, MASK32 // max(g, 1))
        return (g * rng.randrange(lim + 1)) & MASK32, (g * rng.randrange(lim + 1)) & MASK32
    wa, wb = rng.randrange(1, 33), rng.randrange(1, 33)
    return rng.getrandbits(wa), rng.getrandbits(wb)
