"""AES-128 参考（Python cryptography 库，OpenSSL 后端）和 FIPS-197 的标准常数。

不依赖 cocotb：cocotb 测试（aes_bench.py）和板测向量生成程序（gen_board_vectors.py）共用。
字节顺序按合同（大端）：128 位量 = {寄存器0[63:0], 寄存器1[63:0]}，第 0 字节在寄存器0 的 bit 63:56。
本文件里 128 位量都是 Python int，int.to_bytes(16, "big") 即标准里的字节序列。
"""
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

M64 = (1 << 64) - 1
M128 = (1 << 128) - 1


def aes128(key: int, pt: int) -> int:
    """AES-128 ECB 加密一块（cryptography 库），输入输出都是 128 位 int（大端字节）。"""
    enc = Cipher(algorithms.AES(key.to_bytes(16, "big")), modes.ECB()).encryptor()
    return int.from_bytes(enc.update(pt.to_bytes(16, "big")) + enc.finalize(), "big")


def split(x: int):
    """128 位量 -> (寄存器0, 寄存器1)。"""
    return (x >> 64) & M64, x & M64


def join(r0: int, r1: int) -> int:
    return ((r0 & M64) << 64) | (r1 & M64)


# FIPS-197（2001 年版，2023 年更新版附录相同）的标准文本常数，逐字抄自标准：
#   附录 B（Cipher Example）：Input 32 43 f6 a8 88 5a 30 8d 31 31 98 a2 e0 37 07 34，
#     Cipher Key 2b 7e 15 16 28 ae d2 a6 ab f7 15 88 09 cf 4f 3c，Output 39 25 84 1d 02 dc 09 fb dc 11 85 97 19 6a 0b 32
#   附录 C.1（AES-128 (Nk=4, Nr=10)）：PLAINTEXT 00112233445566778899aabbccddeeff，
#     KEY 000102030405060708090a0b0c0d0e0f，OUTPUT 69c4e0d86a7b0430d8cdb78070b4c55a
FIPS = [
    ("B", 0x2B7E151628AED2A6ABF7158809CF4F3C, 0x3243F6A8885A308D313198A2E0370734,
     0x3925841D02DC09FBDC118597196A0B32),
    ("C.1", 0x000102030405060708090A0B0C0D0E0F, 0x00112233445566778899AABBCCDDEEFF,
     0x69C4E0D86A7B0430D8CDB78070B4C55A),
]

# 合同给出的 C.1 寄存器值（字节顺序的约定本身），也逐一核对
C1_REGS = dict(KEY0=0x0001020304050607, KEY1=0x08090A0B0C0D0E0F, PT0=0x0011223344556677,
               PT1=0x8899AABBCCDDEEFF, CT0=0x69C4E0D86A7B0430, CT1=0xD8CDB78070B4C55A)


def _selfcheck():
    for name, k, p, c in FIPS:
        got = aes128(k, p)
        assert got == c, f"cryptography 对 FIPS-197 附录 {name} 算出 {got:032x}，标准文本是 {c:032x}"
    _, k, p, c = FIPS[1]
    assert split(k) == (C1_REGS["KEY0"], C1_REGS["KEY1"])
    assert split(p) == (C1_REGS["PT0"], C1_REGS["PT1"])
    assert split(c) == (C1_REGS["CT0"], C1_REGS["CT1"])
    # 反向对照：字节顺序弄错（整块字节反转、两半互换）得到的密文都与标准不同，测试分得出字节顺序
    for name, k, p, c in FIPS:
        rev = lambda x: int.from_bytes(x.to_bytes(16, "big")[::-1], "big")
        swp = lambda x: join(x & M64, x >> 64)
        for f in (rev, swp):
            assert aes128(f(k), f(p)) != c and f(aes128(f(k), f(p))) != c


_selfcheck()
