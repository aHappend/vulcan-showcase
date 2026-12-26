"""rv32_exu 的总线台架：每拍只等一个 FallingEdge（下降沿前驱动输入，下降沿后读寄存器输出）。

时间约定：self.t 是已经过去的上升沿个数；step() 驱动的输入在第 self.t+1 个上升沿被采样，返回时 self.t 已加 1，
此时看到的 reg_rvalid/reg_rdata 是该沿之后那一拍的值（spec §2：沿 t 采样的读，在沿 t 之后那一拍 rvalid=1）。
读延迟 = 应答所在拍的沿号 − 采样沿号 + 1（spec 规定为 1）。
"""
from collections import deque

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

import rv32_model as m

M32 = m.M32
X0 = 0
INSTR, STATUS, COUNT, ILLCNT, RESULT, ID = 32, 33, 34, 35, 36, 37
ID_VALUE = 0x52563332
NAMES = {INSTR: "INSTR", STATUS: "STATUS", COUNT: "COUNT", ILLCNT: "ILLEGAL_COUNT", RESULT: "RESULT", ID: "ID"}
ST_IDLE, ST_BUSY, ST_DONE, ST_DONE_ILL = 0x0, 0x1, 0x2, 0x6
READ_TIMEOUT = 1023


def rname(a):
    if a < 32:
        return f"x{a}"
    return NAMES.get(a, f"reg[{a:#x}]")


class Bus:
    def __init__(self, dut, strict_latency=False, max_edges=None):
        self.dut = dut
        self.t = 0
        self.strict = strict_latency
        self.max_edges = max_edges
        self.pending = deque()      # (addr, 采样沿)
        self.responses = {}         # 采样沿 -> (addr, data, 延迟)
        self.lat_seen = set()
        self.cur = {}
        self.fe = FallingEdge(dut.clk)
        for n, v in (("rst_n", 0), ("reg_read", 0), ("reg_write", 0), ("reg_addr", 0), ("reg_wdata", 0)):
            getattr(dut, n).value = v
            self.cur[n] = v
        Clock(dut.clk, 10, unit="ns").start(start_high=False)

    def _drive(self, name, v):
        if self.cur[name] != v:
            getattr(self.dut, name).value = v
            self.cur[name] = v

    async def step(self, read=None, write=None, rst_n=1):
        """驱动一拍：read=索引，write=(索引, 64 位数据)。返回该沿号。"""
        self._drive("rst_n", rst_n)
        self._drive("reg_read", 1 if read is not None else 0)
        addr = read if read is not None else (write[0] if write is not None else self.cur["reg_addr"])
        if read is not None and write is not None and read != write[0]:
            raise ValueError("同一拍读写只能是同一索引（端口只有一个地址）")
        self._drive("reg_addr", addr)
        self._drive("reg_write", 1 if write is not None else 0)
        if write is not None:
            self._drive("reg_wdata", write[1])
        await self.fe
        self.t += 1
        edge = self.t
        if self.max_edges is not None and edge > self.max_edges:
            raise AssertionError(f"测试超出自带的时限 {self.max_edges} 拍（沿 {edge}）")
        if not rst_n:
            self.pending.clear()
        elif read is not None:
            self.pending.append((read, edge))
        rv = self.dut.reg_rvalid.value
        if not rv.is_resolvable:
            raise AssertionError(f"沿 {edge} 之后 reg_rvalid 不是 0/1：{rv}")
        rv = int(rv)
        if not rst_n:
            assert rv == 0, f"复位沿 {edge} 之后 reg_rvalid={rv}，spec §1 要求复位沿之后 rvalid=0"
        elif rv:
            if not self.pending:
                raise AssertionError(f"沿 {edge} 之后 reg_rvalid=1，但没有未应答的读（多余的 rvalid，spec §2 要求每次读恰好一拍）")
            a, e0 = self.pending.popleft()
            d = self.dut.reg_rdata.value
            if not d.is_resolvable:
                raise AssertionError(f"沿 {edge} 之后读 {rname(a)}（沿 {e0} 采样）的 reg_rdata 含 X/Z：{d}")
            d = int(d)
            lat = edge - e0 + 1
            self.lat_seen.add(lat)
            if self.strict and lat != 1:
                raise AssertionError(f"读 {rname(a)} 在沿 {e0} 采样，应答在沿 {edge} 之后那一拍，延迟 {lat} 拍；spec §2 要求恰好 1 拍")
            self.responses[e0] = (a, d, lat)
        if self.pending and edge - self.pending[0][1] >= READ_TIMEOUT:
            a, e0 = self.pending[0]
            raise AssertionError(f"读 {rname(a)}（沿 {e0} 采样）{READ_TIMEOUT} 拍内没有应答（reg_rvalid 一直为 0）")
        return edge

    async def write(self, addr, val):
        return await self.step(write=(addr, val))

    async def read_at(self, addr, write=None):
        """在下一个沿发出读，等应答。返回 (数据, 采样沿)。"""
        e = await self.step(read=addr, write=write)
        while e not in self.responses:
            await self.step()
        a, d, lat = self.responses.pop(e)
        assert a == addr
        return d, e

    async def read(self, addr):
        d, _ = await self.read_at(addr)
        return d

    async def idle(self, n):
        for _ in range(n):
            await self.step()

    async def reset(self, n=3):
        for _ in range(n):
            await self.step(rst_n=0)


def chk32(d, what):
    """读数高 32 位必须为 0；返回低 32 位。"""
    assert d >> 32 == 0, f"{what}: 读到 0x{d:016x}，spec §2 要求 reg_rdata[63:32]=0"
    return d


class Exu:
    """主机侧的寄存器模型 + 按 spec 的指令执行流程。"""

    def __init__(self, bus):
        self.bus = bus
        self.regs = [0] * 32
        self.count = 0
        self.ill = 0
        self.result = 0
        self.instr = 0
        self.n_exec = 0

    async def start(self, rst_cycles=3):
        await self.bus.reset(rst_cycles)
        self.count = self.ill = self.result = self.instr = 0

    async def set_reg(self, i, v, hi=0):
        await self.bus.write(i, ((hi & M32) << 32) | (v & M32))
        if i != 0:
            self.regs[i] = v & M32

    async def fill_regs(self, rng, values=None):
        for i in range(1, 32):
            v = values[i] if values is not None else rng.getrandbits(32)
            await self.set_reg(i, v)

    async def expect(self, addr, want, ctx=""):
        d, e = await self.bus.read_at(addr)
        chk32(d, f"{ctx} 读 {rname(addr)}（沿 {e}）")
        assert d == want, f"{ctx} 读 {rname(addr)}（沿 {e} 采样）得 0x{d:08x}，期望 0x{want:08x}"
        return d

    async def check_all_regs(self, ctx=""):
        for i in range(32):
            await self.expect(i, self.regs[i] if i else 0, ctx)

    def commit(self, ins):
        """一条被接受的指令完成：按 spec §3.1 更新模型。返回 (legal, rd, result)。"""
        legal, rd, res = m.execute(self.regs, ins)
        self.count = (self.count + 1) & M32
        self.instr = ins & M32
        if legal:
            self.result = res
            if rd:
                self.regs[rd] = res
        else:
            self.ill = (self.ill + 1) & M32
        self.n_exec += 1
        return legal, rd, res

    async def run(self, ins, ctx="", read_rd=True, read_result=True, max_poll=70):
        """写 INSTR，从 t0+1 起每拍读 STATUS 直到完成，再读 rd 和 RESULT。返回延迟 L（tc−t0）。"""
        ins &= M32
        legal, rd, res = m.execute(self.regs, ins)
        desc = m.disasm(ins)
        dd = m.decode(ins)
        if dd is not None:
            _, _, rs1, rs2, imm = dd
            desc += f" [x{rs1}=0x{self.regs[rs1]:08x}" + (
                f", x{rs2}=0x{self.regs[rs2]:08x}]" if rs2 is not None else f", imm={imm}]")
        t0 = await self.bus.write(INSTR, ins)
        lat = None
        for k in range(max_poll):
            d, e = await self.bus.read_at(STATUS)
            chk32(d, f"{ctx} {desc} 读 STATUS")
            if d == ST_BUSY:
                continue
            want = ST_DONE if legal else ST_DONE_ILL
            assert d == want, (f"{ctx} {desc}：沿 {e} 读 STATUS=0x{d:x}，期望 BUSY(0x1) 或完成 0x{want:x}"
                               f"（{'合法' if legal else '非法'}指令，接受沿 t0={t0}）")
            lat = e - 1 - t0
            break
        assert lat is not None, f"{ctx} {desc}：接受沿 t0={t0} 之后读了 {max_poll} 次 STATUS 仍为 BUSY（spec §4：L ≤ 64）"
        assert 1 <= lat <= 64, f"{ctx} {desc}：延迟 L={lat} 不在 spec §4 的 1..64 内（t0={t0}）"
        self.commit(ins)
        if read_rd:
            d, e = await self.bus.read_at(rd)
            chk32(d, f"{ctx} {desc} 读 x{rd}")
            want = self.regs[rd] if rd else 0
            if legal:
                assert d == want, (f"{ctx} {desc}：rd=x{rd} 读到 0x{d:08x}，期望 0x{want:08x}"
                                   f"（rs1 值、rs2/imm 见指令；参考模型结果 0x{res:08x}）")
            else:
                assert d == want, f"{ctx} 非法字 {desc}：其 rd 字段 x{rd} 被改成 0x{d:08x}，原值 0x{want:08x}"
        if read_result:
            await self.expect(RESULT, self.result, f"{ctx} {desc} 之后")
        return lat
