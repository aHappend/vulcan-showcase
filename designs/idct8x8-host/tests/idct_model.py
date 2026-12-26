"""idct8x8_host 的逐位精确模型（spec/architecture.md §3）和寄存器打包（§2），cocotb 测试和上板向量生成器共用。

只凭 spec/ 写成：整数系数表 A 逐个照 §3 抄录（并在导入时用 §3 的公式核对），行变换 +2^10 >> 11，列变换
+2^20 >> 21（Python 的 >> 对负数就是向负无穷取整），最后饱和到 -256..255。
"""

from __future__ import annotations

import math

# §3 列出的 A[n][k]（以此为准）
A = [
    [23170, 32138, 30274, 27246, 23170, 18205, 12540, 6393],
    [23170, 27246, 12540, -6393, -23170, -32138, -30274, -18205],
    [23170, 18205, -12540, -32138, -23170, 6393, 30274, 27246],
    [23170, 6393, -30274, -18205, 23170, 27246, -12540, -32138],
    [23170, -6393, -30274, 18205, 23170, -27246, -12540, 32138],
    [23170, -18205, -12540, 32138, -23170, -6393, 30274, -27246],
    [23170, -27246, 12540, 6393, -23170, 32138, -30274, 18205],
    [23170, -32138, 30274, -27246, 23170, -18205, 12540, -6393],
]


def _check_table():
    for n in range(8):
        for k in range(8):
            c = math.sqrt(0.5) if k == 0 else 1.0
            v = round(65536 * c * math.cos((2 * n + 1) * k * math.pi / 16) / 2)
            assert v == A[n][k], f"A[{n}][{k}] = {A[n][k]}, §3 的公式给 {v}"
            assert A[7 - n][k] == (-1) ** k * A[n][k]


_check_table()

ID_VALUE = 0x4944_4354_3838_0001
COEF = 0          # COEF0..15: 0..15
RES = 16          # RES0..15: 16..31
BLOCK_COUNT = 32
START_COUNT = 33
IGNORED_COUNT = 34
STATUS = 35
ID = 36


def model(F):
    """§3：F[v][u]（-2048..2047 的整数）-> f[y][x]（-256..255），逐位精确。"""
    G = [[(sum(A[x][u] * F[v][u] for u in range(8)) + (1 << 10)) >> 11 for x in range(8)] for v in range(8)]
    P = [[(sum(A[y][v] * G[v][x] for v in range(8)) + (1 << 20)) >> 21 for x in range(8)] for y in range(8)]
    return [[min(255, max(-256, p)) for p in r] for r in P]


def s12(v: int) -> int:
    v &= 0xFFF
    return v - 0x1000 if v & 0x800 else v


def s16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def pack_words(vals64, hi4=None):
    """64 个值（行优先）-> 16 个 64 位字，第 k 个在字 k//4 的 [16(k%4)+15 : 16(k%4)]，每槽写 16 位补码。
    hi4：可选，每槽的高 4 位换成这里给的值（FUNC_ANY：高 4 位任意，只有低 12 位有意义）。"""
    words = []
    for w in range(16):
        x = 0
        for j in range(4):
            k = 4 * w + j
            slot = vals64[k] & 0xFFFF
            if hi4 is not None:
                slot = (slot & 0x0FFF) | ((hi4[k] & 0xF) << 12)
            x |= slot << (16 * j)
        words.append(x)
    return words


def flat(B):
    return [B[r][c] for r in range(8) for c in range(8)]


def coef_words(F, hi4=None):
    return pack_words(flat(F), hi4)


def res_words(f):
    """结果块 f[y][x] 的 16 个 RES 字：9 位有符号数符号扩展到 16 位。"""
    return pack_words(flat(f))


def unpack_res(words):
    """16 个 RES 字 -> 8x8 的有符号值（每槽按 16 位补码解读）。"""
    v = [s16(words[k // 4] >> (16 * (k % 4))) for k in range(64)]
    return [v[8 * y:8 * y + 8] for y in range(8)]


def coef_readback(word):
    """§2：COEF 读出时每个槽是存下的低 12 位符号扩展到 16 位。"""
    x = 0
    for j in range(4):
        x |= (s12(word >> (16 * j)) & 0xFFFF) << (16 * j)
    return x


def special_blocks():
    """SPECIAL 的 13 个特殊块：(名字, F)。全 0；(0,0) 或 (7,7) 单独取 -2048、-1024、-1、1、1023、2047。"""
    out = [("zero", [[0] * 8 for _ in range(8)])]
    for pos, (v, u) in (("dc", (0, 0)), ("hf", (7, 7))):
        for val in (-2048, -1024, -1, 1, 1023, 2047):
            F = [[0] * 8 for _ in range(8)]
            F[v][u] = val
            out.append((f"{pos}_{'n' if val < 0 else 'p'}{abs(val)}", F))
    return out
