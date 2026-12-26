# Builder 的自测（不证明任何需求）：按 spec/architecture.md 写的逐拍参考模型 + spec 第 9 节的例子 + 随机序列。
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, Timer

TOP = "csr_m"
M32 = 0xFFFFFFFF
IMPL = {0x300, 0x301, 0x304, 0x305, 0x310, 0x340, 0x341, 0x342, 0x343, 0x344,
        0xB00, 0xB80, 0xB02, 0xB82, 0xC00, 0xC80, 0xC02, 0xC82,
        0xF11, 0xF12, 0xF13, 0xF14, 0xF15}


class Model:
    def __init__(self):
        self.reset()

    def reset(self):
        self.mie = 0; self.mpie = 0
        self.ie = 0          # 只有 bit3/7/11
        self.tvec = 0        # {BASE,0,MODE}
        self.scratch = 0; self.epc = 0; self.cause = 0; self.tval = 0
        self.cyc = 0; self.ins = 0

    def rd(self, a, ip):
        return {
            0x300: 0x1800 | (self.mpie << 7) | (self.mie << 3),
            0x301: 0x40001104, 0x304: self.ie, 0x305: self.tvec,
            0x340: self.scratch, 0x341: self.epc, 0x342: self.cause, 0x343: self.tval,
            0x344: ip,
            0xB00: self.cyc & M32, 0xC00: self.cyc & M32,
            0xB80: self.cyc >> 32, 0xC80: self.cyc >> 32,
            0xB02: self.ins & M32, 0xC02: self.ins & M32,
            0xB82: self.ins >> 32, 0xC82: self.ins >> 32,
        }.get(a, 0)

    def comb(self, i):
        ip = (i["meip"] << 11) | (i["mtip"] << 7) | (i["msip"] << 3)
        pend = ip & self.ie
        irq_pending = int(self.mie == 1 and pend != 0)
        cause = 0
        if irq_pending:
            cause = 11 if pend & 0x800 else 3 if pend & 0x8 else 7
        a = i["csr_addr"]
        rdata = self.rd(a, ip)
        writes = i["csr_op"] == 1 or not i["csr_src_zero"]
        illegal = int(bool(i["csr_valid"]) and (i["csr_op"] == 0 or a not in IMPL or
                                              (writes and (a >> 10) == 3)))
        irq_ok = i["irq_take"] and irq_pending
        base = self.tvec & ~3
        if irq_ok:
            rpc = (base + 4 * cause) & M32 if self.tvec & 1 else base
        elif i["exc_valid"]:
            rpc = base
        elif i["mret_valid"]:
            rpc = self.epc
        else:
            rpc = base
        return dict(csr_rdata=rdata, csr_illegal=illegal, irq_pending=irq_pending,
                    irq_cause=cause, redirect_pc=rpc, mstatus_mie=self.mie), writes, irq_ok

    def step(self, i):
        o, writes, irq_ok = self.comb(i)
        if not i["rst_n"]:
            self.reset(); return o
        if not i["en"]:
            return o
        a = i["csr_addr"]
        op = i["csr_op"]
        rd = o["csr_rdata"]
        wv = i["csr_operand"] if op == 1 else (rd | i["csr_operand"]) if op == 2 else (rd & ~i["csr_operand"] & M32)
        do_irq = irq_ok
        do_exc = i["exc_valid"] and not irq_ok
        do_mret = i["mret_valid"] and not irq_ok and not i["exc_valid"]
        do_wr = (i["csr_valid"] and not o["csr_illegal"] and writes and not irq_ok
                 and not i["exc_valid"] and not i["mret_valid"])
        cyc_w = do_wr and a in (0xB00, 0xB80)
        ins_w = do_wr and a in (0xB02, 0xB82)
        if do_irq or do_exc:
            self.mpie = self.mie; self.mie = 0
            if do_irq:
                self.epc = i["irq_pc"] & ~1; self.cause = 0x80000000 | o["irq_cause"]; self.tval = 0
            else:
                self.epc = i["exc_pc"] & ~1; self.cause = i["exc_cause"]; self.tval = i["exc_tval"]
        elif do_mret:
            self.mie = self.mpie; self.mpie = 1
        elif do_wr:
            if a == 0x300: self.mie = (wv >> 3) & 1; self.mpie = (wv >> 7) & 1
            elif a == 0x304: self.ie = wv & 0x888
            elif a == 0x305: self.tvec = wv & ~2 & M32
            elif a == 0x340: self.scratch = wv
            elif a == 0x341: self.epc = wv & ~1
            elif a == 0x342: self.cause = wv & 0x8000000F
            elif a == 0x343: self.tval = wv
            elif a == 0xB00: self.cyc = (self.cyc & ~M32) | wv
            elif a == 0xB80: self.cyc = (self.cyc & M32) | (wv << 32)
            elif a == 0xB02: self.ins = (self.ins & ~M32) | wv
            elif a == 0xB82: self.ins = (self.ins & M32) | (wv << 32)
        if not cyc_w:
            self.cyc = (self.cyc + 1) & ((1 << 64) - 1)
        if not ins_w and i["instret_inc"]:
            self.ins = (self.ins + 1) & ((1 << 64) - 1)
        return o


IN_NAMES = ["rst_n", "en", "csr_valid", "csr_addr", "csr_op", "csr_src_zero", "csr_operand",
            "exc_valid", "exc_cause", "exc_pc", "exc_tval", "irq_take", "irq_pc", "mret_valid",
            "meip", "mtip", "msip", "instret_inc"]


def idle(**kw):
    d = {n: 0 for n in IN_NAMES}
    d["rst_n"] = 1
    d["en"] = 1
    d.update(kw)
    return d


async def cycle(dut, m, i, check=True):
    for n in IN_NAMES:
        getattr(dut, n).value = i[n]
    await Timer(1, "ns")
    want = m.step(i)
    if check:
        for k, v in want.items():
            got = int(getattr(dut, k).value)
            assert got == v, f"{k}: got {got:#x} want {v:#x} inputs {i}"
    await RisingEdge(dut.clk)


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    m = Model()
    await RisingEdge(dut.clk)
    await cycle(dut, m, idle(rst_n=0, en=0), check=False)
    m.reset()
    return m


def csr(a, op, val, sz=None, **kw):
    if sz is None:
        sz = int(val == 0 and op != 1)
    return idle(csr_valid=1, csr_addr=a, csr_op=op, csr_operand=val, csr_src_zero=sz, **kw)


@cocotb.test()
async def test_examples(dut):
    m = await start(dut)
    # 9.1：复位后 mstatus=0x1800
    await cycle(dut, m, csr(0x300, 2, 0, sz=1))
    # 9.6：MIE=1，mtvec=0x200
    await cycle(dut, m, csr(0x300, 1, 0x8))
    await cycle(dut, m, csr(0x305, 1, 0x200))
    await cycle(dut, m, idle(exc_valid=1, exc_cause=2, exc_pc=0x103, exc_tval=0xBAD))
    await cycle(dut, m, idle(en=0, mret_valid=1, csr_addr=0x341))
    await cycle(dut, m, idle(mret_valid=1, csr_addr=0x300))
    await cycle(dut, m, idle(csr_addr=0x300))
    assert m.mie == 1 and m.mpie == 1
    # 9.5 向量
    await cycle(dut, m, csr(0x305, 1, 0x1001))
    await cycle(dut, m, csr(0x304, 1, 0x80))
    i = idle(en=0, irq_take=1, mtip=1, csr_valid=1, csr_addr=0xF11, csr_op=1)
    await cycle(dut, m, i)
    # 9.7 中断优先
    await cycle(dut, m, idle(mtip=1, irq_take=1, irq_pc=0x100, exc_valid=1, exc_cause=2, exc_pc=0x100,
                             csr_addr=0x342))
    assert m.cause == 0x80000007 and m.epc == 0x100
    # 9.8
    await cycle(dut, m, csr(0xB00, 1, M32))
    await cycle(dut, m, csr(0xB80, 1, 0))
    await cycle(dut, m, idle(csr_addr=0xB80))
    await cycle(dut, m, csr(0xB80, 1, 5))
    for _ in range(3):
        await cycle(dut, m, idle(csr_addr=0xB80))
    await cycle(dut, m, csr(0xB02, 1, M32))
    await cycle(dut, m, idle(instret_inc=1, csr_addr=0xB82))
    await cycle(dut, m, idle(csr_addr=0xC82))


@cocotb.test()
async def test_random(dut):
    rng = random.Random(1234)
    m = await start(dut)
    addrs = sorted(IMPL) + [0x320, 0x306, 0xC01, 0xB03, 0x7C0, 0x000, 0xFFF]
    interesting = [0, 1, 2, 3, 0x8, 0x80, 0x88, 0x800, 0x888, M32, 0xFFFFFFFE, 0x80000000, 0x7FFFFFFF]
    for n in range(20000):
        a = rng.choice(addrs)
        op = rng.randrange(4)
        v = rng.choice(interesting) if rng.random() < 0.5 else rng.getrandbits(32)
        i = idle(
            rst_n=int(rng.random() > 0.005),
            en=int(rng.random() > 0.2),
            csr_valid=int(rng.random() < 0.6), csr_addr=a, csr_op=op,
            csr_src_zero=int(rng.random() < 0.3), csr_operand=v,
            exc_valid=int(rng.random() < 0.08), exc_cause=rng.randrange(16),
            exc_pc=rng.getrandbits(32), exc_tval=rng.getrandbits(32),
            irq_take=int(rng.random() < 0.3), irq_pc=rng.getrandbits(32),
            mret_valid=int(rng.random() < 0.08),
            meip=int(rng.random() < 0.3), mtip=int(rng.random() < 0.3), msip=int(rng.random() < 0.3),
            instret_inc=int(rng.random() < 0.5))
        await cycle(dut, m, i)
