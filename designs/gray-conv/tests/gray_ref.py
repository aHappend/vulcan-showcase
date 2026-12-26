"""gray_conv 的 Python 参考模型与随机值生成器（Verifier 按合同和 spec/architecture.md 第 2、3 节独立编写）。

仿真测试（tests/test_*.py，经 gray_bench.py）和板测向量生成器（tests/gen_board_vectors.py）都 import 本模块，
所以两边用的是同一批随机值：

- random_b2g_values()：Random(SEED_B2G) 生成的 N_RANDOM = 20,000 个 64 位二进制值（不含边界值，互不相同）；
- random_g2b_values()：Random(SEED_G2B) 生成的 20,000 个 64 位 Gray 码（同上）；
- edge_values()：全 0、全 1、64 个单个位为 1 的值（66 个），两种转换都用。

定义（标准二进制反射 Gray 码）：
- gray(b, n) = b ^ (b >> 1)；
- bin_of_gray(g, n)：从最高位起逐位累计异或，b[n-1] = g[n-1]，b[i] = b[i+1] ^ g[i]。
"""
import random

MASK64 = (1 << 64) - 1
MASK32 = (1 << 32) - 1

# ---- 固定种子（测试计划 notes/test-plan.md 写明） ----
N_RANDOM = 20000
SEED_B2G = 202612251      # 二进制转 Gray 的 20,000 个随机输入
SEED_G2B = 202612252      # Gray 转二进制的 20,000 个随机输入
SEED_AUX = 202612253      # 板测向量的辅助值（伴随转换、步进的无关 wdata、计数器设置值）
SEED_SIM = 202612254      # 仿真里非要求测试（混合流量等）的随机数

# ---- 寄存器表（spec/architecture.md 第 3 节） ----
ID = 0x20
B2G_IN = 0x30
B2G_OUT = 0x31
G2B_IN = 0x32
G2B_OUT = 0x33
CNT_VALUE = 0x40
CNT_CLEAR = 0x41
CNT_SET = 0x42
CNT_STEP = 0x43
ID_VALUE = 0x4752_4159_434E_5631  # ASCII "GRAYCNV1"

DEFINED = (ID, B2G_IN, B2G_OUT, G2B_IN, G2B_OUT, CNT_VALUE, CNT_CLEAR, CNT_SET, CNT_STEP)
NAMES = {ID: "ID", B2G_IN: "B2G_IN", B2G_OUT: "B2G_OUT", G2B_IN: "G2B_IN", G2B_OUT: "G2B_OUT",
         CNT_VALUE: "CNT_VALUE", CNT_CLEAR: "CNT_CLEAR", CNT_SET: "CNT_SET", CNT_STEP: "CNT_STEP"}
ADDR_MASK = (1 << 18) - 1


def name(addr):
    return NAMES.get(addr, f"undefined[0x{addr:05x}]")


# ---- Gray 码 ----
def gray(b, n=64):
    """二进制 -> Gray：g = b ^ (b >> 1)（逻辑右移），n 位。"""
    b &= (1 << n) - 1
    return b ^ (b >> 1)


def bin_of_gray(g, n=64):
    """Gray -> 二进制：从最高位起逐位累计异或（与 gray() 的移位写法无关的独立定义）。"""
    out = 0
    acc = 0
    for i in range(n - 1, -1, -1):
        acc ^= (g >> i) & 1
        out |= acc << i
    return out


def b2g(b):
    return gray(b, 64)


def g2b(g):
    return bin_of_gray(g, 64)


def popcount(x):
    return bin(x).count("1")


# ---- 32 位 Gray 码计数器模型 ----
class GrayCounter32:
    """计数器的 Gray 码值 G；clear: G := 0；set(v): G := v[31:0]（按 Gray 码原样装入）；
    step(): G := gray((bin(G) + 1) mod 2^32)。"""

    def __init__(self):
        self.g = 0

    def clear(self):
        self.g = 0

    def set(self, v):
        self.g = v & MASK32

    def step(self):
        self.g = gray((bin_of_gray(self.g, 32) + 1) & MASK32, 32)

    def value(self):
        return self.g


# ---- 寄存器级模型（端口上看到的状态） ----
class RoleModel:
    def __init__(self):
        self.reset()

    def reset(self):
        self.b2g_in = 0
        self.g2b_in = 0
        self.cnt = GrayCounter32()

    def read(self, addr):
        """读 addr 的值（无副作用）。"""
        if addr == ID:
            return ID_VALUE
        if addr == B2G_IN:
            return self.b2g_in
        if addr == B2G_OUT:
            return b2g(self.b2g_in)
        if addr == G2B_IN:
            return self.g2b_in
        if addr == G2B_OUT:
            return g2b(self.g2b_in)
        if addr == CNT_VALUE:
            return self.cnt.value()          # {32'h0, G}
        return 0                             # 只写寄存器和未定义索引读出 0

    def write(self, addr, data):
        data &= MASK64
        if addr == B2G_IN:
            self.b2g_in = data
        elif addr == G2B_IN:
            self.g2b_in = data
        elif addr == CNT_CLEAR:
            self.cnt.clear()
        elif addr == CNT_SET:
            self.cnt.set(data)
        elif addr == CNT_STEP:
            self.cnt.step()
        # ID、*_OUT、CNT_VALUE（只读）和未定义索引：写入不起作用

    def state(self):
        return (self.b2g_in, self.g2b_in, self.cnt.value())


# ---- 输入值 ----
def edge_values():
    """边界输入：全 0、全 1、64 个单个位为 1 的值（顺序固定）。"""
    return [0, MASK64] + [1 << i for i in range(64)]


def edge_name(v):
    if v == 0:
        return "ZERO"
    if v == MASK64:
        return "ONES"
    return f"BIT{v.bit_length() - 1:02d}"


def _random_values(seed, n):
    rng = random.Random(seed)
    edges = set(edge_values())
    out, seen = [], set()
    while len(out) < n:
        v = rng.getrandbits(64)
        if v in edges or v in seen:
            continue
        seen.add(v)
        out.append(v)
    return out


def random_b2g_values(n=N_RANDOM, seed=SEED_B2G):
    """二进制转 Gray 的随机输入（与板测 B2G_00000.. 同一批，同一顺序）。"""
    return _random_values(seed, n)


def random_g2b_values(n=N_RANDOM, seed=SEED_G2B):
    """Gray 转二进制的随机输入（与板测 G2B_00000.. 同一批，同一顺序）。"""
    return _random_values(seed, n)


def selfcheck():
    """参考模型对 spec 里的例子和定义自检（测试和生成器开始时调用）。"""
    assert gray(5) == 0x7 and bin_of_gray(5) == 0x6
    assert b2g(MASK64) == 0x8000_0000_0000_0000
    assert g2b(MASK64) == 0xAAAA_AAAA_AAAA_AAAA
    assert bin_of_gray(0x8000_0000, 32) == 0xFFFF_FFFF
    for i in range(64):
        assert b2g(1 << i) == ((1 << i) | (1 << (i - 1)) if i else 1)
        assert g2b(1 << i) == (1 << (i + 1)) - 1
    rng = random.Random(1)
    for _ in range(200):
        x = rng.getrandbits(64)
        assert g2b(b2g(x)) == x and b2g(g2b(x)) == x
        assert g2b(x) == _g2b_shift(x)
    c = GrayCounter32()
    c.set(0x8000_0000)
    c.step()
    assert c.value() == 0
    for want in (0x1, 0x3, 0x2, 0x6, 0x7, 0x5, 0x4, 0xC):
        c.step()
        assert c.value() == want, (hex(c.value()), hex(want))
    return True


def _g2b_shift(g):
    """另一种写法（移位前缀异或），只用于自检 bin_of_gray。"""
    b = g
    s = 1
    while s < 64:
        b ^= b >> s
        s <<= 1
    return b
