"""sort8 寄存器总线的逐拍模型和激励构造（纯 Python，不依赖 cocotb）。

按 spec/architecture.md 第 2 节（R 条）和第 4 节（S 条）逐沿计算：
- 沿 e 的输入是 (rst_n, reg_read, reg_write, reg_addr, reg_wdata)；激励列表的第 e 项就是沿 e 采样的输入。
- 沿 e 的读（rst_n=1）在沿 e 之后那一拍应答（R-1），读出值是沿 e 之前的寄存器值（R-2）。
- 沿 e 的写在沿 e 之后生效（R-4）；只读寄存器、未定义地址的写被忽略；地址全 18 位译码（R-6）。
- 沿 t 接受启动（busy=0 且写 CTRL、wdata[0]=1），沿 t+10 结果、busy、done、COUNT 一起更新（S-1、S-2）。
- 排序中写 IN0/IN1/MODE 照常写入、不影响本次排序（S-4）；排序中再启动被忽略，含沿 t+10（S-5）。
- rst_n=0 的沿复位全部寄存器、丢弃在途排序（R-7）。
"""

import random

from sort8_ref import (MASK64, REG_ID, REG_STATUS, REG_CTRL, REG_MODE, REG_IN0, REG_IN1,
                       REG_COUNT, REG_OUT0, REG_OUT1, REG_POS, ROLE_ID, SORT_LATENCY,
                       DEFINED_REGS, REG_NAMES, expected_regs, in_regs, unpack16)

ADDR_W = 18
ADDR_MAX = (1 << ADDR_W) - 1


def reg_name(addr):
    return REG_NAMES.get(addr, f"未定义地址 {addr:#x}")


class Model:
    """逐沿的寄存器模型。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.in0 = 0
        self.in1 = 0
        self.mode = 0
        self.out0 = 0
        self.out1 = 0
        self.pos = 0
        self.busy = 0
        self.done = 0
        self.count = 0
        self.fin_edge = None
        self.cap = None
        self.cur_sort = None   # 正在进行的排序的记录（激励给的）
        self.last_sort = None  # 最近完成的排序的记录

    def read(self, addr):
        if addr == REG_ID:
            return ROLE_ID
        if addr == REG_STATUS:
            return self.busy | (self.done << 1)
        if addr == REG_MODE:
            return self.mode
        if addr == REG_IN0:
            return self.in0
        if addr == REG_IN1:
            return self.in1
        if addr == REG_COUNT:
            return self.count
        if addr == REG_OUT0:
            return self.out0
        if addr == REG_OUT1:
            return self.out1
        if addr == REG_POS:
            return self.pos
        return 0  # CTRL 读 0，未定义地址读 0

    def step(self, e, op):
        """应用沿 e；返回 (期望的 rvalid, 期望的 rdata 或 None, 事件)。"""
        rst_n, rd, wr, addr, wdata, tag = op
        if not rst_n:
            self.reset()
            return 0, None, "reset"
        val = self.read(addr) if rd else None
        busy_before = self.busy
        event = None
        if self.busy and e == self.fin_edge:
            xs = unpack16(self.cap[0]) + unpack16(self.cap[1])
            self.out0, self.out1, self.pos = expected_regs(xs, self.cap[2])
            self.busy = 0
            self.done = 1
            self.count = (self.count + 1) & 0xFFFFFFFF
            self.fin_edge = None
            self.last_sort = self.cur_sort
            event = "complete"
        if wr:
            if addr == REG_IN0:
                self.in0 = wdata & MASK64
            elif addr == REG_IN1:
                self.in1 = wdata & MASK64
            elif addr == REG_MODE:
                self.mode = wdata & 0x3
            elif addr == REG_CTRL and (wdata & 1) and not busy_before:
                self.cap = (self.in0, self.in1, self.mode)
                self.busy = 1
                self.done = 0
                self.fin_edge = e + SORT_LATENCY
                self.cur_sort = tag
                event = "start"
        return (1 if rd else 0), val, event


class SortRec:
    """激励里的一次排序：输入、模式、类别和期望的结果寄存器。"""

    __slots__ = ("idx", "xs", "mode", "cat", "exp", "start_edge", "checked")

    def __init__(self, idx, xs, mode, cat):
        self.idx = idx
        self.xs = list(xs)
        self.mode = mode
        self.cat = cat
        self.exp = {}
        o0, o1, p = expected_regs(xs, mode)
        self.exp = {REG_OUT0: o0, REG_OUT1: o1, REG_POS: p}
        self.start_edge = None
        self.checked = set()


class Stim:
    """激励列表：第 e 项是沿 e 的输入 (rst_n, rd, wr, addr, wdata, tag)。"""

    def __init__(self, rng):
        self.rng = rng
        self.ops = []

    def edge(self):
        """下一项激励的沿号。"""
        return len(self.ops)

    def _junk_addr(self):
        r = self.rng.random()
        if r < 0.4:
            return self.rng.choice(DEFINED_REGS)
        return self.rng.getrandbits(ADDR_W)

    def _junk_data(self):
        r = self.rng.random()
        if r < 0.3:
            return self.rng.randrange(8)  # 合法的小值：1 正好是 CTRL.start
        if r < 0.4:
            return MASK64
        return self.rng.getrandbits(64)

    def idle(self, n=1):
        """没有读写；地址和数据线上放垃圾值（没有 strobe 不得有任何效果）。"""
        for _ in range(n):
            self.ops.append((1, 0, 0, self._junk_addr(), self._junk_data(), None))

    def idle_until(self, edge):
        while self.edge() < edge:
            self.idle()

    def quiet(self, n=1):
        """复位前：总线上什么都没有（设计状态未知，不发 strobe）。"""
        for _ in range(n):
            self.ops.append((1, 0, 0, 0, 0, None))

    def reset(self, n, strobes=True):
        """rst_n=0 n 拍；strobes 时总线上照样有读写（复位期间不得应答、写不得生效）。"""
        for _ in range(n):
            rd = wr = 0
            if strobes:
                r = self.rng.random()
                rd = 1 if r < 0.4 else 0
                wr = 1 if 0.3 < r < 0.8 else 0
            self.ops.append((0, rd, wr, self._junk_addr(), self._junk_data(), None))

    def wr(self, addr, data, tag=None):
        self.ops.append((1, 0, 1, addr, data & MASK64, tag))

    def rd(self, addr, tag=None):
        self.ops.append((1, 1, 0, addr, self._junk_data(), tag))

    def rdwr(self, addr, data, tag=None):
        """同一沿既读又写同一地址（R-5）。"""
        self.ops.append((1, 1, 1, addr, data & MASK64, tag))

    def load_inputs(self, xs, mode, gaps=True, mode_junk=True):
        """按随机顺序写 IN0、IN1、MODE，中间随机空 0..1 拍。"""
        i0, i1 = in_regs(xs)
        m = mode
        if mode_junk and self.rng.random() < 0.5:
            m |= self.rng.getrandbits(62) << 2  # [63:2] 写入忽略
        writes = [(REG_IN0, i0), (REG_IN1, i1), (REG_MODE, m)]
        self.rng.shuffle(writes)
        for a, d in writes:
            self.wr(a, d)
            if gaps and self.rng.random() < 0.3:
                self.idle(1)

    def ctrl_start_word(self):
        r = self.rng.random()
        if r < 0.5:
            return 1
        return self.rng.getrandbits(64) | 1  # 其余位忽略

    def start(self, rec=None):
        t = self.edge()
        if rec is not None:
            rec.start_edge = t
        self.wr(REG_CTRL, self.ctrl_start_word(), tag=rec)
        return t

    def sort_and_check(self, rec, min_wait=13, max_wait=17, extra_reads=True):
        """完整的一次排序：写输入和模式、启动、等到沿 t+min_wait..t+max_wait 之后读结果。"""
        self.load_inputs(rec.xs, rec.mode)
        t = self.start(rec)
        self.idle_until(t + self.rng.randint(min_wait, max_wait))
        reads = [REG_OUT0, REG_OUT1, REG_POS]
        if extra_reads:
            reads += [REG_STATUS, REG_COUNT]
        self.rng.shuffle(reads)
        for a in reads:
            self.rd(a, tag=(rec, a))
        return t


def run_model(ops):
    """离线算出每沿的期望；同时核对激励本身：结果读的期望等于该排序的参考结果。"""
    m = Model()
    exps = []
    seen_reset = False
    for e, op in enumerate(ops):
        if op[0] == 0:
            seen_reset = True
        assert seen_reset or (op[1] == 0 and op[2] == 0), f"激励错误：沿 {e} 在第一次复位前有读写"
        ev, val, event = m.step(e, op)
        tag = op[5]
        if event == "start" and isinstance(tag, SortRec):
            assert tag.start_edge == e
        if isinstance(tag, tuple) and isinstance(tag[0], SortRec) and ev:
            rec, field = tag
            if field in rec.exp:
                assert m.last_sort is rec, f"激励错误：沿 {e} 读 {reg_name(field)} 时最近完成的不是排序 #{rec.idx}"
                assert val == rec.exp[field], f"激励错误：沿 {e} 模型值与参考模型不符"
        exps.append((ev, val))
    return exps


def default_rng(name):
    return random.Random(name)
