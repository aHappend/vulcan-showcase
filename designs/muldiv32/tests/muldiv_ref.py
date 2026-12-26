"""muldiv32 的 Python 参考模型（Verifier 按规范独立写，不读 RTL）。

依据：The RISC-V Instruction Set Manual, Volume I: Unprivileged ISA, Document Version 20191213,
第 7 章 "M" Standard Extension, Version 2.0（第 43-45 页，表 7.1）。
来源：https://github.com/riscv/riscv-isa-manual/releases/download/Ratified-IMAFDQC/riscv-spec-20191213.pdf
（本单 web/f392624cc815cd3f259413cbd9ae2f38678ee930878855a0f4673019410d7554.txt）。

XLEN = 32。操作数 a = rs1 = OPA[31:0]，b = rs2 = OPB[31:0]；操作码按 funct3：
0 MUL, 1 MULH, 2 MULHSU, 3 MULHU, 4 DIV, 5 DIVU, 6 REM, 7 REMU。

- MUL: 2*XLEN 位乘积的低 XLEN 位。
- MULH / MULHU / MULHSU: 乘积的高 XLEN 位，有符号×有符号、无符号×无符号、有符号 rs1×无符号 rs2。
- DIV / DIVU: rs1 / rs2，向 0 取整；REM / REMU: 对应的余数，REM 的符号与被除数相同；
  dividend = divisor * quotient + remainder。
- 表 7.1：除以 0：DIVU = 2^L-1，REMU = x，DIV = -1，REM = x；
  溢出（仅有符号，-2^(L-1) / -1）：DIV = -2^(L-1)，REM = 0。

ref(op, a, b) 是主模型（Python 精确整数）。alt(op, a, b) 是第二种独立写法（64 位补码截断乘法、
逐位恢复除法），self_check() 用它和规范里的手算锚点核对主模型，测试和板测向量生成器开始前都调用。
"""

import random

XLEN = 32
MASK = (1 << XLEN) - 1
MASK64 = (1 << 64) - 1
INT_MIN = 1 << (XLEN - 1)          # 0x80000000 的位型

OPS = ["MUL", "MULH", "MULHSU", "MULHU", "DIV", "DIVU", "REM", "REMU"]
OPCODE = {name: i for i, name in enumerate(OPS)}
DIV_OPS = (4, 5, 6, 7)
SIGNED_DIV_OPS = (4, 6)


def s32(x):
    """32 位位型 -> 有符号整数（二进制补码）。"""
    x &= MASK
    return x - (1 << XLEN) if x & INT_MIN else x


def u32(x):
    return x & MASK


def _trunc_div(n, d):
    """向 0 取整的整数除法（Python 的 // 向下取整，不能直接用）。"""
    q = abs(n) // abs(d)
    return -q if (n < 0) != (d < 0) else q


def ref(op, a, b):
    """主参考模型：返回 32 位结果的位型（0..2^32-1）。"""
    a &= MASK
    b &= MASK
    if op == 0:                                   # MUL
        return (a * b) & MASK                     # 低 32 位与符号无关
    if op == 1:                                   # MULH: signed x signed
        return ((s32(a) * s32(b)) >> XLEN) & MASK
    if op == 2:                                   # MULHSU: signed rs1 x unsigned rs2
        return ((s32(a) * u32(b)) >> XLEN) & MASK
    if op == 3:                                   # MULHU
        return ((a * b) >> XLEN) & MASK
    if op == 4:                                   # DIV
        if b == 0:
            return MASK                           # -1
        if a == INT_MIN and b == MASK:
            return INT_MIN                        # 溢出：-2^31
        return _trunc_div(s32(a), s32(b)) & MASK
    if op == 5:                                   # DIVU
        if b == 0:
            return MASK                           # 2^32 - 1
        return a // b
    if op == 6:                                   # REM
        if b == 0:
            return a                              # 被除数
        if a == INT_MIN and b == MASK:
            return 0                              # 溢出：0
        n, d = s32(a), s32(b)
        return (n - d * _trunc_div(n, d)) & MASK
    if op == 7:                                   # REMU
        if b == 0:
            return a
        return a % b
    raise ValueError(f"opcode {op} 不在 0..7")


# ---------------------------------------------------------------------------
# 第二种写法：只用于核对主模型
# ---------------------------------------------------------------------------

def _sext64(x):
    x &= MASK
    return (x | (MASK << 32)) if x & INT_MIN else x


def _restoring_divu(n, d):
    """32 位逐位恢复除法（d != 0）：返回 (商, 余数)。"""
    q, r = 0, 0
    for i in range(XLEN - 1, -1, -1):
        r = (r << 1) | ((n >> i) & 1)
        if r >= d:
            r -= d
            q |= 1 << i
    return q, r


def alt(op, a, b):
    a &= MASK
    b &= MASK
    if op < 4:
        x = _sext64(a) if op in (1, 2) else a
        y = _sext64(b) if op == 1 else b
        p = (x * y) & MASK64                      # 64 位补码乘积（模 2^64）
        return p & MASK if op == 0 else (p >> 32) & MASK
    if b == 0:
        return MASK if op in (4, 5) else a
    if op in (5, 7):
        q, r = _restoring_divu(a, b)
        return q if op == 5 else r
    na, nb = a >> 31, b >> 31                     # 符号位
    ma = ((~a + 1) & MASK) if na else a           # |a|，-2^31 得 0x80000000
    mb = ((~b + 1) & MASK) if nb else b
    q, r = _restoring_divu(ma, mb)
    if na ^ nb:
        q = (~q + 1) & MASK
    if na:
        r = (~r + 1) & MASK
    return q if op == 4 else r                    # 溢出时 q = 0x80000000，r = 0，自然得出


# 规范第 7 章、表 7.1 和 spec/architecture.md 第 5 节的手算锚点（不由模型算出）
ANCHORS = [
    # (op, a, b, 期望)
    (0, 0xFFFFFFFF, 0xFFFFFFFF, 0x00000001),      # (-1)*(-1) 低位
    (1, 0x80000000, 0x80000000, 0x40000000),      # 2^62 的高 32 位
    (2, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFF),      # -1 * (2^32-1) = -(2^32-1)，高位 -1
    (3, 0xFFFFFFFF, 0xFFFFFFFF, 0xFFFFFFFE),      # (2^32-1)^2 = 2^64 - 2^33 + 1
    (4, 0xFFFFFFF9, 0x00000002, 0xFFFFFFFD),      # DIV(-7, 2) = -3
    (6, 0xFFFFFFF9, 0x00000002, 0xFFFFFFFF),      # REM(-7, 2) = -1
    (4, 0x00000007, 0xFFFFFFFE, 0xFFFFFFFD),      # DIV(7, -2) = -3
    (6, 0x00000007, 0xFFFFFFFE, 0x00000001),      # REM(7, -2) = 1
    (4, 0x12345678, 0x00000000, 0xFFFFFFFF),      # 除以 0
    (5, 0x12345678, 0x00000000, 0xFFFFFFFF),
    (6, 0x12345678, 0x00000000, 0x12345678),
    (7, 0x12345678, 0x00000000, 0x12345678),
    (4, 0x80000000, 0xFFFFFFFF, 0x80000000),      # 溢出
    (6, 0x80000000, 0xFFFFFFFF, 0x00000000),
    (5, 0x80000000, 0xFFFFFFFF, 0x00000000),      # 无符号：不溢出
    (7, 0x80000000, 0xFFFFFFFF, 0x80000000),
    (0, 0x00010000, 0x00010000, 0x00000000),      # 2^32 低位为 0
    (3, 0x00010000, 0x00010000, 0x00000001),
    (2, 0x80000000, 0x00000002, 0xFFFFFFFF),      # -2^31 * 2 = -2^32，高位 -1
    (1, 0x80000000, 0x00000002, 0xFFFFFFFF),
    (3, 0x80000000, 0x00000002, 0x00000001),
    (5, 0xFFFFFFFF, 0x00000007, 0x24924924),      # (2^32-1)/7
    (7, 0xFFFFFFFF, 0x00000007, 0x00000003),
    (4, 0x80000000, 0x00000003, 0xD5555556),      # -715827882
    (6, 0x80000000, 0x00000003, 0xFFFFFFFE),      # -2
]


def self_check(n_random=20000, seed=20191213):
    """主模型对手算锚点、对第二种写法核对；不一致时抛 AssertionError。返回核对的例数。"""
    for op, a, b, want in ANCHORS:
        got = ref(op, a, b)
        assert got == want, f"参考模型锚点不符：{OPS[op]}({a:#010x}, {b:#010x}) = {got:#010x}，手算 {want:#010x}"
    rng = random.Random(seed)
    vals = boundary_set()
    n = 0
    for op in range(8):
        for a in vals:
            for b in vals:
                assert ref(op, a, b) == alt(op, a, b), f"两种写法不一致：{OPS[op]}({a:#x}, {b:#x})"
                n += 1
    for _ in range(n_random):
        op = rng.randrange(8)
        a = rand_operand(rng)
        b = rand_operand(rng)
        r1, r2 = ref(op, a, b), alt(op, a, b)
        assert r1 == r2, f"两种写法不一致：{OPS[op]}({a:#x}, {b:#x}) {r1:#x} != {r2:#x}"
        # 除法恒等式（非除零、非溢出）
        if op in DIV_OPS and b != 0 and not (op in SIGNED_DIV_OPS and a == INT_MIN and b == MASK):
            if op in (4, 6):
                q, r = s32(ref(4, a, b)), s32(ref(6, a, b))
                assert s32(b) * q + r == s32(a) and abs(r) < abs(s32(b)) and (r == 0 or (r < 0) == (s32(a) < 0))
            else:
                q, r = ref(5, a, b), ref(7, a, b)
                assert b * q + r == a and r < b
        n += 1
    return n + len(ANCHORS)


# ---------------------------------------------------------------------------
# 操作数的类别（测试和板测生成器共用）
# ---------------------------------------------------------------------------

def boundary_set():
    """扩展边界集：0、±1、±2、±3、最大正数、最小负数、最大正数减 1、最小负数加 1、若干 2 的幂及其相邻值、
    交替位型、16 位边界。共 28 个值，两两组合 784 对。"""
    v = [
        0x00000000, 0x00000001, 0xFFFFFFFF, 0x00000002, 0xFFFFFFFE, 0x00000003, 0xFFFFFFFD,
        0x7FFFFFFF, 0x80000000, 0x7FFFFFFE, 0x80000001,
        0x00000004, 0x00000010, 0x00000080, 0x00000100, 0x00008000, 0x00010000,
        0x00800000, 0x40000000, 0xC0000000,          # 2^30 与 -2^30
        0x0000FFFF, 0xFFFF0000, 0xFFFF8000, 0x00007FFF,
        0x55555555, 0xAAAAAAAA, 0x3FFFFFFF, 0x00000007,
    ]
    assert len(set(v)) == len(v)
    return v


BOARD_EDGE = [0x00000000, 0x00000001, 0xFFFFFFFF, 0x7FFFFFFF, 0x80000000]


def value_with_bits(rng, s):
    """有效位数恰为 s 的无符号数（s = 0 得 0；s = 32 时最高位为 1）。"""
    if s == 0:
        return 0
    return (1 << (s - 1)) | rng.getrandbits(s - 1) if s > 1 else 1


def signed_with_magnitude_bits(rng, s):
    """|x| 的有效位数恰为 s 的 32 位有符号数（位型）。s = 32 只有 -2^31。"""
    if s == 32:
        return INT_MIN
    m = value_with_bits(rng, s)
    if m and rng.random() < 0.5:
        return (-m) & MASK
    return m


def dividend_bits(op, a):
    """被除数的有效位数：有符号除法按 |a|，无符号按 a。"""
    a &= MASK
    if op in SIGNED_DIV_OPS:
        return abs(s32(a)).bit_length()
    return a.bit_length()


def rand_operand(rng):
    """随机操作数的混合分布：一半均匀 32 位，其余按有效位均匀、小幅值、边界值。"""
    r = rng.random()
    if r < 0.5:
        return rng.getrandbits(32)
    if r < 0.8:
        x = value_with_bits(rng, rng.randrange(33))
        return ((-x) & MASK) if rng.random() < 0.5 else x
    if r < 0.92:
        return rng.randrange(-20, 21) & MASK
    return rng.choice(boundary_set())


if __name__ == "__main__":
    print("self_check:", self_check(), "例一致")
