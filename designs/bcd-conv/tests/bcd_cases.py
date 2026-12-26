"""bcd_conv 的用例表（spec 第 7、8 节），仿真和板测生成器共用。

每个函数返回 (类别名, 写入的 64 位数据) 一类的列表；高位（被忽略的位）由调用者决定放不放非零值。
"""

from bcd_ref import MAX_BIN, MASK32, MASK40, encode_bcd, bcd_to_bin, bcd_digits


def boundary_values():
    """两个方向共用的边界值（第 8 节），去重、排序，全部在 [0, 4294967295] 内。"""
    vals = {0, 9, 10, 99999, MAX_BIN, 1, 99, 100, 999999999, 1000000000}
    for k in range(0, 33):
        if (1 << k) <= MAX_BIN:
            vals.add(1 << k)
        vals.add((1 << k) - 1)
    for n in range(1, 10):          # 各位为 9 的数：9, 99, ..., 999999999（10 个 9 上溢，放在 BCD_ERR）
        vals.add(10 ** n - 1)
    for n in range(0, 10):          # 10^n
        vals.add(10 ** n)
    vals.add(4000000000)
    vals.add(MAX_BIN - 1)
    return sorted(v for v in vals if 0 <= v <= MAX_BIN)


def legal_near_overflow():
    """上溢边界附近、合法一侧的值（BCD2BIN，ERR=0）。"""
    vals = {MAX_BIN, MAX_BIN - 1, MAX_BIN - 5, MAX_BIN - 9, MAX_BIN - 10,
            4294966295, 4294957295, 4294867295, 4293967295, 4284967295,
            4194967295, 3294967295, 4289999999, 4294959999, 4294967289,
            4294967290, 4199999999, 3999999999, 4294967000, 4294960000,
            4290000000}
    return sorted(v for v in vals if v <= MAX_BIN)


def overflow_values():
    """上溢一侧的值（10 位都合法，数值 > 4294967295，ERR=1）。"""
    vals = {4294967296, 4294967297, 4294967300, 4294968295, 4300000000,
            5000000000, 9999999999, 4294967298, 4294967299, 4294967305,
            4294967306, 4294967310, 4294967395, 4294977295, 4295000000,
            4295967295, 4304967295, 4394967295, 5294967295, 9294967295,
            4999999999, 6000000000, 8999999999, 9000000000, 4294967396,
            4294970000, 7777777777}
    out = sorted(vals)
    for v in out:
        assert MAX_BIN < v <= 9999999999
    return out


def digit_illegal_cases():
    """每一位（0..9）的每个非法值（0xA..0xF），其余位取 0 和取 9 各一次：120 个。
    返回 [(pos, val, rest, bcd)]。"""
    out = []
    for pos in range(10):
        for val in range(0xA, 0x10):
            for rest in (0, 9):
                d = 0
                for i in range(10):
                    d |= (val if i == pos else rest) << (4 * i)
                out.append((pos, val, rest, d))
    return out


def rand_bin(rng):
    return rng.randint(0, MAX_BIN)


def rand_legal_bcd(rng):
    return encode_bcd(rng.randint(0, MAX_BIN))


def rand_illegal_bcd(rng, cls):
    """第 7 节的三类随机非法输入。
    a: 只有非法位：合法值 [0, 4294967295] 编码后把 0..8 位里 1 到 3 个位置换成 0xA..0xF（最高位保持合法值的数字，0..4）；
    b: 纯上溢：数值在 [4294967296, 9999999999] 里均匀取；
    c: 两者都有：最高位 [39:36] 取 5..0xF，其余位 0..9，若最高位合法则再把 0..8 位里 1 到 3 个位置换成 0xA..0xF。"""
    if cls == 'a':
        d = encode_bcd(rng.randint(0, MAX_BIN))
        for pos in rng.sample(range(9), rng.randint(1, 3)):
            d = (d & ~(0xF << (4 * pos))) | (rng.randint(0xA, 0xF) << (4 * pos))
    elif cls == 'b':
        d = encode_bcd(rng.randint(MAX_BIN + 1, 9999999999))
    elif cls == 'c':
        top = rng.randint(5, 0xF)
        d = top << 36
        for i in range(9):
            d |= rng.randint(0, 9) << (4 * i)
        if top <= 9:
            for pos in rng.sample(range(9), rng.randint(1, 3)):
                d = (d & ~(0xF << (4 * pos))) | (rng.randint(0xA, 0xF) << (4 * pos))
    else:
        raise ValueError(cls)
    assert bcd_to_bin(d) == (0, 1), f"class {cls}: {d:#x} is not illegal"
    digs = bcd_digits(d)
    if cls == 'a':
        assert any(x > 9 for x in digs) and digs[9] <= 4
    elif cls == 'b':
        assert all(x <= 9 for x in digs)
    else:
        assert any(x > 9 for x in digs) and digs[9] >= 5
    return d


def high_junk(rng, direction):
    """被忽略的高位里的非零值：BIN_IN 的 [63:32]，BCD_IN 的 [63:40]。"""
    if direction == 0:
        return rng.randint(1, (1 << 32) - 1) << 32
    return rng.randint(1, (1 << 24) - 1) << 40
