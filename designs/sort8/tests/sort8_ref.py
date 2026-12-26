"""sort8 的 Python 参考模型（Verifier 按合同和 spec/architecture.md 第 3、5 节写）。

合同：稳定排序（Python 的 sorted 本身稳定）；key 按模式取有符号或无符号值，
降序时对 key 取反（不用 reverse），相同值保持原先后顺序。
测试 tests/test_sort8.py 和板测生成器 tests/gen_board_vectors.py 都由这里生成期望值。
"""

MASK16 = 0xFFFF
MASK64 = (1 << 64) - 1

# 寄存器索引（spec 第 3 节）
REG_ID = 0
REG_STATUS = 1
REG_CTRL = 2
REG_MODE = 3
REG_IN0 = 4
REG_IN1 = 5
REG_COUNT = 6
REG_OUT0 = 8
REG_OUT1 = 9
REG_POS = 10
DEFINED_REGS = (REG_ID, REG_STATUS, REG_CTRL, REG_MODE, REG_IN0, REG_IN1,
                REG_COUNT, REG_OUT0, REG_OUT1, REG_POS)
REG_NAMES = {REG_ID: "ID", REG_STATUS: "STATUS", REG_CTRL: "CTRL", REG_MODE: "MODE",
             REG_IN0: "IN0", REG_IN1: "IN1", REG_COUNT: "COUNT", REG_OUT0: "OUT0",
             REG_OUT1: "OUT1", REG_POS: "POS"}

ROLE_ID = 0x534F525438000001
SORT_LATENCY = 10  # spec S-2：启动沿 t 接受，沿 t+10 完成

MODE_SIGNED = 0x1
MODE_DESC = 0x2
MODES = (0, MODE_SIGNED, MODE_DESC, MODE_SIGNED | MODE_DESC)
MODE_NAMES = {0: "UNSIGNED_ASC", MODE_SIGNED: "SIGNED_ASC",
              MODE_DESC: "UNSIGNED_DESC", MODE_SIGNED | MODE_DESC: "SIGNED_DESC"}

EXTREMES = (0x0000, 0x7FFF, 0x8000, 0xFFFF)


def key_of(x, mode):
    """合同的 key：有符号时按 16 位补码取值，无符号时 0..65535；降序时取相反数。"""
    x &= MASK16
    k = x - 0x10000 if (mode & MODE_SIGNED) and (x & 0x8000) else x
    return -k if (mode & MODE_DESC) else k


def sort8(xs, mode):
    """返回 (输出值列表, 原位置列表)。稳定：sorted 按 key 排，相同 key 保持原先后。"""
    xs = [x & MASK16 for x in xs]
    order = sorted(range(len(xs)), key=lambda i: key_of(xs[i], mode))
    return [xs[i] for i in order], order


def pack16(vals):
    w = 0
    for i, v in enumerate(vals):
        w |= (v & MASK16) << (16 * i)
    return w


def unpack16(w, n=4):
    return [(w >> (16 * i)) & MASK16 for i in range(n)]


def pack_pos(pos):
    w = 0
    for j, p in enumerate(pos):
        w |= (p & 0x7) << (4 * j)
    return w


def unpack_pos(w):
    return [(w >> (4 * j)) & 0xF for j in range(8)]


def expected_regs(xs, mode):
    """一次排序后 OUT0、OUT1、POS 的期望寄存器值。"""
    outs, pos = sort8(xs, mode)
    return pack16(outs[:4]), pack16(outs[4:]), pack_pos(pos)


def in_regs(xs):
    return pack16(xs[:4]), pack16(xs[4:])


def fmt_vals(vals):
    return "[" + ",".join(f"{v:04x}" for v in vals) + "]"


# ---- 参考模型自检（导入时运行，几毫秒）----

def _selfcheck():
    # 合同的例子（4 个数）
    o, p = sort8([5, 3, 5, 1], 0)
    assert (o, p) == ([1, 3, 5, 5], [3, 1, 0, 2]), (o, p)
    o, p = sort8([5, 3, 5, 1], MODE_DESC)
    assert (o, p) == ([5, 5, 3, 1], [0, 2, 1, 3]), (o, p)
    assert sort8([0x0001, 0xFFFF], MODE_SIGNED)[0] == [0xFFFF, 0x0001]
    assert sort8([0xFFFF, 0x0001], 0)[0] == [0x0001, 0xFFFF]
    # 性质核对：输出是输入的排列，key 单调，相同 key 原位置递增
    import random
    rng = random.Random(12345)
    for _ in range(2000):
        xs = [rng.choice((rng.getrandbits(16), rng.choice(EXTREMES), rng.randrange(4)))
              for _ in range(8)]
        for mode in MODES:
            o, p = sort8(xs, mode)
            assert sorted(p) == list(range(8))
            assert o == [xs[i] for i in p]
            for j in range(7):
                ka, kb = key_of(o[j], mode), key_of(o[j + 1], mode)
                assert ka <= kb
                if ka == kb:
                    assert p[j] < p[j + 1]
                if mode & MODE_SIGNED:
                    sa = o[j] - 0x10000 if o[j] & 0x8000 else o[j]
                    sb = o[j + 1] - 0x10000 if o[j + 1] & 0x8000 else o[j + 1]
                else:
                    sa, sb = o[j], o[j + 1]
                assert (sa >= sb) if (mode & MODE_DESC) else (sa <= sb)


_selfcheck()
