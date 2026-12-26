"""AES-128 / AES-256 block cipher from FIPS 197 (S-box from the GF(2^8) inverse and the affine map, KeyExpansion,
Cipher and InvCipher), with the ECB and CTR modes of NIST SP 800-38A. Bytes in, bytes out."""

from __future__ import annotations


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x11B) if a & 0x80 else a << 1


def _mul(a: int, b: int) -> int:
    """Product in GF(2^8) modulo m(x) = x^8 + x^4 + x^3 + x + 1."""
    p = 0
    while b:
        if b & 1:
            p ^= a
        a, b = _xtime(a), b >> 1
    return p


def _sbox() -> list[int]:
    box = []
    for x in range(256):
        inv = next((y for y in range(1, 256) if _mul(x, y) == 1), 0)
        b = inv
        for k in (1, 2, 3, 4):
            b ^= ((inv << k) | (inv >> (8 - k))) & 0xFF
        box.append(b ^ 0x63)
    return box


SBOX = _sbox()
INV_SBOX = [0] * 256
for _i, _v in enumerate(SBOX):
    INV_SBOX[_v] = _i
assert SBOX[0x00] == 0x63 and SBOX[0x53] == 0xED  # FIPS 197 Figure 7


def key_expansion(key: bytes) -> list[list[int]]:
    """The Nr + 1 round keys (16 bytes each) of a 16- or 32-byte key."""
    nk = len(key) // 4
    if nk not in (4, 8):
        raise ValueError("AES-128 or AES-256 key expected")
    nr = nk + 6
    w = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    rcon = 1
    for i in range(nk, 4 * (nr + 1)):
        t = list(w[i - 1])
        if i % nk == 0:
            t = [SBOX[b] for b in t[1:] + t[:1]]
            t[0] ^= rcon
            rcon = _xtime(rcon) & 0xFF
        elif nk == 8 and i % nk == 4:
            t = [SBOX[b] for b in t]
        w.append([a ^ b for a, b in zip(w[i - nk], t)])
    return [sum(w[4 * r:4 * r + 4], []) for r in range(nr + 1)]


_MUL = {k: [_mul(k, x) for x in range(256)] for k in (1, 2, 3, 9, 11, 13, 14)}


def _mix(s: list[int], m: tuple[int, int, int, int]) -> list[int]:
    """(Inv)MixColumns: column c times the circulant matrix whose first row is m."""
    t0, t1, t2, t3 = (_MUL[k] for k in m)
    out = []
    for c in range(4):
        a0, a1, a2, a3 = s[4 * c:4 * c + 4]
        out += [t0[a0] ^ t1[a1] ^ t2[a2] ^ t3[a3], t0[a1] ^ t1[a2] ^ t2[a3] ^ t3[a0],
                t0[a2] ^ t1[a3] ^ t2[a0] ^ t3[a1], t0[a3] ^ t1[a0] ^ t2[a1] ^ t3[a2]]
    return out


def encrypt_block(rk: list[list[int]], block: bytes) -> bytes:
    """FIPS 197 Cipher; state byte 4c + r is row r of column c."""
    s = [a ^ b for a, b in zip(block, rk[0])]
    nr = len(rk) - 1
    for rnd in range(1, nr + 1):
        s = [SBOX[s[4 * ((c + r) % 4) + r]] for c in range(4) for r in range(4)]  # SubBytes, ShiftRows
        if rnd != nr:
            s = _mix(s, (2, 3, 1, 1))
        s = [a ^ b for a, b in zip(s, rk[rnd])]
    return bytes(s)


def decrypt_block(rk: list[list[int]], block: bytes) -> bytes:
    """FIPS 197 InvCipher."""
    nr = len(rk) - 1
    s = [a ^ b for a, b in zip(block, rk[nr])]
    for rnd in range(nr - 1, -1, -1):
        s = [INV_SBOX[s[4 * ((c - r) % 4) + r]] for c in range(4) for r in range(4)]  # InvShiftRows, InvSubBytes
        s = [a ^ b for a, b in zip(s, rk[rnd])]
        if rnd != 0:
            s = _mix(s, (14, 11, 13, 9))
    return bytes(s)


class Aes:
    """One key: ECB blocks and CTR keystream blocks (counter as a 128-bit integer, the block its big-endian bytes)."""

    def __init__(self, key: bytes) -> None:
        self.rk = key_expansion(key)

    def encrypt(self, block: bytes) -> bytes:
        return encrypt_block(self.rk, block)

    def decrypt(self, block: bytes) -> bytes:
        return decrypt_block(self.rk, block)

    def keystream(self, counter: int) -> bytes:
        return self.encrypt((counter & ((1 << 128) - 1)).to_bytes(16, "big"))


def ctr_add(counter: int, n: int, inc_bits: int) -> int:
    """SP 800-38A counter + n with the increment over the low inc_bits bits (128: whole block; 32: GCM's inc32)."""
    mask = (1 << inc_bits) - 1
    return ((counter & ~mask) | ((counter + n) & mask)) & ((1 << 128) - 1)


def ctr(key: bytes, counter: int, data: bytes, inc_bits: int = 128) -> bytes:
    aes = Aes(key)
    out = bytearray()
    for i in range(0, len(data), 16):
        ks = aes.keystream(ctr_add(counter, i // 16, inc_bits))
        out += bytes(a ^ b for a, b in zip(data[i:i + 16], ks))
    return bytes(out)


# Published known answers: (name, key, mode, counter, input, output); mode 0 ECB encrypt, 1 ECB decrypt, 2 CTR.
KATS = [
    ("FIPS 197 B", "2b7e151628aed2a6abf7158809cf4f3c", 0, 0,
     "3243f6a8885a308d313198a2e0370734", "3925841d02dc09fbdc118597196a0b32"),
    ("FIPS 197 C.1 encrypt", "000102030405060708090a0b0c0d0e0f", 0, 0,
     "00112233445566778899aabbccddeeff", "69c4e0d86a7b0430d8cdb78070b4c55a"),
    ("FIPS 197 C.1 decrypt", "000102030405060708090a0b0c0d0e0f", 1, 0,
     "69c4e0d86a7b0430d8cdb78070b4c55a", "00112233445566778899aabbccddeeff"),
    ("FIPS 197 C.3 encrypt", "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f", 0, 0,
     "00112233445566778899aabbccddeeff", "8ea2b7ca516745bfeafc49904b496089"),
    ("FIPS 197 C.3 decrypt", "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f", 1, 0,
     "8ea2b7ca516745bfeafc49904b496089", "00112233445566778899aabbccddeeff"),
    ("SP 800-38A F.1.1 ECB-AES128", "2b7e151628aed2a6abf7158809cf4f3c", 0, 0,
     "6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e5130c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710",
     "3ad77bb40d7a3660a89ecaf32466ef97f5d3d58503b9699de785895a96fdbaaf43b1cd7f598ece23881b00e3ed0306887b0c785e27e8ad3f8223207104725dd4"),
    ("SP 800-38A F.1.2 ECB-AES128 decrypt", "2b7e151628aed2a6abf7158809cf4f3c", 1, 0,
     "3ad77bb40d7a3660a89ecaf32466ef97f5d3d58503b9699de785895a96fdbaaf43b1cd7f598ece23881b00e3ed0306887b0c785e27e8ad3f8223207104725dd4",
     "6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e5130c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710"),
    ("SP 800-38A F.1.5 ECB-AES256", "603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4", 0, 0,
     "6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e5130c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710",
     "f3eed1bdb5d2a03c064b5a7e3db181f8591ccb10d410ed26dc5ba74a31362870b6ed21b99ca6f4f9f153e7b1beafed1d23304b7a39f9f3ff067d8d8f9e24ecc7"),
    ("SP 800-38A F.5.1 CTR-AES128", "2b7e151628aed2a6abf7158809cf4f3c", 2, 0xf0f1f2f3f4f5f6f7f8f9fafbfcfdfeff,
     "6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e5130c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710",
     "874d6191b620e3261bef6864990db6ce9806f66b7970fdff8617187bb9fffdff5ae4df3edbd5d35e5b4f09020db03eab1e031dda2fbe03d1792170a0f3009cee"),
    ("SP 800-38A F.5.5 CTR-AES256", "603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4", 2,
     0xf0f1f2f3f4f5f6f7f8f9fafbfcfdfeff,
     "6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e5130c81c46a35ce411e5fbc1191a0a52eff69f2445df4f9b17ad2b417be66c3710",
     "601ec313775789a5b7a7f504bbf3d228f443e3ca4d62b59aca84e990cacaf5c52b0930daa23de94ce87017ba2d84988ddfc9c58db67aada613c2dd08457941a6"),
]
