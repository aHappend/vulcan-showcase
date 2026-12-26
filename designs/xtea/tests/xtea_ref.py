"""XTEA 参考模型（Verifier 照 Needham & Wheeler 1997 的定义自己写，见 spec/architecture.md 第 2 节）。

寄存器摆放（大端，高位在前）：
  KEY_HI = {k[0], k[1]}，KEY_LO = {k[2], k[3]}，DATA_IN / RESULT = {v[0], v[1]}，k[0]、v[0] 在 63:32 位。

载入时用 spec/kat.json（libtomcrypt xtea.c 的 10 组公开向量）自检：每组加密得密文、解密得明文，
另核对 spec 第 2 节的例子和解密初值 0xC6EF3720。自检不过就在 import 时抛异常。
"""
import json
import os

M32 = 0xFFFFFFFF
M64 = (1 << 64) - 1
DELTA = 0x9E3779B9
ROUNDS = 32
DEC_SUM0 = (DELTA * ROUNDS) & M32

KAT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "spec", "kat.json")


def _mix(v):
    """((v << 4) ^ (v >> 5)) + v，32 位回绕。"""
    return ((((v << 4) & M32) ^ (v >> 5)) + v) & M32


def encrypt_words(k, v0, v1):
    s = 0
    for _ in range(ROUNDS):
        v0 = (v0 + (_mix(v1) ^ ((s + k[s & 3]) & M32))) & M32
        s = (s + DELTA) & M32
        v1 = (v1 + (_mix(v0) ^ ((s + k[(s >> 11) & 3]) & M32))) & M32
    return v0, v1


def decrypt_words(k, v0, v1):
    s = DEC_SUM0
    for _ in range(ROUNDS):
        v1 = (v1 - (_mix(v0) ^ ((s + k[(s >> 11) & 3]) & M32))) & M32
        s = (s - DELTA) & M32
        v0 = (v0 - (_mix(v1) ^ ((s + k[s & 3]) & M32))) & M32
    return v0, v1


def key_words(key_hi, key_lo):
    return [(key_hi >> 32) & M32, key_hi & M32, (key_lo >> 32) & M32, key_lo & M32]


def xtea(key_hi, key_lo, data, decrypt):
    """按寄存器值运算：返回 RESULT 的 64 位值。decrypt=0 加密，1 解密。"""
    k = key_words(key_hi, key_lo)
    v0, v1 = (data >> 32) & M32, data & M32
    r0, r1 = (decrypt_words if decrypt else encrypt_words)(k, v0, v1)
    return (r0 << 32) | r1


def encrypt(key_hi, key_lo, data):
    return xtea(key_hi, key_lo, data, 0)


def decrypt(key_hi, key_lo, data):
    return xtea(key_hi, key_lo, data, 1)


def load_kat(path=KAT_PATH):
    """读 spec/kat.json，返回 [{id, key_hi, key_lo, plain, cipher}]（寄存器值），并逐组自检。"""
    with open(path) as f:
        doc = json.load(f)
    out = []
    for v in doc["vectors"]:
        key = bytes.fromhex(v["key"])
        pt = bytes.fromhex(v["plain"])
        ct = bytes.fromhex(v["cipher"])
        assert len(key) == 16 and len(pt) == 8 and len(ct) == 8, f"kat.json 第 {v['id']} 组长度不对"
        kh = int.from_bytes(key[:8], "big")
        kl = int.from_bytes(key[8:], "big")
        p = int.from_bytes(pt, "big")
        c = int.from_bytes(ct, "big")
        got_c = encrypt(kh, kl, p)
        got_p = decrypt(kh, kl, c)
        assert got_c == c, f"参考模型自检失败：KAT{v['id']} 加密得 {got_c:#018x}，向量为 {c:#018x}"
        assert got_p == p, f"参考模型自检失败：KAT{v['id']} 解密得 {got_p:#018x}，向量为 {p:#018x}"
        out.append({"id": int(v["id"]), "key_hi": kh, "key_lo": kl, "plain": p, "cipher": c})
    assert len(out) == 10, f"kat.json 应有 10 组，读到 {len(out)} 组"
    return out


def _self_check():
    assert DEC_SUM0 == 0xC6EF3720, f"解密初值 {DEC_SUM0:#x}，应为 0xC6EF3720"
    # spec 第 2 节的例子
    r = encrypt(0x0001020304050607, 0x08090A0B0C0D0E0F, 0x4142434445464748)
    assert r == 0x497DF3D072612CB5, f"spec 例子加密得 {r:#018x}"
    return load_kat()


KAT = _self_check()
