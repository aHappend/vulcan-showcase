"""secded64 的 Python 参考模型（Verifier 独立编写，依据合同与 spec/architecture.md 第 2、3、4 节）。

码表：(72,64) 系统码扩展汉明码。
- 汉明位置 1..71；c_j (j=0..6) 在位置 2^j；数据位 d_i 依次占其余位置 3,5,6,7,9,...,71。
- c_j = 汉明位置第 j 位为 1 的数据位的异或；c7 = d0..d63 与 c0..c6 的异或（整个码字偶校验）。
- check[j] = c_j (j=0..6)，check[7] = c7；码字 cw[63:0] = data，cw[71:64] = check。

解码：status 0 无错 / 1 纠正 1 位 / 2 检出 2 位错；pos 为码字下标 0..71，无效时 0x7F。

本模块导入时运行自检（已知答案 data=0x1 -> 0x83 等，以及与两种独立写法的比对）。
命令行运行 `python3 secded_ref.py` 做更大规模的自检。
"""

import random

MASK64 = (1 << 64) - 1
POS_NONE = 0x7F
ST_OK, ST_CORR, ST_DBL = 0, 1, 2

# 数据位 i 的汉明位置
DATA_POS = [p for p in range(1, 72) if p & (p - 1)]
assert len(DATA_POS) == 64 and DATA_POS[0] == 3 and DATA_POS[1] == 5 and DATA_POS[63] == 71
# 汉明位置 -> 数据下标
POS_TO_DATA = {p: i for i, p in enumerate(DATA_POS)}
# c_j 覆盖的数据位掩码
COVER = [sum(1 << i for i, p in enumerate(DATA_POS) if (p >> j) & 1) for j in range(7)]


def _par(x: int) -> int:
    return bin(x).count("1") & 1


def check(data: int) -> int:
    """64 位数据 -> 8 位校验字节。"""
    data &= MASK64
    c = 0
    for j in range(7):
        c |= _par(data & COVER[j]) << j
    c |= (_par(data) ^ _par(c)) << 7
    return c


def codeword(data: int) -> int:
    """72 位码字 {check, data}。"""
    data &= MASK64
    return (check(data) << 64) | data


def decode(cw: int):
    """72 位码字 -> (out[63:0], pos[6:0], status[1:0])，按 spec 第 3 节的表。"""
    r = cw & ((1 << 72) - 1)
    data = r & MASK64
    chk = r >> 64
    s = 0
    for j in range(7):
        s |= (((chk >> j) & 1) ^ _par(data & COVER[j])) << j
    p = _par(r)
    if s == 0 and p == 0:
        return data, POS_NONE, ST_OK
    if p == 0:  # s != 0
        return data, POS_NONE, ST_DBL
    # p == 1
    if s == 0:
        return data, 71, ST_CORR
    if s & (s - 1) == 0:  # 2^j
        return data, 64 + s.bit_length() - 1, ST_CORR
    if s in POS_TO_DATA:
        i = POS_TO_DATA[s]
        return data ^ (1 << i), i, ST_CORR
    return data, POS_NONE, ST_DBL  # s >= 72：只有 >=3 位错才会出现


def dec_info(cw: int) -> int:
    """DEC_INFO 寄存器的值：[6:0] pos，[7] 0，[9:8] status，其余 0。"""
    _, pos, st = decode(cw)
    return pos | (st << 8)


# ---------------------------------------------------------------- 寄存器级模型
ID_VALUE = 0x5345434445443634  # "SECDED64"
A_ID, A_WR_COUNT, A_SUMMARY = 0, 1, 2
A_ENC_DATA, A_ENC_CHECK = 4, 5
NSLOT = 3


def a_dec_data(k):
    return 8 + 4 * k


def a_dec_check(k):
    return 9 + 4 * k


def a_dec_out(k):
    return 10 + 4 * k


def a_dec_info(k):
    return 11 + 4 * k


class RoleModel:
    """spec 第 4 节寄存器映射的模型：每次读返回的值只由寄存器当前内容决定。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.enc = 0
        self.dd = [0] * NSLOT
        self.dc = [0] * NSLOT
        self.wr_count = 0

    def write(self, addr: int, val: int):
        self.wr_count = (self.wr_count + 1) & MASK64
        val &= MASK64
        if addr == A_ENC_DATA:
            self.enc = val
        elif 8 <= addr < 8 + 4 * NSLOT:
            k, off = divmod(addr - 8, 4)
            if off == 0:
                self.dd[k] = val
            elif off == 1:
                self.dc[k] = val & 0xFF

    def cw(self, k: int) -> int:
        return (self.dc[k] << 64) | self.dd[k]

    def read(self, addr: int) -> int:
        if addr == A_ID:
            return ID_VALUE
        if addr == A_WR_COUNT:
            return self.wr_count
        if addr == A_SUMMARY:
            v = 0
            for k in range(NSLOT):
                v |= decode(self.cw(k))[2] << (2 * k)
            return v
        if addr == A_ENC_DATA:
            return self.enc
        if addr == A_ENC_CHECK:
            return check(self.enc)
        if 8 <= addr < 8 + 4 * NSLOT:
            k, off = divmod(addr - 8, 4)
            if off == 0:
                return self.dd[k]
            if off == 1:
                return self.dc[k]
            if off == 2:
                return decode(self.cw(k))[0]
            return dec_info(self.cw(k))
        return 0


RESET_VALUES = {a: RoleModel().read(a) for a in range(24)}

# ---------------------------------------------------------------- 自检
def _check_alt(data: int) -> int:
    """另一种写法：把置 1 的数据位的汉明位置全部异或，得到 c0..c6；c7 由全码字的 1 的个数定。"""
    acc = 0
    ones = 0
    for i in range(64):
        if (data >> i) & 1:
            acc ^= DATA_POS[i]
            ones += 1
    ones += bin(acc).count("1")
    return acc | ((ones & 1) << 7)


def _is_codeword(cw: int) -> bool:
    return check(cw & MASK64) == (cw >> 64)


def _decode_bruteforce(cw: int):
    """按最小距离判定（与伴随式无关）：合法码字 -> 无错；有唯一一个单比特翻转得到合法码字 -> 纠正它；否则检出 2 位错。"""
    data = cw & MASK64
    if _is_codeword(cw):
        return data, POS_NONE, ST_OK
    hits = [b for b in range(72) if _is_codeword(cw ^ (1 << b))]
    if len(hits) == 1:
        b = hits[0]
        return (cw ^ (1 << b)) & MASK64, b, ST_CORR
    assert not hits, f"码距不足：{cw:#x} 有多个单比特邻居 {hits}"
    return data, POS_NONE, ST_DBL


def selftest(n_random: int = 200, n_exhaustive_words: int = 1, seed: int = 1):
    # 已知答案（合同与 spec 第 2 节）
    assert check(0x1) == 0x83, f"check(0x1) = {check(1):#x}, 应为 0x83"
    assert codeword(0x1) == 0x83_0000000000000001
    assert check(0) == 0x00
    assert check(MASK64) == 0xFF, f"check(全1) = {check(MASK64):#x}, 应为 0xFF"
    assert decode(codeword(1) ^ 1) == (1, 0, ST_CORR), "翻转数据位 0 应报位号 0"
    assert decode(codeword(1)) == (1, POS_NONE, ST_OK)
    rng = random.Random(seed)
    words = [0, MASK64, 1] + [rng.getrandbits(64) for _ in range(n_random)]
    for d in words:
        c = check(d)
        assert c == _check_alt(d), f"两种编码写法不一致 d={d:#x}"
        cw = (c << 64) | d
        assert bin(cw).count("1") % 2 == 0
        assert decode(cw) == (d, POS_NONE, ST_OK)
    for d in words[: 3 + n_exhaustive_words]:
        cw = codeword(d)
        for b in range(72):
            e = cw ^ (1 << b)
            got = decode(e)
            assert got == (d, b, ST_CORR), f"单比特 {b}: {got}"
            assert got == _decode_bruteforce(e)
        for b1 in range(72):
            for b2 in range(b1 + 1, 72):
                e = cw ^ (1 << b1) ^ (1 << b2)
                got = decode(e)
                assert got == (e & MASK64, POS_NONE, ST_DBL), f"双比特 {b1},{b2}: {got}"
    # 随机码字：与暴力解码对照
    for _ in range(n_random):
        d = rng.getrandbits(64)
        cw = codeword(d)
        k = rng.randrange(3)
        for b in rng.sample(range(72), k):
            cw ^= 1 << b
        assert decode(cw) == _decode_bruteforce(cw), f"cw={cw:#x}"
    assert RESET_VALUES[A_ID] == ID_VALUE
    assert RESET_VALUES[A_ENC_CHECK] == 0 and RESET_VALUES[a_dec_info(0)] == 0x7F
    assert RESET_VALUES[A_SUMMARY] == 0 and RESET_VALUES[a_dec_out(2)] == 0


selftest(n_random=50, n_exhaustive_words=0)

if __name__ == "__main__":
    selftest(n_random=5000, n_exhaustive_words=3)
    print("secded_ref selftest ok")
