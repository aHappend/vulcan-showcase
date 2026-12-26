"""wdt_timer 的逐拍参考模型（按 spec/architecture.md 第 2-7 节写成）。

记号与 spec 相同：沿 t 的更新只用 X[t-1]（模型里的当前状态）和沿 t 的访问，得到 X[t]。
`edge()` 处理一个上升沿，返回沿 t 之后这一拍的 (reg_rvalid, reg_rdata, tag)。
`advance(n)` 是 n 个空闲沿（rst_n=1，无访问）的闭式推进，与逐拍 `edge()` 完全等价
（`selfcheck()` 在随机状态上比对两者）。

仿真台架（tests/wdt_bench.py）和板测向量生成器（tests/gen_board_vectors.py）共用本文件。
"""

import random

M32 = 0xFFFF_FFFF
M64 = (1 << 64) - 1

W = 1000                      # 延时读挂住的拍数（R3）
DELAY_VALUE = W               # 延时读应答 0x3E8
MAGIC = 0x0000_0000_5AFE_C0DE  # 喂狗魔数（64 位全等）
ID_VALUE = 0x5744_5454_494D_4552
VERSION_VALUE = 0x1

ID = 0x000
VERSION = 0x001
TMR_CTRL = 0x020
TMR_PSC = 0x021
TMR_CMP0 = 0x022
TMR_CMP1 = 0x023
TMR_COUNT = 0x024
TMR_FLAGS = 0x025
WDT_CTRL = 0x030
WDT_TIMEOUT = 0x031
WDT_FEED = 0x032
WDT_COUNT = 0x033
WDT_FLAGS = 0x034
WDT_RESETS = 0x035
DELAY_LO = 0x1000
DELAY_HI = 0x1FFF

NAMES = {
    ID: "ID", VERSION: "VERSION", TMR_CTRL: "TMR_CTRL", TMR_PSC: "TMR_PSC",
    TMR_CMP0: "TMR_CMP0", TMR_CMP1: "TMR_CMP1", TMR_COUNT: "TMR_COUNT",
    TMR_FLAGS: "TMR_FLAGS", WDT_CTRL: "WDT_CTRL", WDT_TIMEOUT: "WDT_TIMEOUT",
    WDT_FEED: "WDT_FEED", WDT_COUNT: "WDT_COUNT", WDT_FLAGS: "WDT_FLAGS",
    WDT_RESETS: "WDT_RESETS",
}
MAPPED = sorted(NAMES)

# 复位值（第 4、5 节）
RESET_VALUES = {
    ID: ID_VALUE, VERSION: VERSION_VALUE, TMR_CTRL: 0, TMR_PSC: 0, TMR_CMP0: 0,
    TMR_CMP1: M32, TMR_COUNT: 0, TMR_FLAGS: 0, WDT_CTRL: 0, WDT_TIMEOUT: M32,
    WDT_FEED: 0, WDT_COUNT: 0, WDT_FLAGS: 0, WDT_RESETS: 0,
}


def is_delay(addr):
    return DELAY_LO <= addr <= DELAY_HI


def name(addr):
    if addr in NAMES:
        return NAMES[addr]
    if is_delay(addr):
        return f"DELAY[{addr:#x}]"
    return f"idx {addr:#x}"


class Model:
    """寄存器级、逐拍的 wdt_timer 模型。"""

    STATE = ("run", "oneshot", "psc", "cmp0", "cmp1", "count", "pcnt", "tflags",
             "en", "tmo", "wcount", "wflags", "resets")

    def __init__(self):
        self.edge_no = 0          # 已处理的上升沿个数
        self._reset_state()

    def _reset_state(self):
        self.run = 0
        self.oneshot = 0
        self.psc = 0
        self.cmp0 = 0
        self.cmp1 = M32
        self.count = 0
        self.pcnt = 0
        self.tflags = 0           # bit0 FLAG0, bit1 FLAG1
        self.en = 0
        self.tmo = M32            # 超时值 T
        self.wcount = 0
        self.wflags = 0           # bit0 WDT_FLAG, bit1 BAD_FEED, bit2 EXPIRED
        self.resets = 0
        self.pend_end = None      # 挂起的延时读在哪个沿结束（应答在其后那一拍）
        self.pend_tag = None

    def snapshot(self):
        return tuple(getattr(self, k) for k in self.STATE) + (self.pend_end,)

    def copy(self):
        m = Model.__new__(Model)
        m.__dict__.update(self.__dict__)
        return m

    # ---- 读出（X[t-1] 的值）----
    def read_value(self, addr):
        if addr == ID:
            return ID_VALUE
        if addr == VERSION:
            return VERSION_VALUE
        if addr == TMR_CTRL:
            return (self.oneshot << 1) | self.run
        if addr == TMR_PSC:
            return self.psc
        if addr == TMR_CMP0:
            return self.cmp0
        if addr == TMR_CMP1:
            return self.cmp1
        if addr == TMR_COUNT:
            return self.count
        if addr == TMR_FLAGS:
            return self.tflags
        if addr == WDT_CTRL:
            return self.en
        if addr == WDT_TIMEOUT:
            return self.tmo
        if addr == WDT_FEED:
            return 0
        if addr == WDT_COUNT:
            return self.wcount
        if addr == WDT_FLAGS:
            return self.wflags
        if addr == WDT_RESETS:
            return self.resets
        return 0

    # ---- 一个上升沿 ----
    def edge(self, op=None, addr=0, data=0, rst_n=1, tag=None):
        """op: None | 'r' | 'w'。返回 (rvalid, rdata, tag)：沿 t 之后这一拍的输出。"""
        self.edge_no += 1
        t = self.edge_no
        if not rst_n:
            self._reset_state()
            return (0, 0, None)
        out = (0, 0, None)
        is_read = op == 'r'
        wa = addr if op == 'w' else None
        wd = data & M64
        if self.pend_end is not None:
            if t <= self.pend_end and is_read:
                is_read = False                  # R4：挂起期间的读被忽略
            if t == self.pend_end:
                out = (1, DELAY_VALUE, self.pend_tag)
                self.pend_end = None
                self.pend_tag = None
        if is_read:
            if is_delay(addr):
                self.pend_end = t + W
                self.pend_tag = tag if tag is not None else ('r', addr, t)
            else:
                out = (1, self.read_value(addr), tag if tag is not None else ('r', addr, t))
        if wa is not None:
            self._write_edge(wa, wd)
        else:
            self._idle_edge()
        return out

    def _idle_edge(self):
        self._write_edge(None, 0)

    def _write_edge(self, wa, wd):
        d32 = wd & M32
        # ---------------- 定时器（T1-T7），全部用 X 的值 ----------------
        run, os_, psc, c0, c1, cnt, pc = (self.run, self.oneshot, self.psc, self.cmp0,
                                          self.cmp1, self.count, self.pcnt)
        n_run, n_os, n_cnt, n_pc = run, os_, cnt, pc
        set_t = 0

        def take(v):
            nonlocal set_t
            if v == c0:
                set_t |= 1
            if v == c1:
                set_t |= 2

        def advance():
            nonlocal n_run, n_cnt, n_pc
            if pc < psc:
                n_pc = pc + 1
            else:
                n_pc = 0
                if cnt >= c1:
                    if not os_:
                        n_cnt = 0
                        take(0)
                    else:
                        n_run = 0
                else:
                    n_cnt = cnt + 1
                    take(n_cnt)
                    if os_ and n_cnt == c1:
                        n_run = 0

        if wa == TMR_CTRL:
            r_w = d32 & 1
            o_w = (d32 >> 1) & 1
            if r_w == 0:                         # T1
                n_run = 0
                n_os = o_w
            elif not run:                        # T2
                n_cnt = 0
                n_pc = 0
                n_run = 1
                n_os = o_w
                take(0)
                if o_w and c1 == 0:
                    n_run = 0
            else:                                # T3
                advance()
                n_os = o_w
        elif run:                                # T4
            advance()
        n_tflags = self.tflags
        if wa == TMR_FLAGS:                      # T6
            n_tflags &= ~d32 & 3
        n_tflags |= set_t
        # ---------------- 看门狗（W1-W9） ----------------
        en, T, wc = self.en, self.tmo, self.wcount
        n_en, n_wc = en, wc
        ev = bad = exp = 0
        w5 = en
        if wa == WDT_CTRL:
            e_w = d32 & 1
            if e_w and not en:                   # W1
                n_en = 1
                n_wc = 0
                w5 = 0
            elif not e_w:                        # W2
                n_en = 0
                w5 = 0
            # else W3：照常 W5
        if w5:
            if wa == WDT_FEED:
                if wd == MAGIC:
                    n_wc = 0
                else:
                    ev = bad = 1
                    if wc + 1 >= T:
                        exp = 1
                    n_wc = 0
            elif wc + 1 >= T:
                ev = exp = 1
                n_wc = 0
            else:
                n_wc = wc + 1
        if wa == WDT_RESETS:                     # W8
            n_res = 1 if ev else 0
        else:
            n_res = (self.resets + ev) & M32
        n_wflags = self.wflags
        if wa == WDT_FLAGS:                      # W7
            n_wflags &= ~d32 & 7
        n_wflags |= ev | (bad << 1) | (exp << 2)
        # ---------------- 写入的配置 ----------------
        self.run, self.oneshot, self.count, self.pcnt = n_run, n_os, n_cnt, n_pc
        self.tflags = n_tflags
        self.en, self.wcount, self.resets, self.wflags = n_en, n_wc, n_res, n_wflags
        if wa == TMR_PSC:
            self.psc = d32 & 0xFFFF
        elif wa == TMR_CMP0:
            self.cmp0 = d32
        elif wa == TMR_CMP1:
            self.cmp1 = d32
        elif wa == WDT_TIMEOUT:
            self.tmo = d32

    # ---- n 个空闲沿的闭式推进 ----
    def advance(self, n):
        if n <= 0:
            return
        if self.pend_end is not None and self.pend_end <= self.edge_no + n:
            self.pend_end = None
            self.pend_tag = None
        self.edge_no += n
        self._timer_adv(n)
        self._wdt_adv(n)

    def _timer_adv(self, n):
        if not self.run:
            return
        psc, pc, c, c0, c1 = self.psc, self.pcnt, self.count, self.cmp0, self.cmp1
        P = psc + 1
        d0 = max(psc - pc, 0) + 1            # 第一个计数点在第 d0 个沿
        if n < d0:
            self.pcnt = pc + n
            return
        k = 1 + (n - d0) // P                # 计数点个数
        rem = (n - d0) % P                   # 最后一个计数点之后又走的拍数
        sets = 0
        if not self.oneshot:
            Pc = c1 + 1
            if c >= c1:                      # 第一个计数点回 0
                if c0 == 0:
                    sets |= 1
                if c1 == 0:
                    sets |= 2
                s, j = 0, k - 1
            else:
                s, j = c, k
            for bit, v in ((1, c0), (2, c1)):
                if v <= c1:
                    dist = (v - s) % Pc
                    if dist == 0:
                        dist = Pc
                    if j >= dist:
                        sets |= bit
            self.count = (s + j) % Pc
            self.pcnt = rem
        else:
            if c >= c1:                      # 第一个计数点就停，计数不变
                self.run = 0
                self.pcnt = 0
                return
            need = c1 - c
            if k >= need:
                self.count = c1
                self.run = 0
                self.pcnt = 0
                sets |= 2
                if c < c0 <= c1:
                    sets |= 1
            else:
                self.count = c + k
                self.pcnt = rem
                if c < c0 <= c + k:
                    sets |= 1
        self.tflags |= sets

    def _wdt_adv(self, n):
        if not self.en:
            return
        T, wc = self.tmo, self.wcount
        Tp = max(T, 1)
        d = max(T - wc, 1)                   # 第一次计满超时在第 d 个沿
        if n < d:
            self.wcount = wc + n
            return
        m = 1 + (n - d) // Tp
        self.wcount = (n - d) % Tp
        self.resets = (self.resets + m) & M32
        self.wflags |= 0b101


# ---------------------------------------------------------------------------
# 自检：闭式推进 == 逐拍空闲沿
# ---------------------------------------------------------------------------
def _random_state(rng):
    m = Model()
    small = lambda: rng.choice([0, 1, 2, 3, rng.randrange(0, 20), rng.randrange(0, 300)])
    m.run = rng.randrange(2)
    m.oneshot = rng.randrange(2)
    m.psc = rng.choice([0, 0, 1, 2, rng.randrange(0, 12)])
    m.cmp0 = rng.choice([small(), small(), rng.randrange(0, 1 << 32)])
    m.cmp1 = rng.choice([small(), small(), rng.randrange(0, 1 << 32)])
    m.count = rng.choice([small(), m.cmp1, m.cmp1 + 1 if m.cmp1 < M32 else M32,
                          max(m.cmp1 - 1, 0)]) & M32
    m.pcnt = rng.choice([0, rng.randrange(0, m.psc + 1), rng.randrange(0, 20)])
    m.tflags = rng.randrange(4)
    m.en = rng.randrange(2)
    m.tmo = rng.choice([0, 1, 2, small(), small(), rng.randrange(0, 1 << 32)])
    m.wcount = rng.choice([0, small(), m.tmo, max(m.tmo - 1, 0), m.tmo + 3]) & M32
    m.wflags = rng.randrange(8)
    m.resets = rng.choice([0, 5, M32 - 2, M32])
    return m


def selfcheck(cases=3000, seed=1):
    rng = random.Random(seed)
    for i in range(cases):
        a = _random_state(rng)
        n = rng.choice([1, 2, 3, rng.randrange(1, 50), rng.randrange(1, 1500)])
        b = a.copy()
        for _ in range(n):
            b.edge()
        a.advance(n)
        if a.snapshot() != b.snapshot():
            raise AssertionError(f"selfcheck case {i}: advance({n}) {a.snapshot()} "
                                 f"!= stepwise {b.snapshot()}")
    return cases


if __name__ == "__main__":
    print("selfcheck", selfcheck(), "cases ok")
