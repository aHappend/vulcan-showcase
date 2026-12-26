"""MurmurHash3_x86_32 的 Python 参考模型。

逐行照原作者 Austin Appleby 的 MurmurHash3.cpp 写（公有领域）：
https://raw.githubusercontent.com/aappleby/smhasher/master/src/MurmurHash3.cpp
（web/30f121ed155ebf336af398aabb7d8d157afdfafc8d981e7b48d2a1ceb4b63e4e.txt，第 34-37、68-77、94-146 行）。
自检用 SMHasher 的 VerificationTest（src/KeysetTest.cpp，web/3cf9522f...txt 第 13-60 行）
和 src/main.cpp 第 78 行公布的校验值 0xB0F57EE3（web/3a5600ee...txt）。

全部按 32 位无符号回绕（C 的 uint32_t）。
"""

MASK32 = 0xFFFFFFFF


def rotl32(x, r):
    # inline uint32_t rotl32 ( uint32_t x, int8_t r ) { return (x << r) | (x >> (32 - r)); }
    x &= MASK32
    return ((x << r) | (x >> (32 - r))) & MASK32


def getblock32(data, i):
    # return p[i]; —— x86 小端读法：字节 4i..4i+3，第 4i 个字节是最低位
    return (data[4 * i]
            | (data[4 * i + 1] << 8)
            | (data[4 * i + 2] << 16)
            | (data[4 * i + 3] << 24))


def fmix32(h):
    h &= MASK32
    h ^= h >> 16
    h = (h * 0x85EBCA6B) & MASK32
    h ^= h >> 13
    h = (h * 0xC2B2AE35) & MASK32
    h ^= h >> 16
    return h


def murmur3_x86_32(key, seed):
    """MurmurHash3_x86_32(key, len(key), seed) 的输出（uint32）。key 是 bytes。"""
    data = bytes(key)
    length = len(data)
    nblocks = length // 4

    h1 = seed & MASK32

    c1 = 0xCC9E2D51
    c2 = 0x1B873593

    # ---------- body
    for i in range(nblocks):
        k1 = getblock32(data, i)

        k1 = (k1 * c1) & MASK32
        k1 = rotl32(k1, 15)
        k1 = (k1 * c2) & MASK32

        h1 ^= k1
        h1 = rotl32(h1, 13)
        h1 = (h1 * 5 + 0xE6546B64) & MASK32

    # ---------- tail
    tail = nblocks * 4
    k1 = 0
    rem = length & 3
    # switch(len & 3) 的穿透：case 3 -> case 2 -> case 1
    if rem >= 3:
        k1 ^= data[tail + 2] << 16
    if rem >= 2:
        k1 ^= data[tail + 1] << 8
    if rem >= 1:
        k1 ^= data[tail + 0]
        k1 = (k1 * c1) & MASK32
        k1 = rotl32(k1, 15)
        k1 = (k1 * c2) & MASK32
        h1 ^= k1

    # ---------- finalization
    h1 ^= length  # C: h1 ^= len（int，0..4096 时就是它的值）
    h1 = fmix32(h1)
    return h1


def verification_keys():
    """VerificationTest 的 256 个键和种子：第 i 个键是 {0,1,...,i-1}，种子 256-i。"""
    return [(bytes(range(i)), 256 - i) for i in range(256)]


def verification_value(hash_fn=murmur3_x86_32):
    """SMHasher VerificationTest：返回 final 前 4 字节的小端值。"""
    hashes = bytearray()
    for key, seed in verification_keys():
        hashes += hash_fn(key, seed).to_bytes(4, "little")
    return hash_fn(bytes(hashes), 0)


KAT_VALUE = 0xB0F57EE3      # src/main.cpp:78，Murmur3A
TEST_VALUE = 0xBA6BD213     # "test"，种子 0（合同里的装法例子）


def selfcheck():
    """参考模型的自检；不对就抛异常，生成器和测试在用模型之前先调它。"""
    v = verification_value()
    assert v == KAT_VALUE, f"参考模型 VerificationTest 得 {v:#010x}，应为 {KAT_VALUE:#010x}"
    t = murmur3_x86_32(b"test", 0)
    assert t == TEST_VALUE, f'参考模型 "test"/种子 0 得 {t:#010x}，应为 {TEST_VALUE:#010x}'
    z = murmur3_x86_32(b"", 0)
    assert z == 0, f"参考模型 长度 0、种子 0 得 {z:#010x}，应为 0"
    return v, t


def pack_words(data, nwords=None, pad=None):
    """按用户选定的小端装法把字节装成 64 位数据字：第 k 个字节在 DATA[k/8] 的 [8*(k%8)+7:8*(k%8)]。

    pad：最后一个字里第 len 个字节以后的字节（bytes，或 None 表示 0）。
    """
    n = (len(data) + 7) // 8 if nwords is None else nwords
    buf = bytearray(n * 8)
    buf[:len(data)] = data
    if pad is not None:
        fill = n * 8 - len(data)
        buf[len(data):] = bytes(pad[:fill]).ljust(fill, b"\0")
    return [int.from_bytes(buf[8 * j:8 * j + 8], "little") for j in range(n)]


if __name__ == "__main__":
    v, t = selfcheck()
    print(f"VerificationTest = {v:#010x}（应为 0xb0f57ee3）")
    print(f'"test"/seed 0 = {t:#010x}（应为 0xba6bd213）')
