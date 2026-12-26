"""bitcount 的 Python 参考模型（Verifier 按合同的定义独立写成；Builder 不读）。

定义（合同假设第 2 条，spec/architecture.md §2）：位 0 是最低位，字节 0 是 bits[7:0]，全部无符号 64 位。
  POPCNT: 1 的个数，0..64
  CLZ:    从 bit 63 往下数到第一个 1 之前的 0 的个数；x=0 时 64
  CTZ:    从 bit 0 往上数到第一个 1 之前的 0 的个数；x=0 时 64
  LOWBIT: x & (-x) mod 2^64；x=0 时 0
  BREV:   结果 bit i = x bit (63-i)
  BSWAP:  结果字节 i = x 字节 (7-i)

每个结果都按定义逐位/逐字节算（循环），不借助硬件式的技巧，便于与定义对照。
selfcheck() 用 spec §5 的 7 个锚点（intake 独立算出，合同原文）核对本模型。
操作数生成器（boundary_operands / random_operands）供 tests/test_func.py 和 tests/gen_board_vectors.py 共用。
"""

M64 = (1 << 64) - 1

NAMES = ("OPERAND", "POPCNT", "CLZ", "CTZ", "LOWBIT", "BREV", "BSWAP", "ID", "WR_COUNT")
ID_VALUE = 0x0000000042495443  # spec §2 索引 7："BITC"


def popcnt(x):
    return sum((x >> i) & 1 for i in range(64))


def clz(x):
    n = 0
    for i in range(63, -1, -1):
        if (x >> i) & 1:
            break
        n += 1
    return n  # x=0 时循环走完，n=64


def ctz(x):
    n = 0
    for i in range(64):
        if (x >> i) & 1:
            break
        n += 1
    return n  # x=0 时 64


def lowbit(x):
    return x & ((-x) & M64)


def brev(x):
    r = 0
    for i in range(64):
        if (x >> (63 - i)) & 1:
            r |= 1 << i
    return r


def bswap(x):
    r = 0
    for i in range(8):
        r |= ((x >> (8 * (7 - i))) & 0xFF) << (8 * i)
    return r


_cache = {}


def results(x):
    """六个结果，按寄存器索引 1..6 的顺序：(POPCNT, CLZ, CTZ, LOWBIT, BREV, BSWAP)。"""
    x &= M64
    r = _cache.get(x)
    if r is None:
        r = (popcnt(x), clz(x), ctz(x), lowbit(x), brev(x), bswap(x))
        _cache[x] = r
    return r


# spec/architecture.md §5（= 合同假设第 3 条），逐字抄录：输入: pop clz ctz low brev bswap
ANCHORS = (
    (0x0000000000000000, 0, 64, 64, 0x0000000000000000, 0x0000000000000000, 0x0000000000000000),
    (0xFFFFFFFFFFFFFFFF, 64, 0, 0, 0x0000000000000001, 0xFFFFFFFFFFFFFFFF, 0xFFFFFFFFFFFFFFFF),
    (0x0000000000000001, 1, 63, 0, 0x0000000000000001, 0x8000000000000000, 0x0100000000000000),
    (0x8000000000000000, 1, 0, 63, 0x8000000000000000, 0x0000000000000001, 0x0000000000000080),
    (0xFFFFFFFFFFFFFFFE, 63, 0, 1, 0x0000000000000002, 0x7FFFFFFFFFFFFFFF, 0xFEFFFFFFFFFFFFFF),
    (0x0123456789ABCDEF, 32, 7, 0, 0x0000000000000001, 0xF7B3D591E6A2C480, 0xEFCDAB8967452301),
    (0x00F0000000000100, 5, 8, 8, 0x0000000000000100, 0x0080000000000F00, 0x000100000000F000),
)


def selfcheck():
    """用 7 个锚点核对参考模型；不一致就抛出 AssertionError（测试本身的错误，不是设计的）。"""
    for a in ANCHORS:
        x, want = a[0], tuple(a[1:])
        got = results(x)
        for k in range(6):
            assert got[k] == want[k], (
                f"参考模型自检失败：x={x:#018x} 的 {NAMES[k + 1]} 模型给 {got[k]:#x}，锚点是 {want[k]:#x}")
    # 定义之间的几条独立关系，再查一遍模型自身
    import random as _r
    g = _r.Random(12345)
    for _ in range(2000):
        x = g.getrandbits(64)
        p, lz, tz, lo, bv, bs = results(x)
        assert p == bin(x).count("1")
        assert lz == 64 - x.bit_length()
        assert lo == (x & ~(x - 1) & M64 if x else 0)
        assert tz == (lo.bit_length() - 1 if x else 64)
        assert bv == int(format(x, "064b")[::-1], 2)
        assert bs == int.from_bytes(x.to_bytes(8, "little"), "big")
        assert brev(bv) == x and bswap(bs) == x
    return True


def boundary_operands():
    """130 个边界值：0、全 1、64 个只有一位为 1、64 个只有一位为 0（按此顺序）。"""
    ops = [0, M64]
    ops += [1 << i for i in range(64)]
    ops += [M64 ^ (1 << i) for i in range(64)]
    assert len(ops) == 130 and len(set(ops)) == 130
    return ops


def random_operand(rng):
    """一个随机数，1 的密度有变化（比例写在 notes/test-plan.md）：
    30% 均匀 64 位；30% 先均匀取 1 的个数 k∈0..64 再随机放 k 个位；
    25% 随机区间 [lo,hi]，两端位置 1、区间内按随机密度填（控制 CLZ=63-hi、CTZ=lo）；
    15% 每位独立以概率 p 置 1，p 偏向很稀或很密。"""
    u = rng.random()
    if u < 0.30:
        return rng.getrandbits(64)
    if u < 0.60:
        k = rng.randint(0, 64)
        x = 0
        for b in rng.sample(range(64), k):
            x |= 1 << b
        return x
    if u < 0.85:
        lo = rng.randint(0, 63)
        hi = rng.randint(lo, 63)
        p = rng.random()
        x = (1 << lo) | (1 << hi)
        for b in range(lo + 1, hi):
            if rng.random() < p:
                x |= 1 << b
        return x
    p = rng.random() ** 3
    if rng.random() < 0.5:
        p = 1.0 - p
    x = 0
    for b in range(64):
        if rng.random() < p:
            x |= 1 << b
    return x


def random_operands(rng, n, exclude=()):
    """n 个两两不同、且不在 exclude 里的随机数。"""
    seen = set(exclude)
    out = []
    while len(out) < n:
        x = random_operand(rng)
        if x in seen:
            continue
        seen.add(x)
        out.append(x)
    return out


def coverage(ops):
    """POPCNT、CLZ、CTZ 各自出现过的值的集合。"""
    pc, lz, tz = set(), set(), set()
    for x in ops:
        r = results(x)
        pc.add(r[0])
        lz.add(r[1])
        tz.add(r[2])
    return pc, lz, tz


def check_coverage(ops, what):
    full = set(range(65))
    for name, s in zip(("POPCNT", "CLZ", "CTZ"), coverage(ops)):
        miss = sorted(full - s)
        assert not miss, f"{what}：{name} 没有覆盖到的值 {miss}（测试生成器的问题）"
