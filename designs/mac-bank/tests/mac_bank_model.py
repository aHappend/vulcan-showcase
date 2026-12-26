"""mac_bank 的 Python 参考模型（合同地址表 + spec/architecture.md 第 3、4 节）。

测试模块与板测向量生成器共用。只依据合同与 spec 写成，不看 RTL。
"""

MASK64 = (1 << 64) - 1
NCH = 8

ID_VALUE = 0x4D414342414E4B01

A_ID = 0x00
A_GLOBAL_OPS = 0x01
A_CLEAR = 0x02
A_ADD = 0x10   # + i
A_MAC = 0x18   # + i
A_ACC = 0x20   # + i
A_CNT = 0x28   # + i

INT32_MIN = -(1 << 31)
INT32_MAX = (1 << 31) - 1


def s32(x: int) -> int:
    """32 位补码解释。"""
    x &= 0xFFFFFFFF
    return x - (1 << 32) if x & 0x80000000 else x


def mac_word(a: int, b: int) -> int:
    """MAC 写数据：{a[63:32], b[31:0]}。"""
    return ((a & 0xFFFFFFFF) << 32) | (b & 0xFFFFFFFF)


def mac_product(word: int) -> int:
    """MAC 写数据对应的精确有符号 64 位积（Python 整数，未取模）。"""
    return s32(word >> 32) * s32(word)


class MacBankModel:
    def __init__(self):
        self.reset()

    def reset(self):
        self.acc = [0] * NCH
        self.cnt = [0] * NCH
        self.gops = 0

    def write(self, addr: int, data: int):
        addr &= 0x3FFFF
        data &= MASK64
        if addr == A_CLEAR:
            m = data & 0xFF
            for i in range(NCH):
                if m >> i & 1:
                    self.acc[i] = 0
                    self.cnt[i] = 0
        elif A_ADD <= addr < A_ADD + NCH:
            i = addr - A_ADD
            self.acc[i] = (self.acc[i] + data) & MASK64
            self.cnt[i] = (self.cnt[i] + 1) & MASK64
            self.gops = (self.gops + 1) & MASK64
        elif A_MAC <= addr < A_MAC + NCH:
            i = addr - A_MAC
            self.acc[i] = (self.acc[i] + mac_product(data)) & MASK64
            self.cnt[i] = (self.cnt[i] + 1) & MASK64
            self.gops = (self.gops + 1) & MASK64
        # 只读地址与未定义地址：无效果

    def read(self, addr: int) -> int:
        addr &= 0x3FFFF
        if addr == A_ID:
            return ID_VALUE
        if addr == A_GLOBAL_OPS:
            return self.gops
        if A_ACC <= addr < A_ACC + NCH:
            return self.acc[addr - A_ACC]
        if A_CNT <= addr < A_CNT + NCH:
            return self.cnt[addr - A_CNT]
        return 0  # CLEAR、ADD、MAC（只写）与未定义地址


def reg_name(addr: int) -> str:
    if addr == A_ID:
        return "ID"
    if addr == A_GLOBAL_OPS:
        return "GLOBAL_OPS"
    if addr == A_CLEAR:
        return "CLEAR"
    for base, n in ((A_ADD, "ADD"), (A_MAC, "MAC"), (A_ACC, "ACC"), (A_CNT, "CNT")):
        if base <= addr < base + NCH:
            return f"{n}[{addr - base}]"
    return f"undef@{addr:#07x}"
