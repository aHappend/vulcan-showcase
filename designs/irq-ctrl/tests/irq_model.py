"""irq_ctrl 的逐拍参考模型（Verifier 独立编写）。

依据：合同 v1（REGMAP..RESET）、SiFive CLINT 布局、PLIC 1.0.0
（web/7209e2d8b8266a642954d90a71a661146327c620c4d2ac959c27aa338ae1176a.txt）、spec/architecture.md §3..§8 的 A-1..A-18。

拍的记号按 spec §1：拍 t 是第 t 个上升沿之后的一段时间；寄存器在拍 t 的值是第 t 个沿更新后的值；
输入在拍 t 的值在第 t+1 个沿被采样。模型的 step(inputs of tick t) 从拍 t 走到拍 t+1。

仿真（tests/test_irq_ctrl.py）和板测向量生成器（tests/gen_board_vectors.py）共用本模型。
"""

MASK32 = 0xFFFF_FFFF
MASK64 = 0xFFFF_FFFF_FFFF_FFFF

# softreg 索引（spec §3）
IDX_ID = 0
IDX_BUS_ADDR = 1
IDX_BUS_SIZE = 2
IDX_BUS_DATA = 3
IDX_IRQ_LINES = 4
IDX_IRQ_STATUS = 5
IDX_BUS_COUNT = 6
NUM_INDEX = 1 << 18

ID_VALUE = 0x4952_5143_0000_0001
READ_LATENCY = 8          # A-1
BUSY_CYCLES = 7           # A-6：占用 T+1..T+7

# 物理地址（spec §5）
CLINT_BASE = 0x0200_0000
CLINT_SIZE = 0x1_0000
PLIC_BASE = 0x0C00_0000
PLIC_SIZE = 0x400_0000

CLINT_MSIP = 0x0000
CLINT_MTIMECMP = 0x4000
CLINT_MTIME = 0xBFF8

PLIC_PRIO0 = 0x000000
PLIC_PENDING = 0x001000
PLIC_ENABLE = 0x002000
PLIC_THRESHOLD = 0x200000
PLIC_CLAIM = 0x200004

NSRC = 16
SRC_MASK = 0x1FFFE        # bit 1..16
PRIO_MASK = 0x7           # 3 位 WARL

# IRQ_STATUS 位（合同 IRQ_IO）
ST_MSIP = 1 << 3
ST_MTIP = 1 << 7
ST_MEIP = 1 << 11

# 物理地址的绝对值
A_MSIP = CLINT_BASE + CLINT_MSIP
A_MTIMECMP = CLINT_BASE + CLINT_MTIMECMP
A_MTIMECMP_HI = A_MTIMECMP + 4
A_MTIME = CLINT_BASE + CLINT_MTIME
A_MTIME_HI = A_MTIME + 4
A_PENDING = PLIC_BASE + PLIC_PENDING
A_ENABLE = PLIC_BASE + PLIC_ENABLE
A_THRESHOLD = PLIC_BASE + PLIC_THRESHOLD
A_CLAIM = PLIC_BASE + PLIC_CLAIM


def a_prio(i):
    """priority[i] 的物理地址（i = 0..16）。"""
    return PLIC_BASE + 4 * i


def classify(addr, size):
    """spec §5 的合法性：返回 ('clint', off) / ('plic', off) / ('illegal', None)。"""
    if size not in (4, 8):
        return ("illegal", None)
    if addr % size:
        return ("illegal", None)
    if CLINT_BASE <= addr < CLINT_BASE + CLINT_SIZE:
        return ("clint", addr - CLINT_BASE)
    if PLIC_BASE <= addr < PLIC_BASE + PLIC_SIZE and size == 4:
        return ("plic", addr - PLIC_BASE)
    return ("illegal", None)


def select_claim(prio, en, pend):
    """A-16：pend & en & prio≠0 中优先级最高者，同优先级取 ID 最小；无则 0。与阈值无关。"""
    best, best_p = 0, 0
    for i in range(1, NSRC + 1):
        b = 1 << i
        if (pend & b) and (en & b) and prio[i] > best_p:
            best, best_p = i, prio[i]
    return best


def meip_of(prio, en, thr, pend):
    """A-18 的组合部分：存在 pend & en & prio > thr 的源。"""
    for i in range(1, NSRC + 1):
        b = 1 << i
        if (pend & b) and (en & b) and prio[i] > thr:
            return 1
    return 0


class Read:
    """一次被接受的读：选通拍、索引、读回值（CLINT/PLIC 读的值在求值拍才填上）。"""
    __slots__ = ("t", "idx", "value", "kind", "addr", "size", "tag", "got")

    def __init__(self, t, idx):
        self.t = t
        self.idx = idx
        self.value = None
        self.kind = None      # BUS_DATA 读：'clint'/'plic'/'illegal'/'dropped'
        self.addr = None
        self.size = None
        self.tag = None
        self.got = None       # 台架填：设备读回的值

    def __repr__(self):
        v = "None" if self.value is None else f"{self.value:#x}"
        return f"Read(t={self.t}, idx={self.idx}, kind={self.kind}, addr={self.addr}, size={self.size}, value={v})"


class IrqCtrlModel:
    """逐拍模型。known=False 表示还没见过复位，状态未知。"""

    def __init__(self):
        self.t = 0
        self.known = False
        self._reset_state()
        self.known = False
        self.executed = 0      # 执行过的 BUS_DATA 访问（统计用）
        self.dropped = 0       # 被 A-6 丢弃的 BUS_DATA 访问

    # ------------------------------------------------------------ 状态
    def _reset_state(self):
        self.known = True
        # softreg（§3）
        self.bus_addr = 0
        self.bus_size = 4
        self.irq_lines = 0
        self.bus_count = 0
        self.busy_until = -1          # 占用期最后一拍（A-6）
        self.resp = []                # [(应答拍, Read)]，按序
        # CLINT（§6）
        self.mtime = 0
        self.mtimecmp = MASK64
        self.msip = 0
        self.mtip = 0                 # MTIP(t) = [mtime(t-1) >= mtimecmp(t-1)]（A-12）
        # PLIC（§7）
        self.prio = [0] * (NSRC + 1)
        self.en = 0
        self.thr = 0
        self.pend = 0
        self.insvc = 0
        self.lvl = 0                  # lvl_i(t) = line_i(t-1)
        self.meip_s1 = 0
        self.meip = 0                 # MEIP(t) = g(S(t-2))（A-18）
        # 在途的设备访问
        self.clint_ops = []           # [(求值拍, op)]
        self.plic_ops = []            # [(求值拍, op)]
        self.plic_apply = []          # [(生效拍, kind, data)]：在该拍结束时生效

    # ------------------------------------------------------------ 观察
    def irq_status(self):
        return (ST_MEIP if self.meip else 0) | (ST_MTIP if self.mtip else 0) | (ST_MSIP if self.msip else 0)

    def softreg_value(self, idx):
        """A-2：非 BUS_DATA 读在选通拍的值。"""
        if idx == IDX_ID:
            return ID_VALUE
        if idx == IDX_BUS_ADDR:
            return self.bus_addr
        if idx == IDX_BUS_SIZE:
            return self.bus_size
        if idx == IDX_IRQ_LINES:
            return self.irq_lines
        if idx == IDX_IRQ_STATUS:
            return self.irq_status()
        if idx == IDX_BUS_COUNT:
            return self.bus_count
        return 0

    def output(self):
        """当前拍的 (rvalid_q, rdata)：未与 rst_n 相与（A-7：reg_rvalid = rvalid_q & rst_n）。"""
        if self.resp and self.resp[0][0] == self.t:
            rd = self.resp[0][1]
            return 1, rd.value, rd
        return 0, None, None

    def busy(self):
        return self.t <= self.busy_until

    def quiet(self):
        return not (self.resp or self.clint_ops or self.plic_ops or self.plic_apply)

    # ------------------------------------------------------------ CLINT 32 位寄存器
    def _clint_r32(self, off):
        if off == CLINT_MSIP:
            return self.msip
        if off == CLINT_MTIMECMP:
            return self.mtimecmp & MASK32
        if off == CLINT_MTIMECMP + 4:
            return self.mtimecmp >> 32
        if off == CLINT_MTIME:
            return self.mtime & MASK32
        if off == CLINT_MTIME + 4:
            return self.mtime >> 32
        return 0

    def _plic_r32(self, off):
        if 4 <= off <= 4 * NSRC and off % 4 == 0:
            return self.prio[off // 4]
        if off == PLIC_PENDING:
            return self.pend
        if off == PLIC_ENABLE:
            return self.en
        if off == PLIC_THRESHOLD:
            return self.thr
        return 0

    # ------------------------------------------------------------ BUS_DATA 访问（拍 t 选通）
    def _bus_access(self, t, is_read, wdata, rd):
        if t <= self.busy_until:                      # A-6 丢弃
            self.dropped += 1
            if rd is not None:
                rd.kind = "dropped"
                rd.value = 0
            return
        self.busy_until = t + BUSY_CYCLES
        self.executed += 1
        self._count_inc = True                         # 从 t+1 起计入 BUS_COUNT
        addr, size = self.bus_addr, self.bus_size      # A-4
        kind, off = classify(addr, size)
        if rd is not None:
            rd.kind, rd.addr, rd.size = kind, addr, size
        if kind == "illegal":                          # A-8
            if rd is not None:
                rd.value = 0
            return
        if size == 4:
            wdata &= MASK32                            # A-5
        op = {"read": is_read, "off": off, "size": size, "wdata": wdata, "rd": rd}
        if kind == "clint":
            self.clint_ops.append((t + 2, op))         # A-9：在拍 T+2 执行
        else:
            self.plic_ops.append((t + 1, op))          # A-15：对 S(T+1) 求值

    # ------------------------------------------------------------ 一拍
    def step(self, rst_n=1, read=0, write=0, addr=0, wdata=0):
        """输入是拍 self.t 的值；走到拍 self.t+1。返回被接受的读（Read）或 None。"""
        t = self.t
        if not rst_n:                                   # A-7：复位，在途全部丢弃
            self._reset_state()
            self.t = t + 1
            return None
        if not self.known:
            # 复位之前状态未知：只推进时间
            self.t = t + 1
            return None

        # 本拍输出的应答出队
        if self.resp and self.resp[0][0] == t:
            self.resp.pop(0)

        mtime_w = {}          # 本拍结束时写入的 CLINT 32 位寄存器：off -> value
        claimed = 0
        completed = 0

        # CLINT 访问在求值拍 t 执行（读拍 t 的值；写在拍 t+1 生效）
        if self.clint_ops and self.clint_ops[0][0] == t:
            _, op = self.clint_ops.pop(0)
            off, size = op["off"], op["size"]
            if op["read"]:
                v = self._clint_r32(off)
                if size == 8:
                    v |= self._clint_r32(off + 4) << 32
                op["rd"].value = v
            else:
                mtime_w[off] = op["wdata"] & MASK32
                if size == 8:
                    mtime_w[off + 4] = op["wdata"] >> 32

        # PLIC 访问在 S(t) 上求值，变化在拍 t+5 结束时（= T+6）生效
        if self.plic_ops and self.plic_ops[0][0] == t:
            _, op = self.plic_ops.pop(0)
            off = op["off"]
            if op["read"]:
                if off == PLIC_CLAIM:
                    cid = select_claim(self.prio, self.en, self.pend)
                    op["rd"].value = cid
                    if cid:
                        self.plic_apply.append((t + 5, "claim", cid))
                else:
                    op["rd"].value = self._plic_r32(off)
            else:
                v = op["wdata"]
                if 4 <= off <= 4 * NSRC and off % 4 == 0:
                    self.plic_apply.append((t + 5, "prio", (off // 4, v & PRIO_MASK)))
                elif off == PLIC_ENABLE:
                    self.plic_apply.append((t + 5, "en", v & SRC_MASK))
                elif off == PLIC_THRESHOLD:
                    self.plic_apply.append((t + 5, "thr", v & PRIO_MASK))
                elif off == PLIC_CLAIM:
                    if 1 <= v <= NSRC and (self.en >> v) & 1:     # A-17
                        self.plic_apply.append((t + 5, "complete", v))
                # 其他偏移（含 pending、priority[0]）：写入无效

        new_prio = None
        new_en = self.en
        new_thr = self.thr
        if self.plic_apply and self.plic_apply[0][0] == t:
            _, kind, d = self.plic_apply.pop(0)
            if kind == "claim":
                claimed = 1 << d
            elif kind == "complete":
                completed = 1 << d
            elif kind == "prio":
                new_prio = d
            elif kind == "en":
                new_en = d
            elif kind == "thr":
                new_thr = d

        # 本拍的选通
        self._count_inc = False
        rd = None
        sw = None
        if read:
            rd = Read(t, addr)
            if addr == IDX_BUS_DATA:
                self._bus_access(t, True, 0, rd)
            else:
                rd.value = self.softreg_value(addr)
            self.resp.append((t + READ_LATENCY, rd))
        elif write:
            if addr == IDX_BUS_DATA:
                self._bus_access(t, False, wdata & MASK64, None)
            else:
                sw = (addr, wdata & MASK64)

        # ---- 下一拍的状态（全部由拍 t 的值算出）
        g = meip_of(self.prio, self.en, self.thr, self.pend)
        nxt_mtip = 1 if self.mtime >= self.mtimecmp else 0

        if (CLINT_MTIME in mtime_w) or (CLINT_MTIME + 4 in mtime_w):
            lo = mtime_w.get(CLINT_MTIME, self.mtime & MASK32)
            hi = mtime_w.get(CLINT_MTIME + 4, self.mtime >> 32)
            nxt_mtime = (hi << 32) | lo                 # A-10：本拍自增被写入取代
        else:
            nxt_mtime = (self.mtime + 1) & MASK64       # A-11
        if (CLINT_MTIMECMP in mtime_w) or (CLINT_MTIMECMP + 4 in mtime_w):
            lo = mtime_w.get(CLINT_MTIMECMP, self.mtimecmp & MASK32)
            hi = mtime_w.get(CLINT_MTIMECMP + 4, self.mtimecmp >> 32)
            self.mtimecmp = (hi << 32) | lo
        if CLINT_MSIP in mtime_w:
            self.msip = mtime_w[CLINT_MSIP] & 1
        self.mtime = nxt_mtime
        self.mtip = nxt_mtip

        # PLIC（A-14）
        pend, insvc, lvl = self.pend, self.insvc, self.lvl
        self.pend = ((pend & ~claimed) | (lvl & ~pend & ~insvc)) & SRC_MASK
        self.insvc = ((insvc | claimed) & ~completed) & SRC_MASK
        self.lvl = self.irq_lines & SRC_MASK
        if new_prio is not None:
            self.prio[new_prio[0]] = new_prio[1]
        self.en = new_en
        self.thr = new_thr
        self.meip = self.meip_s1
        self.meip_s1 = g

        # softreg 写（A-3）与 BUS_COUNT（A-2）
        if self._count_inc:
            self.bus_count = (self.bus_count + 1) & MASK64
        if sw is not None:
            a, v = sw
            if a == IDX_BUS_ADDR:
                self.bus_addr = v & MASK32
            elif a == IDX_BUS_SIZE:
                self.bus_size = v & 0xF
            elif a == IDX_IRQ_LINES:
                self.irq_lines = v & SRC_MASK
            # 其他索引写入无效

        self.t = t + 1
        return rd

    # ------------------------------------------------------------ 空闲快进
    def idle(self, k):
        """空闲 k 拍（无选通、rst_n 高）。在途访问逐拍走，静止后对 mtime 用闭式。"""
        while k > 0 and (not self.quiet() or self._unsettled()):
            self.step()
            k -= 1
        if k <= 0:
            return
        # 静止：只有 mtime 在走；MTIP(t) = [mtime(t-1) >= cmp]
        m_last = (self.mtime + k - 1) & MASK64
        self.mtip = 1 if m_last >= self.mtimecmp else 0
        self.mtime = (self.mtime + k) & MASK64
        self.t += k

    def _unsettled(self):
        """线电平、待处理、MEIP 流水是否还会在没有访问的情况下变化。"""
        if self.lvl != (self.irq_lines & SRC_MASK):
            return True
        nxt_pend = self.pend | (self.lvl & ~self.pend & ~self.insvc & SRC_MASK)
        if nxt_pend != self.pend:
            return True
        g = meip_of(self.prio, self.en, self.thr, self.pend)
        return self.meip_s1 != g or self.meip != g
