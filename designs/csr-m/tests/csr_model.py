"""csr_m 的周期级参考模型，按 spec/architecture.md 第 3-8a 节独立编写（不看 RTL）。

用法：每拍先用 outputs(inp) 取本拍的组合输出（本拍存储状态 + 本拍输入），
再用 step(inp) 推进到下一拍（即该拍结束的上升沿）。inp 是端口名到整数的 dict。
"""

M32 = 0xFFFFFFFF
M64 = (1 << 64) - 1

MISA = 0x40001104

# 已实现地址（spec 第 3 节，共 23 个）
IMPL = (0x300, 0x301, 0x304, 0x305, 0x310, 0x340, 0x341, 0x342, 0x343, 0x344,
        0xB00, 0xB80, 0xB02, 0xB82, 0xC00, 0xC80, 0xC02, 0xC82,
        0xF11, 0xF12, 0xF13, 0xF14, 0xF15)
IMPL_SET = frozenset(IMPL)

OP_RW, OP_RS, OP_RC = 1, 2, 3

IDLE = dict(rst_n=1, en=1, csr_valid=0, csr_addr=0, csr_op=0, csr_src_zero=1,
            csr_operand=0, exc_valid=0, exc_cause=0, exc_pc=0, exc_tval=0,
            irq_take=0, irq_pc=0, mret_valid=0, meip=0, mtip=0, msip=0,
            instret_inc=0)

INPUTS = tuple(IDLE.keys())
OUTPUTS = ("csr_rdata", "csr_illegal", "irq_pending", "irq_cause",
           "redirect_pc", "mstatus_mie")


class CsrModel:
    def __init__(self, mvendorid=0, marchid=0, mimpid=0, mhartid=0, mtvec_reset=0):
        self.ids = {0xF11: mvendorid, 0xF12: marchid, 0xF13: mimpid, 0xF14: mhartid}
        self.mtvec_reset = mtvec_reset
        self.known = False          # 第一次复位之前状态未知
        self.reset()
        self.known = False

    # ---------------------------------------------------------------- 状态
    def reset(self):
        self.mie_b = 0              # mstatus.MIE
        self.mpie = 0               # mstatus.MPIE
        self.mie_reg = 0            # mie，只有 bit3/7/11
        self.tvec_base = (self.mtvec_reset >> 2) & 0x3FFFFFFF
        self.tvec_mode = self.mtvec_reset & 1
        self.mscratch = 0
        self.mepc = 0               # bit0 恒 0
        self.mcause = 0             # {INT, 27'b0, CODE[3:0]}
        self.mtval = 0
        self.mcycle = 0
        self.minstret = 0
        self.known = True

    def snapshot(self):
        return (self.mie_b, self.mpie, self.mie_reg, self.tvec_base, self.tvec_mode,
                self.mscratch, self.mepc, self.mcause, self.mtval, self.mcycle,
                self.minstret)

    # ---------------------------------------------------------------- 读出
    def mstatus(self):
        return 0x1800 | (self.mpie << 7) | (self.mie_b << 3)

    def mtvec(self):
        return (self.tvec_base << 2) | self.tvec_mode

    @staticmethod
    def mip(inp):
        return ((inp["meip"] & 1) << 11) | ((inp["mtip"] & 1) << 7) | ((inp["msip"] & 1) << 3)

    def read(self, addr, inp):
        a = addr & 0xFFF
        if a == 0x300: return self.mstatus()
        if a == 0x301: return MISA
        if a == 0x304: return self.mie_reg
        if a == 0x305: return self.mtvec()
        if a == 0x310: return 0
        if a == 0x340: return self.mscratch
        if a == 0x341: return self.mepc
        if a == 0x342: return self.mcause
        if a == 0x343: return self.mtval
        if a == 0x344: return self.mip(inp)
        if a in (0xB00, 0xC00): return self.mcycle & M32
        if a in (0xB80, 0xC80): return self.mcycle >> 32
        if a in (0xB02, 0xC02): return self.minstret & M32
        if a in (0xB82, 0xC82): return self.minstret >> 32
        if a in self.ids: return self.ids[a] & M32
        if a == 0xF15: return 0
        return 0

    # ---------------------------------------------------------------- 组合
    @staticmethod
    def writes(inp):
        return inp["csr_op"] == OP_RW or not inp["csr_src_zero"]

    def illegal(self, inp):
        if not inp["csr_valid"]:
            return 0
        a = inp["csr_addr"] & 0xFFF
        if inp["csr_op"] == 0:
            return 1
        if a not in IMPL_SET:
            return 1
        if self.writes(inp) and (a >> 10) == 3:
            return 1
        return 0

    def pending_cause(self, inp):
        e = (self.mie_reg >> 11) & 1 & inp["meip"]
        s = (self.mie_reg >> 3) & 1 & inp["msip"]
        t = (self.mie_reg >> 7) & 1 & inp["mtip"]
        pend = self.mie_b & (e | s | t)
        if not pend:
            return 0, 0
        return 1, (11 if e else 3 if s else 7)

    def wv(self, inp):
        rd = self.read(inp["csr_addr"], inp)
        op = inp["csr_op"]
        x = inp["csr_operand"] & M32
        if op == OP_RW: return x
        if op == OP_RS: return rd | x
        return rd & ~x & M32

    def outputs(self, inp):
        pend, cause = self.pending_cause(inp)
        irq_ok = inp["irq_take"] and pend
        base = (self.tvec_base << 2) & M32
        if irq_ok:
            red = (base + 4 * cause) & M32 if self.tvec_mode else base
        elif inp["exc_valid"]:
            red = base
        elif inp["mret_valid"]:
            red = self.mepc
        else:
            red = base
        return dict(csr_rdata=self.read(inp["csr_addr"], inp),
                    csr_illegal=self.illegal(inp),
                    irq_pending=pend, irq_cause=cause,
                    redirect_pc=red, mstatus_mie=self.mie_b)

    # 本拍是哪种生效事件：'irq' 'exc' 'mret' 'wr' 或 None（spec 第 5 节）
    def event(self, inp):
        if not (inp["rst_n"] and inp["en"]):
            return None
        pend, _ = self.pending_cause(inp)
        irq_ok = inp["irq_take"] and pend
        if irq_ok: return "irq"
        if inp["exc_valid"]: return "exc"
        if inp["mret_valid"]: return "mret"
        if inp["csr_valid"] and not self.illegal(inp) and self.writes(inp):
            return "wr"
        return None

    # ---------------------------------------------------------------- 时序
    def step(self, inp):
        if not inp["rst_n"]:
            self.reset()
            return
        if not inp["en"]:
            return
        ev = self.event(inp)
        _, cause = self.pending_cause(inp)
        wa = inp["csr_addr"] & 0xFFF
        wv = self.wv(inp) if ev == "wr" else None
        if ev in ("irq", "exc"):
            self.mpie = self.mie_b
            self.mie_b = 0
            if ev == "irq":
                self.mepc = inp["irq_pc"] & M32 & ~1
                self.mcause = 0x80000000 | cause
                self.mtval = 0
            else:
                self.mepc = inp["exc_pc"] & M32 & ~1
                self.mcause = inp["exc_cause"] & 0xF
                self.mtval = inp["exc_tval"] & M32
        elif ev == "mret":
            self.mie_b = self.mpie
            self.mpie = 1
        elif ev == "wr":
            if wa == 0x300:
                self.mie_b = (wv >> 3) & 1
                self.mpie = (wv >> 7) & 1
            elif wa == 0x304:
                self.mie_reg = wv & 0x888
            elif wa == 0x305:
                self.tvec_base = (wv >> 2) & 0x3FFFFFFF
                self.tvec_mode = wv & 1
            elif wa == 0x340:
                self.mscratch = wv
            elif wa == 0x341:
                self.mepc = wv & ~1 & M32
            elif wa == 0x342:
                self.mcause = wv & 0x8000000F
            elif wa == 0x343:
                self.mtval = wv
            # 0x301/0x310/0x344 写入合法但被忽略；计数器见下
        # 计数器（spec 第 7 节）
        if ev == "wr" and wa == 0xB00:
            self.mcycle = (self.mcycle & ~M32 & M64) | wv
        elif ev == "wr" and wa == 0xB80:
            self.mcycle = (wv << 32) | (self.mcycle & M32)
        else:
            self.mcycle = (self.mcycle + 1) & M64
        if ev == "wr" and wa == 0xB02:
            self.minstret = (self.minstret & ~M32 & M64) | wv
        elif ev == "wr" and wa == 0xB82:
            self.minstret = (wv << 32) | (self.minstret & M32)
        elif inp["instret_inc"]:
            self.minstret = (self.minstret + 1) & M64
