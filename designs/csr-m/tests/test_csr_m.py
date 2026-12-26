"""csr_m 的 cocotb 测试（Verifier，按合同和 spec/architecture.md 写，只经端口驱动和观察）。

每个测试都用 Bench：每拍在上升沿后驱动全部输入，在下降沿读全部 6 个输出，
与 csr_model.CsrModel（按 spec 独立写的参考模型）逐位比较；此外每个测试还有
按 spec 字面值写的定向检查（不经模型），防止模型本身写错。
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

from csr_model import (CsrModel, IDLE, IMPL, IMPL_SET, INPUTS, OUTPUTS,
                       OP_RW, OP_RS, OP_RC, M32, M64, MISA)

TOP = "csr_m"

# 可写的存储 CSR（不含计数器），以及各自的写入掩码 -> 读出值
WR_CSRS = (0x300, 0x304, 0x305, 0x340, 0x341, 0x342, 0x343)
CNT_ADDRS = (0xB00, 0xB80, 0xB02, 0xB82)
SHADOW = {0xC00: 0xB00, 0xC80: 0xB80, 0xC02: 0xB02, 0xC82: 0xB82}


def field(addr, v):
    """spec 第 3 节：把写入值 v 存入 addr 后应读出的值（字面规则，不用模型）。"""
    v &= M32
    if addr == 0x300: return 0x1800 | (v & 0x88)
    if addr == 0x304: return v & 0x888
    if addr == 0x305: return v & ~2 & M32
    if addr == 0x340: return v
    if addr == 0x341: return v & ~1 & M32
    if addr == 0x342: return v & 0x8000000F
    if addr == 0x343: return v
    if addr in CNT_ADDRS: return v
    raise ValueError(addr)


def illegal_rule(valid, addr, op, src_zero):
    """spec 第 4 节的非法判定，逐字写出。"""
    if not valid:
        return 0
    writes = (op == OP_RW) or (not src_zero)
    return int(op == 0 or addr not in IMPL_SET or (writes and (addr >> 10) == 3))


def irq_rule(mie_b, mie_reg, meip, mtip, msip):
    e = (mie_reg >> 11) & meip & 1
    s = (mie_reg >> 3) & msip & 1
    t = (mie_reg >> 7) & mtip & 1
    if not (mie_b and (e or s or t)):
        return 0, 0
    return 1, (11 if e else 3 if s else 7)


def fmt_inp(inp):
    keys = [k for k in INPUTS if inp[k] != IDLE[k] or k in ("rst_n", "en")]
    return ", ".join(f"{k}={inp[k]:#x}" for k in keys)


class Bench:
    def __init__(self, dut, tag):
        self.dut = dut
        self.tag = tag
        self.m = CsrModel()
        self.cyc = 0
        self.lines = dict(meip=0, mtip=0, msip=0)
        self.last = {}
        self.checks = 0
        self.sigs = {k: getattr(dut, k) for k in INPUTS}
        self.outs = {k: getattr(dut, k) for k in OUTPUTS}

    async def start(self):
        Clock(self.dut.clk, 10, unit="ns").start()
        for k in INPUTS:
            self.sigs[k].value = IDLE[k]
            self.last[k] = IDLE[k]
        await RisingEdge(self.dut.clk)

    def fail(self, msg):
        raise AssertionError(f"[{self.tag}] 第 {self.cyc} 拍（{self.cyc * 10} ns 起）：{msg}")

    async def step(self, **kw):
        inp = dict(IDLE)
        inp.update(self.lines)
        inp.update(kw)
        for k, v in inp.items():
            if self.last.get(k) != v:
                self.sigs[k].value = v
                self.last[k] = v
        await FallingEdge(self.dut.clk)
        got = {}
        for o in OUTPUTS:
            val = self.outs[o].value
            if not val.is_resolvable:
                if self.m.known:
                    self.fail(f"{o} 不可解析（{val}）；输入 {fmt_inp(inp)}")
                got[o] = None
                continue
            got[o] = int(val)
        if self.m.known:
            exp = self.m.outputs(inp)
            for o in OUTPUTS:
                if got[o] != exp[o]:
                    self.fail(f"{o} = {got[o]:#x}，参考模型期望 {exp[o]:#x}；"
                              f"输入 {fmt_inp(inp)}；模型 mstatus={self.m.mstatus():#x} "
                              f"mie={self.m.mie_reg:#x} mtvec={self.m.mtvec():#x} "
                              f"mepc={self.m.mepc:#x} mcause={self.m.mcause:#x} "
                              f"mcycle={self.m.mcycle:#x} minstret={self.m.minstret:#x}")
            self.checks += 1
        self.m.step(inp)
        await RisingEdge(self.dut.clk)
        self.cyc += 1
        self.got = got
        return got

    # ---------------- 便利操作 ----------------
    def expect(self, got, want, what):
        if got != want:
            f = (lambda v: f"{v:#x}") if isinstance(want, int) and isinstance(got, int) else repr
            self.fail(f"{what}：读到 {f(got)}，期望 {f(want)}")

    async def reset(self, n=2, junk=True):
        for _ in range(n):
            kw = dict(rst_n=0)
            if junk:
                kw.update(rand_inp(en_p=0.5))
                kw["rst_n"] = 0
            await self.step(**kw)
        self.lines = dict(meip=0, mtip=0, msip=0)

    async def read(self, addr, en=0, **kw):
        """CSRRS rd, csr, x0（合法的只读访问；未实现地址则 illegal）。en 默认 0：状态不动。"""
        g = await self.step(csr_valid=1, csr_addr=addr, csr_op=OP_RS, csr_src_zero=1,
                            csr_operand=0, en=en, **kw)
        return g["csr_rdata"]

    async def peek(self, addr, en=0, **kw):
        """csr_valid=0 的被动读（spec 第 4 节：csr_rdata 任何时候都给出）。"""
        g = await self.step(csr_addr=addr, en=en, **kw)
        return g["csr_rdata"]

    async def csr(self, addr, op, operand, src_zero=0, en=1, **kw):
        return await self.step(csr_valid=1, csr_addr=addr, csr_op=op,
                               csr_src_zero=src_zero, csr_operand=operand & M32, en=en, **kw)

    async def write(self, addr, val, en=1, **kw):
        return await self.csr(addr, OP_RW, val, src_zero=0, en=en, **kw)

    async def set_cnt(self, lo_addr, value):
        """把 64 位计数器置为 value：先写低半，再写高半（写的那一拍不自增）。"""
        await self.write(lo_addr, value & M32)
        await self.write(lo_addr | 0x080, value >> 32)

    async def read_cnt(self, lo_addr):
        lo = await self.read(lo_addr)
        hi = await self.read(lo_addr | 0x080)
        return (hi << 32) | lo

    async def readout(self):
        """en=0 下读出全部 23 个已实现地址，返回 dict。"""
        return {a: await self.read(a) for a in IMPL}

    async def preload(self, rng=random):
        vals = {}
        for a in WR_CSRS:
            v = rng.getrandbits(32)
            await self.write(a, v)
            vals[a] = field(a, v)
        await self.set_cnt(0xB00, rng.getrandbits(64))
        await self.set_cnt(0xB02, rng.getrandbits(64))
        return vals


def rand_inp(en_p=0.8, req_p=0.25, addrs=None):
    """一拍的随机输入（rst_n=1）。"""
    if addrs is None:
        addrs = IMPL
    r = random.random
    inp = dict(rst_n=1, en=int(r() < en_p))
    inp["csr_valid"] = int(r() < 0.6)
    a = random.choice(addrs) if r() < 0.85 else random.getrandbits(12)
    inp["csr_addr"] = a
    inp["csr_op"] = random.choice((0, 1, 2, 2, 3, 3, 1))
    inp["csr_src_zero"] = int(r() < 0.3)
    inp["csr_operand"] = 0 if inp["csr_src_zero"] and r() < 0.7 else (
        random.getrandbits(32) if r() < 0.6 else random.getrandbits(5))
    inp["exc_valid"] = int(r() < req_p)
    inp["exc_cause"] = random.getrandbits(4)
    inp["exc_pc"] = random.getrandbits(32)
    inp["exc_tval"] = random.getrandbits(32)
    inp["irq_take"] = int(r() < 0.4)
    inp["irq_pc"] = random.getrandbits(32)
    inp["mret_valid"] = int(r() < req_p)
    inp["meip"] = int(r() < 0.4)
    inp["mtip"] = int(r() < 0.4)
    inp["msip"] = int(r() < 0.4)
    inp["instret_inc"] = int(r() < 0.5)
    return inp


async def new_bench(dut, tag):
    b = Bench(dut, tag)
    await b.start()
    await b.reset(n=3)
    return b


RESET_VALUES = {0x300: 0x1800, 0x301: MISA, 0x304: 0, 0x305: 0, 0x310: 0, 0x340: 0,
                0x341: 0, 0x342: 0, 0x343: 0, 0x344: 0, 0xB00: 0, 0xB80: 0, 0xB02: 0,
                0xB82: 0, 0xC00: 0, 0xC80: 0, 0xC02: 0, 0xC82: 0, 0xF11: 0, 0xF12: 0,
                0xF13: 0, 0xF14: 0, 0xF15: 0}


# =====================================================================
@cocotb.test()
async def test_csr_map(dut):
    """CSR_MAP：复位值、写全 1/全 0/花样后的回读、只读和常数 CSR、4096 个地址的读出。"""
    b = await new_bench(dut, "test_csr_map")
    # 1. 复位后第一拍起读到复位值（en=0，计数器不动）
    for a in IMPL:
        got = await b.read(a)
        b.expect(got, RESET_VALUES[a], f"复位值 csr[{a:#05x}]")
        if b.got["csr_illegal"]:
            b.fail(f"复位后 CSRRS x0 读 {a:#05x} 报了非法")
    b.expect(b.got["mstatus_mie"], 0, "复位后 mstatus_mie")
    # spec 9.1：复位后第一拍 en=1 -> 下一拍 mcycle=1
    await b.reset(n=1)
    await b.step(en=1)
    b.expect(await b.read(0xB00), 1, "spec 9.1：复位后一拍 en=1 后 mcycle")
    # 2. 每个可写 CSR：写全 1、全 0、两种花样，读回按字段规则
    for a in WR_CSRS + CNT_ADDRS:
        for v in (M32, 0, 0xA5A5A5A5, 0x5A5A5A5A, M32, 0):
            await b.write(a, v)
            b.expect(await b.read(a), field(a, v), f"写 {v:#010x} 到 csr[{a:#05x}] 后读回")
        await b.write(a, M32)
        b.expect(await b.read(a), field(a, M32), f"写全 1 到 csr[{a:#05x}] 后读回")
    # mstatus 写全 1 后 mstatus_mie 为 1；MPP 恒为 11
    await b.write(0x300, M32)
    b.expect(await b.read(0x300), 0x1888, "mstatus 写全 1")
    b.expect(b.got["mstatus_mie"], 1, "mstatus 写全 1 后 mstatus_mie")
    await b.write(0x300, 0)
    b.expect(await b.read(0x300), 0x1800, "mstatus 写 0：MPP 恒读 11")
    b.expect(b.got["mstatus_mie"], 0, "mstatus 写 0 后 mstatus_mie")
    # 计数器两半互不影响：写低半全 1 后高半不变
    await b.write(0xB80, 0x12345678)
    await b.write(0xB00, M32)
    b.expect(await b.read(0xB80), 0x12345678, "写 mcycle 低半后高半")
    b.expect(await b.read(0xC80), 0x12345678, "cycleh 影子")
    # 3. 写入合法但被忽略：misa、mstatush、mip（各用 RW/RS/RC 全 1）
    for a, want in ((0x301, MISA), (0x310, 0)):
        for op in (OP_RW, OP_RS, OP_RC):
            g = await b.csr(a, op, M32)
            if g["csr_illegal"]:
                b.fail(f"op {op} 写 csr[{a:#05x}] 报了非法（应合法、被忽略）")
            b.expect(await b.read(a), want, f"op {op} 写全 1 后 csr[{a:#05x}]")
        await b.write(a, 0)
        b.expect(await b.read(a), want, f"写 0 后 csr[{a:#05x}]")
    for lines in ((0, 0, 0), (1, 1, 1), (1, 0, 0), (0, 1, 0), (0, 0, 1)):
        b.lines = dict(meip=lines[0], mtip=lines[1], msip=lines[2])
        want = (lines[0] << 11) | (lines[1] << 7) | (lines[2] << 3)
        g = await b.write(0x344, M32 if lines[0] else 0)
        if g["csr_illegal"]:
            b.fail("CSRRW mip 报了非法（应合法、被忽略）")
        b.expect(g["csr_rdata"], want, f"写 mip 那一拍读 mip（线 {lines}）")
        b.expect(await b.read(0x344), want, f"写 mip 后读 mip（线 {lines}）")
    b.lines = dict(meip=0, mtip=0, msip=0)
    # 4. ID 寄存器和 mconfigptr：读参数值（默认 0），CSRRS/CSRRC x0 合法
    for a in (0xF11, 0xF12, 0xF13, 0xF14, 0xF15):
        for op in (OP_RS, OP_RC):
            g = await b.csr(a, op, 0, src_zero=1)
            if g["csr_illegal"]:
                b.fail(f"op {op} x0 读 csr[{a:#05x}] 报了非法")
            b.expect(g["csr_rdata"], 0, f"csr[{a:#05x}] 读出参数默认值")
        g = await b.write(a, M32)
        b.expect(g["csr_illegal"], 1, f"CSRRW 只读 csr[{a:#05x}] 应报非法")
        b.expect(await b.read(a), 0, f"非法写后 csr[{a:#05x}]")
    # 5. 预置互不相同的值，扫 4096 个地址（csr_valid=0 的被动读），未实现地址读 0
    vals = await b.preload()
    for a in range(4096):
        got = await b.peek(a)
        if a in vals:
            b.expect(got, vals[a], f"地址扫描 csr[{a:#05x}]")
        elif a not in IMPL_SET:
            b.expect(got, 0, f"未实现地址 {a:#05x} 读出")
    b.expect(await b.read(0x301), MISA, "扫描后 misa")


# =====================================================================
@cocotb.test()
async def test_csr_ops(dut):
    """CSR_OPS：六种 CSR 指令（含 x0 和 uimm=0），读出为执行前的值，写入按 Zicsr 语义。"""
    b = await new_bench(dut, "test_csr_ops")
    ops = ((OP_RW, "CSRRW"), (OP_RS, "CSRRS"), (OP_RC, "CSRRC"))
    # 1. mscratch 上的六种指令
    for _ in range(40):
        for op, name in ops:
            for imm in (0, 1):
                p = random.getrandbits(32)
                await b.write(0x340, p)
                x = random.getrandbits(5) | 1 if imm else random.getrandbits(32) | 0x10000
                g = await b.csr(0x340, op, x, src_zero=0)
                b.expect(g["csr_rdata"], p, f"{name}{'I' if imm else ''} 读出执行前的值")
                want = x if op == OP_RW else (p | x) if op == OP_RS else (p & ~x & M32)
                b.expect(await b.read(0x340), want,
                         f"{name}{'I' if imm else ''} mscratch={p:#x} 源={x:#x} 之后")
                # x0 / uimm=0
                p2 = random.getrandbits(32) | 1
                await b.write(0x340, p2)
                g = await b.csr(0x340, op, 0, src_zero=1)
                b.expect(g["csr_rdata"], p2, f"{name}{'I' if imm else ''} x0 读出执行前的值")
                want = 0 if op == OP_RW else p2
                b.expect(await b.read(0x340), want,
                         f"{name}{'I' if imm else ''} 源为 x0/uimm=0 之后（RW 写 0，RS/RC 不写）")
    # 2. 源寄存器非 x0 但值为 0 的 CSRRS 也算写：mcycle 那一拍不自增
    await b.set_cnt(0xB00, 0x100)
    await b.csr(0xB00, OP_RS, 0, src_zero=0)
    b.expect(await b.read_cnt(0xB00), 0x100, "CSRRS mcycle, rs1(≠x0)=0：算写，不自增")
    await b.csr(0xB00, OP_RS, 0, src_zero=1)
    b.expect(await b.read_cnt(0xB00), 0x101, "CSRRS mcycle, x0：不写，照常自增")
    await b.csr(0xB00, OP_RC, 0, src_zero=1)
    b.expect(await b.read_cnt(0xB00), 0x102, "CSRRC mcycle, x0：不写，照常自增")
    # 3. 写后紧接一拍读（下一条指令看到新值）
    for a in WR_CSRS:
        v = random.getrandbits(32)
        await b.write(a, v)
        g = await b.csr(a, OP_RS, 0, src_zero=1, en=1)
        b.expect(g["csr_rdata"], field(a, v), f"写 csr[{a:#05x}] 后紧接一拍的读出")
    # 4. 只读地址的 CSRRS/CSRRC x0 合法，读出与对应 CSR 相同
    await b.set_cnt(0xB00, 0x0000000A_FFFFFFF0)
    await b.set_cnt(0xB02, 0x00000003_00000077)
    for a in (0xC00, 0xC80, 0xC02, 0xC82, 0xF11, 0xF14, 0xF15):
        for op in (OP_RS, OP_RC):
            g = await b.csr(a, op, 0, src_zero=1, en=0)
            b.expect(g["csr_illegal"], 0, f"op {op} x0 读只读 csr[{a:#05x}] 应合法")
            if a in SHADOW:
                ref = await b.read(SHADOW[a])
                b.expect(g["csr_rdata"], ref, f"影子 csr[{a:#05x}] 与机器计数器")
    # 5. 每个可写 CSR 上随机的六种指令序列（en=1，模型逐拍比较）
    addrs = WR_CSRS + CNT_ADDRS + (0x301, 0x310, 0x344)
    for _ in range(1500):
        a = random.choice(addrs)
        op = random.choice((OP_RW, OP_RS, OP_RC))
        sz = int(random.random() < 0.25)
        x = 0 if sz else (random.getrandbits(5) if random.random() < 0.3 else random.getrandbits(32))
        b.lines = dict(meip=random.getrandbits(1), mtip=random.getrandbits(1), msip=random.getrandbits(1))
        await b.csr(a, op, x, src_zero=sz, instret_inc=random.getrandbits(1))
    b.lines = dict(meip=0, mtip=0, msip=0)
    for a in IMPL:
        await b.read(a)


# =====================================================================
@cocotb.test()
async def test_csr_illegal(dut):
    """CSR_ILLEGAL：4096 地址 x 4 种 op x src_zero 穷举；非法时什么都不写，计数器照常计数。"""
    b = await new_bench(dut, "test_csr_illegal")
    vals = await b.preload()
    before = await b.readout()
    c0 = await b.read_cnt(0xB00)
    i0 = await b.read_cnt(0xB02)
    n_en = 0
    n_inc = 0
    n_illegal = 0
    for a in range(4096):
        for op in range(4):
            for sz in (0, 1):
                want = illegal_rule(1, a, op, sz)
                operand = 0 if sz else (random.getrandbits(32) | 1)
                if want:
                    inc = random.getrandbits(1)
                    g = await b.csr(a, op, operand, src_zero=sz, en=1, instret_inc=inc)
                    n_en += 1
                    n_inc += inc
                    n_illegal += 1
                else:
                    g = await b.csr(a, op, operand, src_zero=sz, en=0)
                if g["csr_illegal"] != want:
                    b.fail(f"csr_illegal={g['csr_illegal']}，期望 {want}：addr={a:#05x} "
                           f"op={op:02b} src_zero={sz}")
                if a not in IMPL_SET and g["csr_rdata"] != 0:
                    b.fail(f"未实现地址 {a:#05x} 读出 {g['csr_rdata']:#x}，期望 0")
    after = await b.readout()
    for a in IMPL:
        if a in (0xB00, 0xB80, 0xB02, 0xB82, 0xC00, 0xC80, 0xC02, 0xC82):
            continue
        b.expect(after[a], before[a], f"{n_illegal} 次非法访问后 csr[{a:#05x}] 应不变")
    b.expect(await b.read_cnt(0xB00), (c0 + n_en) & M64,
             f"非法访问的 {n_en} 个 en=1 拍里 mcycle 照常计数")
    b.expect(await b.read_cnt(0xB02), (i0 + n_inc) & M64,
             f"非法访问的拍里 minstret 照常计数（{n_inc} 次 instret_inc）")
    # csr_valid=0 时 csr_illegal 恒 0
    for _ in range(300):
        g = await b.step(csr_valid=0, csr_addr=random.getrandbits(12), csr_op=random.getrandbits(2),
                         csr_src_zero=random.getrandbits(1), csr_operand=random.getrandbits(32),
                         en=random.getrandbits(1))
        b.expect(g["csr_illegal"], 0, "csr_valid=0 时 csr_illegal")
    # spec 9.9 和 9.5：en=0 时也报；与异常同拍也报（异常照常进入）
    g = await b.write(0xF14, M32, en=0)
    b.expect(g["csr_illegal"], 1, "en=0 时 CSRRW mhartid 也报非法")
    g = await b.csr(0xF11, OP_RW, 5, en=0)
    b.expect(g["csr_illegal"], 1, "spec 9.5：en=0 时 CSRRW mvendorid 报非法")
    g = await b.csr(0xF14, OP_RS, 0, src_zero=1)
    b.expect(g["csr_illegal"], 0, "CSRRS x0 mhartid 合法")
    g = await b.csr(0xC00, OP_RS, 0, src_zero=0)
    b.expect(g["csr_illegal"], 1, "CSRRS cycle, rs1≠x0 非法（即使值为 0）")
    for op in range(4):
        g = await b.csr(0x320, op, 0, src_zero=1)
        b.expect(g["csr_illegal"], 1, f"mcountinhibit 0x320 op={op} 非法")
    g = await b.csr(0x340, 0, 0x1234, src_zero=0)
    b.expect(g["csr_illegal"], 1, "csr_op=00 非法")
    m0 = await b.read(0x340)
    g = await b.csr(0xF14, OP_RW, 0, exc_valid=1, exc_cause=2, exc_pc=0x400, exc_tval=7)
    b.expect(g["csr_illegal"], 1, "与异常同拍的 CSRRW mhartid 仍报非法")
    b.expect(await b.read(0x342), 2, "同拍异常照常进入：mcause")
    b.expect(await b.read(0x340), m0, "mscratch 不变")
    # 非法访问不写任何 CSR：随机地址和值的非法访问后，抽读
    for _ in range(400):
        while True:
            a = random.getrandbits(12)
            op = random.getrandbits(2)
            sz = random.getrandbits(1)
            if illegal_rule(1, a, op, sz):
                break
        await b.csr(a, op, random.getrandbits(32) if not sz else 0, src_zero=sz)
        await b.read(random.choice(IMPL))


# =====================================================================
@cocotb.test()
async def test_trap_entry(dut):
    """TRAP_ENTRY：异常码 0-15 x 两种 mtvec 模式 x 进入前 MIE 0/1。"""
    b = await new_bench(dut, "test_trap_entry")
    await b.write(0x304, 0)
    for mode in (0, 1):
        base = (random.getrandbits(30) << 2) | 0x100
        base &= M32
        await b.write(0x305, base | mode)
        b.expect(await b.read(0x305), base | mode, "mtvec 读回")
        for code in range(16):
            for mie_b in (0, 1):
                mpie = random.getrandbits(1)
                await b.write(0x300, (mie_b << 3) | (mpie << 7))
                scratch = random.getrandbits(32)
                await b.write(0x340, scratch)
                pc = random.getrandbits(32) | (code & 1)     # 奇数 pc 也测
                tval = random.getrandbits(32)
                g = await b.step(exc_valid=1, exc_cause=code, exc_pc=pc, exc_tval=tval,
                                 csr_addr=0x300)
                b.expect(g["redirect_pc"], base, f"异常 {code}、mode {mode} 的跳转地址（BASE）")
                b.expect(g["mstatus_mie"], mie_b, "陷阱那一拍 mstatus_mie 仍为写前值")
                tag = f"异常 {code}（mode {mode}，进入前 MIE={mie_b}）后"
                b.expect(await b.read(0x341), pc & ~1 & M32, f"{tag} mepc")
                b.expect(b.got["mstatus_mie"], 0, f"{tag} mstatus_mie")
                b.expect(await b.read(0x342), code, f"{tag} mcause")
                b.expect(await b.read(0x343), tval, f"{tag} mtval")
                b.expect(await b.read(0x300), 0x1800 | (mie_b << 7), f"{tag} mstatus（MPIE=原 MIE，MIE=0，MPP=11）")
                b.expect(await b.read(0x305), base | mode, f"{tag} mtvec 不变")
                b.expect(await b.read(0x340), scratch, f"{tag} mscratch 不变")
    # 边界 pc/tval
    for pc, tval in ((0xFFFFFFFF, 0xFFFFFFFF), (0, 0), (1, 0x80000000), (0xFFFFFFFE, 1)):
        await b.step(exc_valid=1, exc_cause=15, exc_pc=pc, exc_tval=tval)
        b.expect(await b.read(0x341), pc & ~1 & M32, f"exc_pc={pc:#x} 后 mepc")
        b.expect(await b.read(0x343), tval, f"exc_tval={tval:#x} 后 mtval")
        b.expect(await b.read(0x342), 15, "mcause=15，最高位 0")
    # 连续两拍异常：第二个的 MPIE 取第一个之后的 MIE=0
    await b.write(0x300, 0x8)
    await b.step(exc_valid=1, exc_cause=3, exc_pc=0x10, exc_tval=1)
    await b.step(exc_valid=1, exc_cause=5, exc_pc=0x20, exc_tval=2)
    b.expect(await b.read(0x300), 0x1800, "连续两拍异常后 mstatus（MPIE=0）")
    b.expect(await b.read(0x341), 0x20, "连续两拍异常后 mepc 取第二个")
    b.expect(await b.read(0x342), 5, "连续两拍异常后 mcause")
    # 异常压下同拍的 MRET 和 CSR 写；irq_take=1 但不可接受时异常照常
    await b.write(0x300, 0x8)
    await b.write(0x340, 0x11111111)
    await b.step(exc_valid=1, exc_cause=11, exc_pc=0x300, exc_tval=9, mret_valid=1,
                 csr_valid=1, csr_addr=0x340, csr_op=OP_RW, csr_src_zero=0, csr_operand=0x22222222)
    b.expect(await b.read(0x340), 0x11111111, "与异常同拍的 CSR 写应被丢弃")
    b.expect(await b.read(0x300), 0x1880, "与异常同拍的 MRET 不生效（MIE=0，MPIE=1）")
    await b.write(0x300, 0x8)
    await b.write(0x304, 0)
    b.lines = dict(meip=1, mtip=1, msip=1)
    g = await b.step(exc_valid=1, exc_cause=4, exc_pc=0x500, exc_tval=3, irq_take=1, irq_pc=0x900)
    b.expect(g["irq_pending"], 0, "mie=0 时 irq_pending")
    b.expect(await b.read(0x342), 4, "irq_take=1 但不可接受：异常照常进入，mcause")
    b.expect(await b.read(0x341), 0x500, "irq_take=1 但不可接受：mepc 取 exc_pc")
    b.lines = dict(meip=0, mtip=0, msip=0)
    # 随机：异常和其他请求混合（en=1）
    for _ in range(600):
        inp = rand_inp(en_p=1.0, req_p=0.4)
        await b.step(**inp)


# =====================================================================
@cocotb.test()
async def test_irq_accept(dut):
    """IRQ_ACCEPT：MIE x mie(8) x 中断线(8) 全部组合；接受后的 CSR；中断优先于异常；mip 直通。"""
    b = await new_bench(dut, "test_irq_accept")
    await b.write(0x305, 0x40000000)
    for mie_b in (0, 1):
        for en_bits in range(8):
            mie_reg = ((en_bits & 4) << 9) | ((en_bits & 2) << 6) | ((en_bits & 1) << 3)
            for lv in range(8):
                meip, mtip, msip = (lv >> 2) & 1, (lv >> 1) & 1, lv & 1
                await b.write(0x342, 0x5)              # 哨兵
                await b.write(0x343, 0xDEADBEEF)
                await b.write(0x304, mie_reg)
                await b.write(0x300, mie_b << 3)
                b.lines = dict(meip=meip, mtip=mtip, msip=msip)
                pend, cause = irq_rule(mie_b, mie_reg, meip, mtip, msip)
                g = await b.step(csr_addr=0x344, en=0)
                tag = f"MIE={mie_b} mie={mie_reg:#05x} 线(meip,mtip,msip)=({meip},{mtip},{msip})"
                b.expect(g["irq_pending"], pend, f"{tag}：irq_pending")
                b.expect(g["irq_cause"], cause, f"{tag}：irq_cause")
                b.expect(g["csr_rdata"], (meip << 11) | (mtip << 7) | (msip << 3), f"{tag}：mip 读出")
                with_exc = random.getrandbits(1)
                ipc = random.getrandbits(32)
                g = await b.step(irq_take=1, irq_pc=ipc, exc_valid=with_exc, exc_cause=2,
                                 exc_pc=0x1234, exc_tval=0x77)
                b.lines = dict(meip=0, mtip=0, msip=0)
                mc = await b.read(0x342)
                if pend:
                    b.expect(mc, 0x80000000 | cause, f"{tag}：接受中断后 mcause"
                             f"{'（同拍异常应被丢弃）' if with_exc else ''}")
                    b.expect(await b.read(0x343), 0, f"{tag}：接受中断后 mtval")
                    b.expect(await b.read(0x341), ipc & ~1 & M32, f"{tag}：接受中断后 mepc=irq_pc")
                    b.expect(await b.read(0x300), 0x1880, f"{tag}：接受中断后 mstatus")
                    b.expect(b.got["mstatus_mie"], 0, f"{tag}：接受中断后 mstatus_mie")
                elif with_exc:
                    b.expect(mc, 2, f"{tag}：不可接受时 irq_take 被忽略，异常进入")
                    b.expect(await b.read(0x341), 0x1234, f"{tag}：异常的 mepc")
                else:
                    b.expect(mc, 0x5, f"{tag}：不可接受时 irq_take 被忽略，mcause 不变")
                    b.expect(await b.read(0x300), mie_b << 3 | 0x1800, f"{tag}：mstatus 不变")
    # spec 9.2：mip 直通、与 en 无关；en=0 的 irq_take 不生效
    await b.write(0x300, 0x8)
    await b.write(0x304, 0x800)
    await b.write(0x342, 0x3)
    b.lines = dict(meip=1, mtip=0, msip=0)
    g = await b.step(csr_addr=0x344, irq_take=1, irq_pc=0x700, en=0)
    b.expect(g["csr_rdata"], 0x800, "9.2：meip 变 1 那一拍 mip")
    b.expect(g["irq_pending"], 1, "9.2：irq_pending")
    b.expect(g["irq_cause"], 11, "9.2：irq_cause")
    b.expect(await b.read(0x342), 0x3, "9.2：en=0 的 irq_take 不生效，mcause 不变")
    await b.step(irq_take=1, irq_pc=0x700, en=1)
    b.expect(await b.read(0x342), 0x8000000B, "9.2：en=1 的 irq_take 生效")
    b.expect(b.got["mstatus_mie"], 0, "9.2：中断后 MIE=0")
    b.lines = dict(meip=0, mtip=0, msip=0)
    g = await b.step(csr_addr=0x344, en=0)
    b.expect(g["csr_rdata"], 0, "9.2：meip 变回 0 那一拍 mip")
    # spec 9.3：同拍写 MIE/mie，标志按写前状态
    await b.write(0x300, 0)
    await b.write(0x304, 0x800)
    b.lines = dict(meip=1, mtip=0, msip=0)
    g = await b.csr(0x300, OP_RS, 8, src_zero=0)
    b.expect(g["irq_pending"], 0, "9.3：CSRRSI mstatus,8 那一拍 irq_pending（写前）")
    g = await b.step(en=0)
    b.expect(g["irq_pending"], 1, "9.3：下一拍 irq_pending")
    await b.write(0x304, 0)
    await b.write(0x342, 0x9)
    g = await b.write(0x304, 0x800, irq_take=1, irq_pc=0x40)
    b.expect(g["irq_pending"], 0, "9.3：mie=0 写 0x800 那一拍 irq_pending")
    g = await b.step(csr_addr=0x304, en=0)
    b.expect(g["irq_pending"], 1, "9.3：下一拍 irq_pending")
    b.expect(g["csr_rdata"], 0x800, "9.3：irq_take 被忽略，CSR 写生效")
    b.expect(await b.read(0x342), 0x9, "9.3：未进陷阱")
    # spec 9.4
    await b.write(0x304, 0x888)
    await b.write(0x300, 0)
    b.lines = dict(meip=1, mtip=0, msip=0)
    g = await b.step(en=0)
    b.expect(g["irq_pending"], 0, "9.4：MIE=0")
    b.expect(g["irq_cause"], 0, "9.4：标志 0 时 irq_cause")
    await b.write(0x300, 8)
    b.lines = dict(meip=0, mtip=1, msip=1)
    g = await b.step(en=0)
    b.expect(g["irq_pending"], 1, "9.4：msip=mtip=1")
    b.expect(g["irq_cause"], 3, "9.4：MSI 高于 MTI")
    # spec 9.7：中断优先于异常
    await b.write(0x304, 0x080)
    b.lines = dict(meip=0, mtip=1, msip=0)
    await b.step(irq_take=1, irq_pc=0x100, exc_valid=1, exc_cause=2, exc_pc=0x100, exc_tval=0x55)
    b.lines = dict(meip=0, mtip=0, msip=0)
    b.expect(await b.read(0x342), 0x80000007, "9.7：mcause")
    b.expect(await b.read(0x341), 0x100, "9.7：mepc")
    b.expect(await b.read(0x343), 0, "9.7：mtval")
    # 中断压下同拍 MRET
    await b.write(0x300, 0x88)                     # MIE=1，MPIE=1：中断得 0x1880，MRET 得 0x1888
    b.lines = dict(meip=0, mtip=1, msip=0)
    await b.step(irq_take=1, irq_pc=0x204, mret_valid=1)
    b.lines = dict(meip=0, mtip=0, msip=0)
    b.expect(await b.read(0x300), 0x1880, "中断压下同拍 MRET：mstatus")
    b.expect(await b.read(0x342), 0x80000007, "中断压下同拍 MRET：mcause")
    b.expect(await b.read(0x341), 0x204, "中断压下同拍 MRET：mepc")
    # mip 随线逐拍变化
    for _ in range(64):
        lv = random.getrandbits(3)
        b.lines = dict(meip=lv >> 2, mtip=(lv >> 1) & 1, msip=lv & 1)
        g = await b.peek(0x344, en=random.getrandbits(1))
        b.expect(g, ((lv >> 2) << 11) | (((lv >> 1) & 1) << 7) | ((lv & 1) << 3), "mip 逐拍跟随中断线")
    b.lines = dict(meip=0, mtip=0, msip=0)
    # 随机：中断线、mie、MIE、irq_take 混合
    for _ in range(800):
        inp = rand_inp(en_p=0.9, req_p=0.2, addrs=(0x300, 0x304, 0x344, 0x342, 0x341))
        await b.step(**inp)


# =====================================================================
@cocotb.test()
async def test_mtvec_vector(dut):
    """MTVEC_VECTOR：两种模式、多种 BASE（含回绕），三种中断和异常的跳转地址。"""
    b = await new_bench(dut, "test_mtvec_vector")
    bases = (0x0, 0x1000, 0x80000000, 0xFFFFFFF0, 0xFFFFFFFC, (random.getrandbits(30) << 2))
    irqs = ((11, 0x800, "meip"), (3, 0x008, "msip"), (7, 0x080, "mtip"))
    for base in bases:
        for wmode in (0, 1, 2, 3):           # 写 2 得直接模式，写 3 得向量模式
            mode = wmode & 1
            await b.write(0x305, base | wmode)
            b.expect(await b.read(0x305), base | mode, f"mtvec 写 {base | wmode:#x} 后读回（bit1 恒 0）")
            for cause, bit, line in irqs:
                await b.write(0x304, bit)
                await b.write(0x300, 0x8)
                b.lines = dict(meip=0, mtip=0, msip=0)
                b.lines[line] = 1
                want = (base + 4 * cause) & M32 if mode else base
                g = await b.step(irq_take=1, irq_pc=0x88, en=0)
                b.expect(g["redirect_pc"], want, f"mode {mode} BASE {base:#x} 中断 {cause}（en=0）跳转地址")
                g = await b.step(irq_take=1, irq_pc=0x88, exc_valid=random.getrandbits(1))
                b.expect(g["redirect_pc"], want, f"mode {mode} BASE {base:#x} 中断 {cause} 跳转地址")
                b.expect(await b.read(0x342), 0x80000000 | cause, "中断已进入")
                b.lines = dict(meip=0, mtip=0, msip=0)
            for code in (0, 2, 3, 7, 11, 15):
                g = await b.step(exc_valid=1, exc_cause=code, exc_pc=0x44, exc_tval=0)
                b.expect(g["redirect_pc"], base, f"mode {mode} BASE {base:#x} 异常 {code} 跳转到 BASE")
            # 中断可接受但核未接受（irq_take=0）时的异常：BASE
            await b.write(0x304, 0x800)
            await b.write(0x300, 0x8)
            b.lines = dict(meip=1, mtip=0, msip=0)
            g = await b.step(exc_valid=1, exc_cause=1, exc_pc=0x48)
            b.expect(g["redirect_pc"], base, f"mode {mode}：irq_take=0 时的异常跳转到 BASE")
            b.lines = dict(meip=0, mtip=0, msip=0)
            g = await b.step(en=0)
            b.expect(g["redirect_pc"], base, f"mode {mode}：无请求时 redirect_pc=BASE")
            await b.write(0x341, 0x12345678)
            g = await b.step(mret_valid=1, en=0)
            b.expect(g["redirect_pc"], 0x12345678, f"mode {mode}：MRET 请求时 redirect_pc=mepc")
    # spec 9.5
    await b.write(0x305, 0x1001)
    await b.write(0x304, 0x080)
    await b.write(0x300, 0x8)
    await b.write(0x342, 0x1)
    b.lines = dict(meip=0, mtip=1, msip=0)
    g = await b.step(irq_take=1, irq_pc=0x300, en=0, csr_valid=1, csr_addr=0xF11, csr_op=OP_RW,
                     csr_src_zero=0, csr_operand=1)
    b.expect(g["irq_pending"], 1, "9.5：irq_pending")
    b.expect(g["irq_cause"], 7, "9.5：irq_cause")
    b.expect(g["redirect_pc"], 0x101C, "9.5：en=0 时 redirect_pc")
    b.expect(g["csr_illegal"], 1, "9.5：csr_illegal")
    b.lines = dict(meip=0, mtip=0, msip=0)
    b.expect(await b.read(0x342), 0x1, "9.5：en=0 状态不变")


# =====================================================================
@cocotb.test()
async def test_mret(dut):
    """MRET：MIE<-MPIE、MPIE<-1、MPP=11、返回地址 mepc；陷阱后紧接 MRET；优先级。"""
    b = await new_bench(dut, "test_mret")
    await b.write(0x305, 0x200)
    for mie_b in (0, 1):
        for mpie in (0, 1):
            for _ in range(4):
                epc = random.getrandbits(32)
                await b.write(0x341, epc)
                await b.write(0x300, (mie_b << 3) | (mpie << 7))
                await b.write(0x342, 0x8000000B)
                g = await b.step(mret_valid=1)
                b.expect(g["redirect_pc"], epc & ~1 & M32, "MRET 那一拍 redirect_pc=mepc")
                b.expect(g["mstatus_mie"], mie_b, "MRET 那一拍 mstatus_mie 为写前值")
                tag = f"MRET（MIE={mie_b}，MPIE={mpie}）后"
                b.expect(await b.read(0x300), 0x1880 | (mpie << 3), f"{tag} mstatus")
                b.expect(b.got["mstatus_mie"], mpie, f"{tag} mstatus_mie")
                b.expect(await b.read(0x341), epc & ~1 & M32, f"{tag} mepc 不变")
                b.expect(await b.read(0x342), 0x8000000B, f"{tag} mcause 不变")
    # spec 9.6 的表（en=0 的 MRET 请求不生效）
    for t1_en in (0, 1):
        await b.write(0x305, 0x200)
        await b.write(0x300, 0x8)                  # MIE=1，MPIE=0
        g = await b.step(exc_valid=1, exc_cause=2, exc_pc=0x103, exc_tval=0xBAD, csr_addr=0x300)
        b.expect(g["redirect_pc"], 0x200, "9.6 第 t 拍 redirect_pc")
        b.expect((g["mstatus_mie"], (g["csr_rdata"] >> 7) & 1), (1, 0), "9.6 第 t 拍 MIE/MPIE")
        g = await b.step(mret_valid=1, en=t1_en, csr_addr=0x300)
        b.expect(g["redirect_pc"], 0x102, f"9.6 第 t+1 拍（en={t1_en}）redirect_pc=mepc")
        b.expect((g["mstatus_mie"], (g["csr_rdata"] >> 7) & 1), (0, 1), "9.6 第 t+1 拍 MIE/MPIE")
        if t1_en == 0:
            g = await b.step(mret_valid=1, csr_addr=0x300)
            b.expect(g["redirect_pc"], 0x102, "9.6 第 t+2 拍 redirect_pc")
            b.expect((g["mstatus_mie"], (g["csr_rdata"] >> 7) & 1), (0, 1), "9.6 第 t+2 拍 MIE/MPIE")
        g = await b.step(csr_addr=0x300)
        b.expect(g["redirect_pc"], 0x200, "9.6 MRET 之后一拍 redirect_pc")
        b.expect((g["mstatus_mie"], (g["csr_rdata"] >> 7) & 1), (1, 1),
                 f"9.6 MRET 之后 MIE/MPIE（t+1 en={t1_en}）")
        b.expect(await b.read(0x341), 0x102, "9.6 mepc")
        b.expect(await b.read(0x342), 2, "9.6 mcause")
        b.expect(await b.read(0x343), 0xBAD, "9.6 mtval")
    # 中断进入后紧接一拍 MRET：MIE 恢复为 1
    await b.write(0x304, 0x008)
    await b.write(0x300, 0x8)
    b.lines = dict(meip=0, mtip=0, msip=1)
    await b.step(irq_take=1, irq_pc=0x3F1)
    b.lines = dict(meip=0, mtip=0, msip=0)
    g = await b.step(mret_valid=1)
    b.expect(g["redirect_pc"], 0x3F0, "中断后紧接 MRET 的返回地址")
    b.expect(await b.read(0x300), 0x1888, "中断后紧接 MRET 的 mstatus")
    # MRET 压下同拍的 CSR 写；被异常压下
    await b.write(0x300, 0x80)
    await b.write(0x340, 0xAAAA)
    await b.step(mret_valid=1, csr_valid=1, csr_addr=0x340, csr_op=OP_RW, csr_src_zero=0,
                 csr_operand=0xBBBB)
    b.expect(await b.read(0x340), 0xAAAA, "与 MRET 同拍的 CSR 写被丢弃")
    b.expect(await b.read(0x300), 0x1888, "MRET 生效")
    await b.write(0x300, 0x80)
    await b.step(mret_valid=1, csr_valid=1, csr_addr=0x300, csr_op=OP_RW, csr_src_zero=0,
                 csr_operand=0)
    b.expect(await b.read(0x300), 0x1888, "与 MRET 同拍的 mstatus 写被丢弃")
    await b.write(0x300, 0x80)
    await b.step(mret_valid=1, exc_valid=1, exc_cause=1, exc_pc=0x60)
    b.expect(await b.read(0x300), 0x1800, "被异常压下的 MRET 不生效")
    # 连续的陷阱/MRET 序列（en=1，每拍随机）
    for _ in range(300):
        for kind in random.sample(("exc", "irq", "mret", "mret", "wr"), 3):
            kw = {}
            if kind == "exc":
                kw = dict(exc_valid=1, exc_cause=random.getrandbits(4), exc_pc=random.getrandbits(32),
                          exc_tval=random.getrandbits(32))
            elif kind == "irq":
                b.lines = dict(meip=random.getrandbits(1), mtip=random.getrandbits(1), msip=1)
                kw = dict(irq_take=1, irq_pc=random.getrandbits(32))
            elif kind == "mret":
                kw = dict(mret_valid=1)
            else:
                a = random.choice((0x300, 0x304, 0x341))
                kw = dict(csr_valid=1, csr_addr=a, csr_op=random.choice((1, 2, 3)), csr_src_zero=0,
                          csr_operand=random.getrandbits(32))
            kw.setdefault("csr_addr", random.choice((0x300, 0x341, 0x342)))
            await b.step(**kw)
        b.lines = dict(meip=0, mtip=0, msip=0)


# =====================================================================
@cocotb.test()
async def test_counters(dut):
    """COUNTERS：mcycle/minstret 64 位计数、进位、回绕、两半写入、只读影子。"""
    b = await new_bench(dut, "test_counters")
    # 复位后逐拍计数（被动读，en=1）
    order = (0xB00, 0xC00, 0xB80, 0xC80)
    for k in range(40):
        a = order[k % 4]
        got = await b.peek(a, en=1)
        b.expect(got, k if a in (0xB00, 0xC00) else 0, f"复位后第 {k} 拍 csr[{a:#05x}]")
    inc = 0
    for k in range(60):
        r = random.getrandbits(1)
        a = (0xB02, 0xC02)[k % 2]
        got = await b.peek(a, en=1, instret_inc=r)
        b.expect(got, inc, f"minstret 第 {k} 拍")
        inc += r
    # en=0 的拍不计数
    c = await b.read_cnt(0xB00)
    for _ in range(10):
        await b.step(en=0, instret_inc=1)
    b.expect(await b.read_cnt(0xB00), c, "en=0 的 10 拍 mcycle 不变")
    # 低半向高半进位、64 位回绕（mcycle）
    for start in (0x00000000_FFFFFFFA, 0x12345678_FFFFFFFD, 0xFFFFFFFF_FFFFFFFC, 0x7FFFFFFF_FFFFFFFF):
        await b.set_cnt(0xB00, start)
        for k in range(8):
            want = (start + k) & M64
            lo = await b.peek(0xB00 if k % 2 else 0xC00, en=1)
            b.expect(lo, want & M32, f"mcycle 从 {start:#x} 起第 {k} 拍低半")
        for k in range(8):
            want = (start + 8 + k) & M64
            hi = await b.peek(0xB80 if k % 2 else 0xC80, en=1)
            b.expect(hi, want >> 32, f"mcycle 从 {start:#x} 起第 {8 + k} 拍高半")
    # minstret 进位和回绕
    for start in (0x00000000_FFFFFFFE, 0xFFFFFFFF_FFFFFFFF, 0x0000ABCD_FFFFFFFF):
        await b.set_cnt(0xB02, start)
        got = await b.read_cnt(0xB02)
        b.expect(got, start, "minstret 两半写入后读回")
        for k in range(3):
            await b.step(instret_inc=1)
        b.expect(await b.read_cnt(0xB02), (start + 3) & M64, f"minstret 从 {start:#x} 起 3 次退休后")
        b.expect(await b.read_cnt(0xC02), (start + 3) & M64, "instret/instreth 影子")
    # spec 9.8
    await b.set_cnt(0xB00, 0x00000000_FFFFFFFF)
    await b.write(0xB80, 5)
    b.expect(await b.peek(0xB80, en=1), 5, "9.8：写 mcycleh=5 后一拍高半")
    b.expect(await b.peek(0xB00, en=0), 0, "9.8：第 t+2 拍低半（0x6_0000_0000）")
    b.expect(await b.read(0xB80), 6, "9.8：第 t+2 拍高半")
    await b.set_cnt(0xB00, 0x00000000_FFFFFFFF)
    await b.write(0xB80, 5)
    b.expect(await b.read_cnt(0xB00), 0x00000005_FFFFFFFF, "9.8：写 mcycleh 那一拍不自增")
    await b.set_cnt(0xB02, 0x00000000_FFFFFFFF)
    await b.step(instret_inc=1)
    b.expect(await b.read_cnt(0xB02), 0x00000001_00000000, "9.8：minstret 进位")
    await b.set_cnt(0xB00, 0x50)
    await b.write(0xB00, 7, exc_valid=1, exc_cause=2, exc_pc=0, exc_tval=0)
    b.expect(await b.read_cnt(0xB00), 0x51, "9.8：被异常压下的 mcycle 写，mcycle 照常加 1")
    # 写 minstret 的那一拍即使 instret_inc=1 也不自增；mcycle 照常
    await b.set_cnt(0xB00, 0x1000)
    await b.write(0xB02, 0x99, instret_inc=1)
    b.expect(await b.read(0xB02), 0x99, "写 minstret 那一拍 instret_inc=1 不自增")
    b.expect(await b.read(0xB00), 0x1001, "写 minstret 时 mcycle 照常加 1")
    await b.write(0xB80, 0x0, instret_inc=1)
    b.expect(await b.read(0xB02), 0x9A, "写 mcycleh 时 minstret 照常计数")
    # en=0 的计数器写不生效
    c = await b.read_cnt(0xB00)
    await b.write(0xB00, 0xABCDEF, en=0)
    await b.write(0xB82, 0xABCDEF, en=0)
    b.expect(await b.read_cnt(0xB00), c, "en=0 的 mcycle 写不生效")
    # 影子只读：写 cycle 报非法、无效果
    c = await b.read_cnt(0xB00)
    g = await b.write(0xC00, 0x1234, en=0)
    b.expect(g["csr_illegal"], 1, "CSRRW cycle 非法")
    for a, m in SHADOW.items():
        b.expect(await b.read(a), await b.read(m), f"影子 csr[{a:#05x}] 与 csr[{m:#05x}]")
    # 随机：计数器读写和 en、instret_inc 混合
    for _ in range(800):
        inp = rand_inp(en_p=0.7, req_p=0.1, addrs=tuple(CNT_ADDRS) + tuple(SHADOW))
        await b.step(**inp)


# =====================================================================
@cocotb.test()
async def test_en_hold(dut):
    """EN_HOLD：en=0 的拍里任何请求都不改变状态（含计数器）；en=1 恢复标准行为；复位不看 en。"""
    b = await new_bench(dut, "test_en_hold")
    await b.preload()
    await b.write(0x300, 0x88)
    await b.write(0x304, 0x888)
    before = await b.readout()
    # en=0 下 400 拍随机请求（CSR 写、异常、中断接受、MRET、instret_inc）
    for _ in range(400):
        inp = rand_inp(en_p=0.0, req_p=0.4)
        await b.step(**inp)
    b.lines = dict(meip=0, mtip=0, msip=0)
    after = await b.readout()
    for a in IMPL:
        b.expect(after[a], before[a], f"en=0 的 400 拍随机请求后 csr[{a:#05x}] 应不变")
    # en=0 下每种请求各一次，再读出
    b.lines = dict(meip=1, mtip=1, msip=1)
    g = await b.step(en=0, irq_take=1, irq_pc=0x123)
    b.expect(g["irq_pending"], 1, "en=0：标志照常给出")
    await b.step(en=0, exc_valid=1, exc_cause=7, exc_pc=0x456, exc_tval=1)
    await b.step(en=0, mret_valid=1)
    await b.write(0x340, ~before[0x340] & M32, en=0)
    await b.write(0x300, 0, en=0)
    await b.step(en=0, instret_inc=1)
    b.lines = dict(meip=0, mtip=0, msip=0)
    after = await b.readout()
    for a in IMPL:
        b.expect(after[a], before[a], f"en=0 的各种请求后 csr[{a:#05x}] 应不变")
    # en=1：同样的请求生效
    c = await b.read_cnt(0xB00)
    await b.write(0x340, 0x0F0F0F0F)
    b.expect(await b.read(0x340), 0x0F0F0F0F, "en=1 的 CSR 写生效")
    b.expect(await b.read_cnt(0xB00), (c + 1) & M64, "en=1 的一拍 mcycle 加 1")
    await b.step(exc_valid=1, exc_cause=7, exc_pc=0x456, exc_tval=1)
    b.expect(await b.read(0x342), 7, "en=1 的异常生效")
    await b.step(mret_valid=1)
    b.expect(await b.read(0x300), 0x1888, "en=1 的 MRET 生效")
    # 复位不看 en：rst_n=0 且 en=0 也复位
    await b.step(rst_n=0, en=0)
    for a in IMPL:
        b.expect(await b.read(a), RESET_VALUES[a], f"en=0 时复位：csr[{a:#05x}]")
    # 随机混合 en（含偶尔的复位），模型逐拍比较
    for k in range(3000):
        inp = rand_inp(en_p=0.5, req_p=0.25)
        if random.random() < 0.004:
            inp["rst_n"] = 0
        await b.step(**inp)
