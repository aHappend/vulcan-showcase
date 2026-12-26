"""bcd_conv 的 Python 参考模型（Verifier 按合同和 spec/architecture.md 独立编写）。

- bin_to_bcd(x): 二进制转 BCD，按十进制展开（反复除以 10 取余），10 位，带前导 0。
- bcd_to_bin(d): BCD 转二进制，逐位检查 0..9，按位值求和，再判上溢（> 4294967295）。
  返回 (result, err)：非法位或上溢时 (0, 1)。
- RegModel: 按 spec 第 2-4 节的逐沿寄存器模型（L = 40，读到沿前的值，转换中再次启动重算）。
  仿真台架每个上升沿调用一次 edge()；板测生成器用 access() + idle() 快进。
"""

MASK32 = (1 << 32) - 1
MASK40 = (1 << 40) - 1
MASK64 = (1 << 64) - 1
MAX_BIN = 4294967295
L = 40

ID_VALUE = 0x4243445F434F4E56  # "BCD_CONV"

# register indexes (spec 第 3 节)
R_ID, R_BIN_IN, R_BCD_IN, R_STATUS, R_RESULT = 0, 1, 2, 3, 4
R_START_COUNT, R_DONE_COUNT, R_ERR_COUNT, R_LAST_IN = 5, 6, 7, 8
REG_NAMES = {0: "ID", 1: "BIN_IN", 2: "BCD_IN", 3: "STATUS", 4: "RESULT",
             5: "START_COUNT", 6: "DONE_COUNT", 7: "ERR_COUNT", 8: "LAST_IN"}

ST_DONE, ST_BUSY, ST_ERR, ST_DIR = 0x1, 0x2, 0x4, 0x8


def reg_name(a):
    return REG_NAMES.get(a, f"undef[{a:#x}]")


def bin_to_bcd(x):
    """32 位无符号数 -> 10 位 BCD（第 i 位 10^i 在 [4i+3:4i]）。"""
    assert 0 <= x <= MAX_BIN
    out = 0
    for i in range(10):
        x, digit = divmod(x, 10)
        out |= digit << (4 * i)
    assert x == 0
    return out


def bcd_to_bin(d):
    """10 位 BCD -> (二进制, err)。某位 0xA..0xF 或数值 > 4294967295 时为 (0, 1)。"""
    d &= MASK40
    total = 0
    bad = False
    for i in range(10):
        digit = (d >> (4 * i)) & 0xF
        if digit > 9:
            bad = True
        total += digit * 10 ** i
    if bad or total > MAX_BIN:
        return 0, 1
    return total, 0


def encode_bcd(v):
    """十进制值（可以超过 32 位，最多 10 位）编码成 BCD，不检查范围。"""
    assert 0 <= v <= 9999999999
    out = 0
    for i in range(10):
        v, digit = divmod(v, 10)
        out |= digit << (4 * i)
    return out


def bcd_digits(d):
    return [(d >> (4 * i)) & 0xF for i in range(10)]


class RegModel:
    """逐沿模型。edge(op) 处理一个上升沿：op 为 None、('r', addr) 或 ('w', addr, data)。
    返回读在该沿看到的值（沿前状态），其他返回 None。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.bin_in = 0
        self.bcd_in = 0
        self.done = 0
        self.busy = 0
        self.err = 0
        self.dir = 0
        self.result = 0
        self.start_count = 0
        self.done_count = 0
        self.err_count = 0
        self.last_in = 0
        self.cnt = 0          # 启动沿之后经过的沿数
        self.pend_result = 0
        self.pend_err = 0

    def status(self):
        return (self.done * ST_DONE) | (self.busy * ST_BUSY) | (self.err * ST_ERR) | (self.dir * ST_DIR)

    def read(self, addr):
        if addr == R_ID:
            return ID_VALUE
        if addr == R_BIN_IN:
            return self.bin_in
        if addr == R_BCD_IN:
            return self.bcd_in
        if addr == R_STATUS:
            return self.status()
        if addr == R_RESULT:
            return self.result
        if addr == R_START_COUNT:
            return self.start_count
        if addr == R_DONE_COUNT:
            return self.done_count
        if addr == R_ERR_COUNT:
            return self.err_count
        if addr == R_LAST_IN:
            return self.last_in
        return 0

    def _start(self, direction, value):
        self.busy = 1
        self.done = 0
        self.err = 0
        self.result = 0
        self.dir = direction
        self.start_count = (self.start_count + 1) & MASK64
        self.last_in = value
        self.cnt = 0
        if direction == 0:
            self.pend_result, self.pend_err = bin_to_bcd(value), 0
        else:
            self.pend_result, self.pend_err = bcd_to_bin(value)

    def _tick(self):
        """一个不是启动沿的沿上，转换的推进。"""
        if self.busy:
            self.cnt += 1
            if self.cnt == L:
                self.busy = 0
                self.done = 1
                self.result = self.pend_result
                self.err = self.pend_err
                self.done_count = (self.done_count + 1) & MASK64
                self.err_count = (self.err_count + self.pend_err) & MASK64

    def edge(self, op=None):
        val = None
        started = False
        if op is not None:
            if op[0] == 'r':
                val = self.read(op[1])
            elif op[0] == 'w':
                addr, data = op[1], op[2] & MASK64
                if addr == R_BIN_IN:
                    self.bin_in = data & MASK32
                    self._start(0, self.bin_in)
                    started = True
                elif addr == R_BCD_IN:
                    self.bcd_in = data & MASK40
                    self._start(1, self.bcd_in)
                    started = True
        if not started:
            self._tick()
        return val

    def idle(self, n):
        """n 个空闲沿（快进）。"""
        if self.busy and n > 0:
            if self.cnt + n >= L:
                self.cnt = L - 1
                self._tick()
            else:
                self.cnt += n

    def access(self, op, spacing=400):
        """板上一次访问：一个沿，之后 spacing 个空闲沿。"""
        v = self.edge(op)
        self.idle(spacing)
        return v
