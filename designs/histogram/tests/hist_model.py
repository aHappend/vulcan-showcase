"""histogram 的 Python 参考模型（spec/architecture.md 第 3、5 节）。

所有仿真测试（tests/test_*.py）和板测向量生成程序（tests/gen_board_vectors.py）的期望值都来自这里。
寄存器级：write(index, data) / read(index) 按寄存器表处理，未映射和只读寄存器的写被忽略，未映射的读为 0。
另有几种样本字节分布的生成函数（均匀、单桶、偏斜、并列），测试和板测共用。
"""

import random

# 寄存器索引（spec 第 3 节）
REG_ID = 0x00000
REG_SAMPLE = 0x00001
REG_CLEAR = 0x00002
REG_TOTAL = 0x00003
REG_MAX_BIN = 0x00004
REG_STAT_WRITES = 0x00005
REG_STAT_CLEARS = 0x00006
REG_STAT_LAST = 0x00007
BIN_BASE = 0x00100
ADDR_MASK = (1 << 18) - 1
M64 = (1 << 64) - 1

READ_LATENCY = 24  # R-6


def id_value(count_w):
    """ID = {32'h4849_5354, 16'h0001, 16'(COUNT_W)}。"""
    return (0x48495354 << 32) | (0x0001 << 16) | (count_w & 0xFFFF)


def reg_name(addr):
    names = {REG_ID: "ID", REG_SAMPLE: "SAMPLE", REG_CLEAR: "CLEAR", REG_TOTAL: "TOTAL",
             REG_MAX_BIN: "MAX_BIN", REG_STAT_WRITES: "STAT_WRITES", REG_STAT_CLEARS: "STAT_CLEARS",
             REG_STAT_LAST: "STAT_LAST"}
    if addr in names:
        return names[addr]
    if BIN_BASE <= addr < BIN_BASE + 256:
        return f"BIN[{addr - BIN_BASE:#04x}]"
    return f"unmapped[{addr:#07x}]"


class HistModel:
    def __init__(self, count_w=32):
        assert 8 <= count_w <= 32
        self.count_w = count_w
        self.sat = (1 << count_w) - 1
        self.bytes_written = 0  # 测试统计用：模型收到的样本字节数（不随清零归零）
        self.reset()

    # ---- 状态操作 ----
    def reset(self):
        self.bins = [0] * 256
        self.total = 0
        self.stat_writes = 0
        self.stat_clears = 0
        self.stat_last = 0

    def sample(self, w):
        w &= M64
        for j in range(8):
            b = (w >> (8 * j)) & 0xFF
            self.bins[b] = min(self.bins[b] + 1, self.sat)
        self.total = (self.total + 8) & M64
        self.stat_writes = (self.stat_writes + 1) & M64
        self.stat_last = w
        self.bytes_written += 8

    def clear(self):
        self.bins = [0] * 256
        self.total = 0
        self.stat_clears = (self.stat_clears + 1) & M64

    def max_bin(self):
        m = max(self.bins)
        return self.bins.index(m)  # 最小的那个；全 0 时为 0

    # ---- 寄存器级 ----
    def write(self, addr, data):
        addr &= ADDR_MASK
        if addr == REG_SAMPLE:
            self.sample(data)
        elif addr == REG_CLEAR:
            self.clear()
        # 其他索引（只读、未映射）：忽略

    def read(self, addr):
        addr &= ADDR_MASK
        if addr == REG_ID:
            return id_value(self.count_w)
        if addr == REG_TOTAL:
            return self.total
        if addr == REG_MAX_BIN:
            return self.max_bin()
        if addr == REG_STAT_WRITES:
            return self.stat_writes
        if addr == REG_STAT_CLEARS:
            return self.stat_clears
        if addr == REG_STAT_LAST:
            return self.stat_last
        if BIN_BASE <= addr < BIN_BASE + 256:
            return self.bins[addr - BIN_BASE]
        return 0  # SAMPLE、CLEAR、未映射


# ---- 样本分布（字节序列 -> 64 位字）----

def pack_words(byte_list):
    assert len(byte_list) % 8 == 0
    words = []
    for i in range(0, len(byte_list), 8):
        w = 0
        for j in range(8):
            w |= (byte_list[i + j] & 0xFF) << (8 * j)
        words.append(w)
    return words


def splat(b):
    """8 个字节全是 b 的样本字。"""
    return (b & 0xFF) * 0x0101010101010101


def uniform_words(rng, n):
    return [rng.getrandbits(64) for _ in range(n)]


def single_bin_words(n, b):
    return [splat(b)] * n


def skewed_bytes(rng, nbytes, s=1.1, perm=None):
    """Zipf 型偏斜分布：随机排列的第 r 个字节值权重 1/(r+1)^s。"""
    if perm is None:
        perm = list(range(256))
        rng.shuffle(perm)
    weights = [1.0 / (r + 1) ** s for r in range(256)]
    return rng.choices(perm, weights=weights, k=nbytes)


def skewed_words(rng, n, s=1.1, perm=None):
    return pack_words(skewed_bytes(rng, 8 * n, s, perm))


def skewed_high_words(rng, n, mean=12.0):
    """偏向大字节值的几何型分布：255 - floor(Exp(mean))，截到 0。"""
    bs = [max(0, 255 - int(rng.expovariate(1.0 / mean))) for _ in range(8 * n)]
    return pack_words(bs)


def tie_words(rng, n, tie_bins, peak=None):
    """n 个字，tie_bins 里每个桶恰好 peak 次（并列最大），其余字节落在别的桶，每桶 < peak。

    peak 默认取能放下的较大值；返回打乱后的字序列。
    """
    nbytes = 8 * n
    others = [b for b in range(256) if b not in tie_bins]
    if peak is None:
        # 让并列桶明显高于背景：背景平均约 rest/len(others)
        peak = max(2, nbytes // (len(tie_bins) + len(others) // 4))
    rest = nbytes - peak * len(tie_bins)
    assert rest >= 0
    cap = peak - 1
    assert cap * len(others) >= rest, "背景放不下"
    counts = {b: 0 for b in others}
    bs = []
    while len(bs) < rest:
        b = rng.choice(others)
        if counts[b] < cap:
            counts[b] += 1
            bs.append(b)
    for t in tie_bins:
        bs.extend([t] * peak)
    rng.shuffle(bs)
    return pack_words(bs), peak


def all_bins_equal_words(rng, rounds):
    """每一轮 32 个字恰好覆盖 0..255 各一次（顺序打乱）：结束时 256 个桶都等于 rounds。"""
    words = []
    for _ in range(rounds):
        vals = list(range(256))
        rng.shuffle(vals)
        words.extend(pack_words(vals))
    return words


def directed_words():
    """定向样本字：0x00/0xFF、8 字节全同、8 字节全异、每个字节通道走一遍。"""
    ws = [0x0000000000000000, M64, 0x0706050403020100, 0xF8F9FAFBFCFDFEFF,
          0x4141414141414141, 0x00FF00FF00FF00FF, 0xFF00FF00FF00FF00, 0x8040201008040201,
          0x7F7F7F7F80808080, 0x0123456789ABCDEF, 0xFEDCBA9876543210, 0x0000000000000001,
          0x8000000000000000, 0x00000000000000FF, 0xFF00000000000000]
    for j in range(8):  # 字节通道 j 放 0xAB，其他通道 0x00
        ws.append(0xAB << (8 * j))
    for j in range(8):  # 字节通道 j 放 0x00，其他通道 0xFF
        ws.append(M64 ^ (0xFF << (8 * j)))
    return ws


def self_check():
    """模型自检（生成程序和测试开始时调用）。"""
    m = HistModel(32)
    assert m.read(REG_ID) == 0x4849535400010020
    assert m.max_bin() == 0
    m.sample(0x0706050403020100)
    assert [m.bins[i] for i in range(8)] == [1] * 8 and m.total == 8 and m.max_bin() == 0
    m.sample(splat(5))
    assert m.bins[5] == 9 and m.max_bin() == 5 and m.total == 16
    m.write(0x10001, 123)  # 别名：不算 SAMPLE
    m.write(REG_TOTAL, 0)
    assert m.total == 16 and m.read(0x10003) == 0 and m.read(REG_SAMPLE) == 0
    m.write(REG_CLEAR, 0)
    assert m.total == 0 and m.max_bin() == 0 and m.stat_clears == 1 and m.stat_writes == 2
    s = HistModel(8)
    assert s.read(REG_ID) == 0x4849535400010008
    for _ in range(31):
        s.sample(splat(0x77))
    assert s.bins[0x77] == 248
    s.sample(splat(0x77))
    assert s.bins[0x77] == 255 and s.total == 256
    s.sample(splat(0x77))
    assert s.bins[0x77] == 255 and s.total == 264
    for _ in range(32):
        s.sample(splat(0x10))
    assert s.max_bin() == 0x10
    rng = random.Random(1)
    ws, peak = tie_words(rng, 500, [0x40, 0x41])
    t = HistModel(32)
    for w in ws:
        t.sample(w)
    assert t.bins[0x40] == t.bins[0x41] == peak and t.max_bin() == 0x40
    assert max(t.bins[b] for b in range(256) if b not in (0x40, 0x41)) < peak
    e = HistModel(32)
    for w in all_bins_equal_words(rng, 3):
        e.sample(w)
    assert e.bins == [3] * 256


if __name__ == "__main__":
    self_check()
    print("hist_model self_check ok")
