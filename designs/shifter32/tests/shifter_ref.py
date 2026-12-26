"""shifter32 的 Python 参考模型：按合同（版本 1）的定义逐条写，不看 RTL。

A、B 为 32 位无符号数，s 为 0..31。
  0 SLL = (A << s) mod 2^32
  1 SRL = A >> s
  2 SRA = A 按有符号 32 位数算术右移 s 位
  3 ROL = ((A << s) | (A >> (32 - s))) mod 2^32，s = 0 时为 A
  4 ROR = ((A >> s) | (A << (32 - s))) mod 2^32，s = 0 时为 A
  5 FSR = ((A * 2^32 + B) >> s) mod 2^32，s = 0 时为 B
  6、7 未定义：0（spec/architecture.md §2）
"""

MASK32 = 0xFFFFFFFF

OPS = ("SLL", "SRL", "SRA", "ROL", "ROR", "FSR")
OPCODE = {name: i for i, name in enumerate(OPS)}

# 边界值集合 E（合同 BOARD_EDGE、spec §8）
EDGE = (0x00000000, 0xFFFFFFFF, 0x80000000, 0x7FFFFFFF, 0x00000001, 0x55555555)

# ID 寄存器的常数（spec §3）
ID_VALUE = 0x0000_0000_5348_3332


def shift(op: int, a: int, b: int, s: int) -> int:
    """op 0..7，a、b 32 位，s 0..31：32 位结果。"""
    a &= MASK32
    b &= MASK32
    if not 0 <= s <= 31:
        raise ValueError(f"shamt {s} out of 0..31")
    if op == 0:
        return (a << s) & MASK32
    if op == 1:
        return a >> s
    if op == 2:
        signed = a - (1 << 32) if a & 0x80000000 else a
        return (signed >> s) & MASK32  # Python 的 >> 对负数是算术右移
    if op == 3:
        if s == 0:
            return a
        return ((a << s) | (a >> (32 - s))) & MASK32
    if op == 4:
        if s == 0:
            return a
        return ((a >> s) | (a << (32 - s))) & MASK32
    if op == 5:
        return (((a << 32) | b) >> s) & MASK32
    if op in (6, 7):
        return 0
    raise ValueError(f"op {op} out of 0..7")


def _selfcheck() -> None:
    # 用户确认的已知答案（合同假设、spec §2）
    a, b = 0x11223344, 0xAABBCCDD
    assert shift(5, a, b, 8) == 0x44AABBCC, hex(shift(5, a, b, 8))
    assert shift(5, a, b, 0) == 0xAABBCCDD, hex(shift(5, a, b, 0))
    # 手算的几条，独立于上面的式子
    assert shift(0, 0x80000001, 0, 1) == 0x00000002
    assert shift(1, 0x80000000, 0, 31) == 0x00000001
    assert shift(2, 0x80000000, 0, 31) == 0xFFFFFFFF
    assert shift(2, 0x7FFFFFFF, 0, 30) == 0x00000001
    assert shift(2, 0x80000000, 0, 0) == 0x80000000
    assert shift(3, 0x80000001, 0, 1) == 0x00000003
    assert shift(4, 0x80000001, 0, 1) == 0xC0000000
    assert shift(3, 0x12345678, 0, 4) == 0x23456781
    assert shift(4, 0x12345678, 0, 4) == 0x81234567
    assert shift(5, 0x00000001, 0x00000000, 1) == 0x80000000
    assert shift(5, 0xFFFFFFFF, 0x00000000, 31) == 0xFFFFFFFE
    assert shift(5, 0x00000000, 0xFFFFFFFF, 31) == 0x00000001
    assert shift(6, 0xFFFFFFFF, 0xFFFFFFFF, 3) == 0
    assert shift(7, 0xFFFFFFFF, 0xFFFFFFFF, 3) == 0
    # 与按位定义的独立模型逐位对照（每个结果位 = 源位或填充位）
    import random
    rng = random.Random(12345)
    for _ in range(3000):
        a, b, s = rng.getrandbits(32), rng.getrandbits(32), rng.randrange(32)
        bits_a = [(a >> i) & 1 for i in range(32)]
        bits_ab = [(b >> i) & 1 for i in range(32)] + bits_a  # {A,B} 的 64 位
        want = {
            0: [bits_a[i - s] if i - s >= 0 else 0 for i in range(32)],
            1: [bits_a[i + s] if i + s < 32 else 0 for i in range(32)],
            2: [bits_a[i + s] if i + s < 32 else bits_a[31] for i in range(32)],
            3: [bits_a[(i - s) % 32] for i in range(32)],
            4: [bits_a[(i + s) % 32] for i in range(32)],
            5: [bits_ab[i + s] for i in range(32)],
        }
        for op, bits in want.items():
            w = sum(bit << i for i, bit in enumerate(bits))
            assert shift(op, a, b, s) == w, (op, hex(a), hex(b), s)


_selfcheck()
