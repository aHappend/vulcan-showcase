"""alu32 的 Python 参考模型（Verifier 按 RV32I 规范独立编写，见 spec/architecture.md §3、§4）。

只用标准库：cocotb 测试、板测向量生成器和 compute 程序共用它。
"""
import random

M32 = 0xFFFFFFFF
M64 = 0xFFFFFFFFFFFFFFFF
ID_VALUE = 0x414C553332000001
RESET_RESULT = 0x0000000100000000

# 寄存器索引（§3）
OP_A, OP_B, OPCODE, RESULT, ID = 0, 1, 2, 3, 4
ADDR_SPACE = 1 << 18

# 操作码 = RV32I {funct7[5], funct3}
ADD, SLL, SLT, SLTU, XOR, SRL, OR, AND, SUB, SRA = 0x0, 0x1, 0x2, 0x3, 0x4, 0x5, 0x6, 0x7, 0x8, 0xD
OPNAMES = {ADD: "ADD", SLL: "SLL", SLT: "SLT", SLTU: "SLTU", XOR: "XOR", SRL: "SRL",
           OR: "OR", AND: "AND", SUB: "SUB", SRA: "SRA"}
DEFINED_OPS = (ADD, SUB, SLL, SRL, SRA, SLT, SLTU, XOR, OR, AND)
UNDEFINED_OPS = tuple(op for op in range(16) if op not in OPNAMES)   # 9 A B C E F
assert UNDEFINED_OPS == (0x9, 0xA, 0xB, 0xC, 0xE, 0xF)


def opname(op):
    return OPNAMES.get(op, f"UNDEF{op:X}")


def signed32(x):
    x &= M32
    return x - (1 << 32) if x & 0x80000000 else x


def alu(a, b, op):
    """RESULT[31:0]：RV32I 定义。a、b 为 32 位无符号数，op 为 4 位。"""
    a &= M32
    b &= M32
    sh = b & 31
    if op == ADD:
        return (a + b) & M32
    if op == SUB:
        return (a - b) & M32
    if op == SLL:
        return (a << sh) & M32
    if op == SRL:
        return a >> sh
    if op == SRA:
        return (signed32(a) >> sh) & M32
    if op == SLT:
        return 1 if signed32(a) < signed32(b) else 0
    if op == SLTU:
        return 1 if a < b else 0
    if op == XOR:
        return a ^ b
    if op == OR:
        return a | b
    if op == AND:
        return a & b
    return 0


def compare_bits(a, b):
    """(EQ, LT, LTU)，总由 a、b 算出，与操作码无关。"""
    a &= M32
    b &= M32
    return (int(a == b), int(signed32(a) < signed32(b)), int(a < b))


def result_word(a, b, op):
    """RESULT 寄存器的 64 位字：[31:0] 结果，[32] EQ，[33] LT，[34] LTU，[63:35]=0。"""
    eq, lt, ltu = compare_bits(a, b)
    return alu(a, b, op & 0xF) | (eq << 32) | (lt << 33) | (ltu << 34)


def describe_result(word):
    return (f"res=0x{word & M32:08x} EQ={(word >> 32) & 1} LT={(word >> 33) & 1} "
            f"LTU={(word >> 34) & 1} hi[63:35]=0x{word >> 35:x}")


class RegFile:
    """寄存器映射模型（§3）：写掩码、只读寄存器、18 位全译码。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.a = 0
        self.b = 0
        self.op = 0

    def read(self, addr):
        if addr == OP_A:
            return self.a
        if addr == OP_B:
            return self.b
        if addr == OPCODE:
            return self.op
        if addr == RESULT:
            return result_word(self.a, self.b, self.op)
        if addr == ID:
            return ID_VALUE
        return 0

    def write(self, addr, data):
        if addr == OP_A:
            self.a = data & M32
        elif addr == OP_B:
            self.b = data & M32
        elif addr == OPCODE:
            self.op = data & 0xF
        # RESULT、ID、未定义地址：写入无效


# ---------------------------------------------------------------- 边界运算（EDGE，板测共用）
V5 = (0x00000000, 0x00000001, 0xFFFFFFFF, 0x7FFFFFFF, 0x80000000)
SHIFT_A = (0x80000000, 0x7FFFFFFF, 0xFFFFFFFF, 0x00000001, 0x80000001, 0x12345678, 0xDEADBEEF,
           0xA5A5A5A5, 0x00000000)
SHIFT_B = (0, 1, 2, 15, 16, 30, 31, 32, 33, 63, 64, 0xFFFFFFE0, 0xFFFFFFE1, 0xFFFFFFFE, 0xFFFFFFFF,
           0x7FFFFFE0, 0x8000001F, 0x00000100, 0xFFFFFF9F)
SIGN_DIFF_PAIRS = ((0x80000000, 0x7FFFFFFF), (0x7FFFFFFF, 0x80000000), (0xFFFFFFFF, 0x00000001),
                   (0x00000001, 0xFFFFFFFF), (0xFFFFFFFF, 0x00000000), (0x00000000, 0xFFFFFFFF),
                   (0x80000000, 0x00000000), (0x00000000, 0x80000000), (0x80000000, 0x00000001),
                   (0x00000001, 0x80000000), (0xFFFFFFFE, 0x00000002), (0x80000001, 0x7FFFFFFE))
SAME_SIGN_PAIRS = ((0xFFFFFFFE, 0xFFFFFFFF), (0xFFFFFFFF, 0xFFFFFFFE), (0x80000000, 0x80000001),
                   (0x7FFFFFFE, 0x7FFFFFFF), (0x00000001, 0x00000002), (0x12345678, 0x12345678))
CARRY_PAIRS = ((0x7FFFFFFF, 0x00000001), (0xFFFFFFFF, 0x00000001), (0x80000000, 0xFFFFFFFF),
               (0x80000000, 0x00000001), (0x00000000, 0x00000001), (0x7FFFFFFF, 0xFFFFFFFF),
               (0x0000FFFF, 0x00000001), (0x00FFFFFF, 0x00000001), (0x00010000, 0xFFFF0000),
               (0x0000FFFF, 0xFFFF0001), (0x55555555, 0xAAAAAAAB), (0xAAAAAAAA, 0x55555556),
               (0xFFFFFFFF, 0xFFFFFFFF), (0x80000000, 0x80000000), (0x7FFFFFFF, 0x7FFFFFFF))


def edge_ops():
    """全部边界运算 [(a, b, op, cls)]，去重、顺序确定。cls 标明类别，供覆盖计数。"""
    out = []
    seen = set()

    def add(a, b, op, cls):
        key = (a & M32, b & M32, op)
        if key not in seen:
            seen.add(key)
            out.append((a & M32, b & M32, op, cls))

    # 1. 五个值两两组合 × 16 个操作码（10 种定义 + 6 个未定义）
    for a in V5:
        for b in V5:
            for op in DEFINED_OPS + UNDEFINED_OPS:
                add(a, b, op, "pairs5")
    # 2. 移位：移位量 0、1、31，b 高位非零只取低 5 位
    for a in SHIFT_A:
        for b in SHIFT_B:
            for op in (SLL, SRL, SRA):
                add(a, b, op, "shift")
    rng = random.Random(0x5A17)
    for a in (0x80000001, 0xDEADBEEF):
        for sh in range(32):
            for hi in (0, rng.getrandbits(27) | 1):
                for op in (SLL, SRL, SRA):
                    add(a, (hi << 5) | sh, op, "shift_all")
    # 3. 有符号、无符号比较结果不同的对（以及对照的同号对）× 10 种操作
    diff = list(SIGN_DIFF_PAIRS)
    while len(diff) < len(SIGN_DIFF_PAIRS) + 16:
        a = rng.getrandbits(32)
        b = rng.getrandbits(32)
        if (a ^ b) & 0x80000000:
            diff.append((a, b))
    for a, b in diff:
        _, lt, ltu = compare_bits(a, b)
        assert lt != ltu, f"sign-diff pair {a:#x},{b:#x} has LT==LTU"
        for op in DEFINED_OPS:
            add(a, b, op, "sign_diff")
    for a, b in SAME_SIGN_PAIRS:
        for op in DEFINED_OPS:
            add(a, b, op, "same_sign")
    # 4. 进位、溢出
    for a, b in CARRY_PAIRS:
        for op in (ADD, SUB, SLT, SLTU):
            add(a, b, op, "carry")
            add(b, a, op, "carry")
    # 5. 只差一位（EQ=0 的最难情况）
    for x in (0x00000000, 0xFFFFFFFF, 0x9E3779B9):
        for k in range(32):
            for op in (SUB, SLTU, SLT):
                add(x, x ^ (1 << k), op, "one_bit")
    return out


# ---------------------------------------------------------------- 随机操作数（FUNC、负载、板测）
_NEAR = (0x00000000, 0x00000001, 0xFFFFFFFF, 0x7FFFFFFF, 0x80000000)


def rand_operands(rng):
    """一对随机操作数，混合多个类别（均匀、相等、相邻、异号、边界附近、进位链）。"""
    c = rng.random()
    if c < 0.45:
        return rng.getrandbits(32), rng.getrandbits(32)
    if c < 0.55:                                   # a == b
        a = rng.getrandbits(32)
        return a, a
    if c < 0.65:                                   # b = a ± 小数
        a = rng.getrandbits(32)
        return a, (a + rng.randint(-4, 4)) & M32
    if c < 0.75:                                   # 强制异号
        a = rng.getrandbits(32)
        b = rng.getrandbits(32)
        return a, (b & 0x7FFFFFFF) | ((~a) & 0x80000000)
    if c < 0.85:                                   # 边界值附近
        a = (rng.choice(_NEAR) + rng.randint(-3, 3)) & M32
        b = (rng.choice(_NEAR) + rng.randint(-3, 3)) & M32
        return a, b
    if c < 0.93:                                   # 进位链
        k = rng.randint(0, 32)
        a = ((1 << k) - 1) & M32
        if rng.random() < 0.5:
            a ^= rng.getrandbits(32) & ~((1 << k) - 1) & M32
        if rng.random() < 0.5:
            b = rng.randint(0, 3)
        else:
            b = ((~a) + rng.randint(-2, 2)) & M32
        return a, b
    # 小数与移位量
    return rng.getrandbits(rng.randint(1, 32)), rng.getrandbits(rng.randint(1, 32))
