"""alu32 寄存器总线的 cocotb 驱动与检查器（spec/architecture.md A-1..A-9）。

每拍只等一个下降沿：下降沿前驱动的输入在其后的上升沿 E 被采样；等到下降沿时，读到的 reg_rvalid/reg_rdata
就是沿 E 之后那一拍的输出（A-5 的观察点）。然后按沿 E 采到的输入更新模型：
- rst_n=0（复位沿）：寄存器回到复位值，未应答的读全部丢弃，此拍要求 rvalid=0（A-1、A-3）；
- 否则读先按快照取期望（A-7：只含沿 < E 的写），写再生效（A-4）。
每个 rvalid=1 配最早的未应答读（不假定 L）；没有未应答读时的 rvalid 是多余脉冲（也抓住一次读给多拍 rvalid）；
未应答超过 1023 拍为超时。rvalid=0 时不看 reg_rdata（A-9）。
"""
from collections import deque

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

from alu_ref import (M32, M64, RESULT, RegFile, describe_result, opname)

TIMEOUT_CYCLES = 1023
REG_NAMES = {0: "OP_A", 1: "OP_B", 2: "OPCODE", 3: "RESULT", 4: "ID"}


def regname(addr):
    return REG_NAMES.get(addr, f"未定义地址 0x{addr:05x}")


class Bus:
    def __init__(self, dut, period_ps=10000, garbage=None):
        self.dut = dut
        self.period_ps = period_ps
        self.rf = RegFile()
        self.pending = deque()        # (接受沿, 地址, 期望, 快照 (a, b, op) 或 None, 字面期望或 None)
        self.edge = 0
        self.checking = False         # 第一次复位沿之前不检查
        self.lat = {}                 # 延迟 -> 次数
        self.issued = 0
        self.answered = 0
        self.dropped = 0
        self.compared_result = 0      # 比对过的 RESULT 读
        self.garbage = garbage        # 空闲拍在 addr/wdata 上放随机垃圾的 random.Random，或 None
        self.phase = ""
        self._drv = {}

    # ------------------------------------------------------------ 驱动
    def _set(self, name, value):
        if self._drv.get(name) != value:
            getattr(self.dut, name).value = value
            self._drv[name] = value

    async def begin(self, pre_cycles=2, reset_edges=3):
        """起时钟，rst_n=1 若干拍（不检查），再复位 reset_edges 个沿。"""
        for name in ("reg_read", "reg_write", "reg_addr", "reg_wdata"):
            self._set(name, 0)
        self._set("rst_n", 1)
        Clock(self.dut.clk, self.period_ps, unit="ps").start(start_high=False)
        for _ in range(pre_cycles):
            await self.step()
        for _ in range(reset_edges):
            await self.step(rst_n=0)

    def fail(self, msg):
        raise AssertionError(f"[{self.phase}] 沿 {self.edge}（{self.edge * self.period_ps / 1000:.1f} ns）：{msg}")

    async def step(self, rst_n=1, rd=None, wr=None, wdata=0):
        """一拍：rd 为读地址，或 wr/wdata 为写；都为 None 是空闲拍。"""
        if rd is not None:
            self._set("reg_write", 0)
            self._set("reg_read", 1)
            self._set("reg_addr", rd)
            if self.garbage is not None:              # 读的那一拍 reg_wdata 放随机值：读不应写入
                self._set("reg_wdata", self.garbage.getrandbits(64))
        elif wr is not None:
            self._set("reg_read", 0)
            self._set("reg_write", 1)
            self._set("reg_addr", wr)
            self._set("reg_wdata", wdata & M64)
        else:
            self._set("reg_read", 0)
            self._set("reg_write", 0)
            if self.garbage is not None:
                self._set("reg_addr", self.garbage.getrandbits(18))
                self._set("reg_wdata", self.garbage.getrandbits(64))
        self._set("rst_n", rst_n)

        await FallingEdge(self.dut.clk)
        self.edge += 1
        e = self.edge
        rv = int(self.dut.reg_rvalid.value)

        if rst_n == 0:                                   # 复位沿
            self.dropped += len(self.pending)
            self.pending.clear()
            self.rf.reset()
            self.checking = True
            if rv:
                self.fail("复位沿之后这一拍 reg_rvalid=1，期望 0（A-1/A-3：复位沿上的读被忽略、在途读被丢弃）")
            return

        rf = self.rf
        if rd is not None:
            if not self.checking:
                self.fail("台架错误：第一次复位之前发了读")
            snap = (rf.a, rf.b, rf.op) if rd == RESULT else None
            self.pending.append((e, rd, rf.read(rd), snap, self._lit))
            self._lit = None
            self.issued += 1
        if wr is not None:
            rf.write(wr, wdata)
        if not self.checking:
            return

        if rv:
            if not self.pending:
                self.fail("多余的 reg_rvalid=1：此时没有未应答的读（每次读只应有一拍 rvalid）")
            r, addr, exp, snap, lit = self.pending.popleft()
            got = int(self.dut.reg_rdata.value)
            lat = e - r
            self.lat[lat] = self.lat.get(lat, 0) + 1
            self.answered += 1
            if got != exp:
                self.fail(self._mismatch(r, addr, got, exp, snap, "参考模型"))
            if lit is not None and got != lit:
                self.fail(self._mismatch(r, addr, got, lit, snap, "约定的常数"))
            if addr == RESULT:
                self.compared_result += 1
        if self.pending and e - self.pending[0][0] >= TIMEOUT_CYCLES:
            r, addr = self.pending[0][0], self.pending[0][1]
            self.fail(f"沿 {r} 接受的读 {regname(addr)} 到沿 {e} 仍无 reg_rvalid（shell 要求 1023 个周期内应答）")

    def _mismatch(self, r, addr, got, exp, snap, what):
        s = (f"沿 {r} 接受的读 {regname(addr)}，沿 {self.edge} 应答（延迟 {self.edge - r}）："
             f"读到 0x{got:016x}，期望（{what}）0x{exp:016x}，差异位 0x{got ^ exp:016x}")
        if snap is not None:
            a, b, op = snap
            s += (f"；读时 OP_A=0x{a:08x} OP_B=0x{b:08x} OPCODE=0x{op:x}（{opname(op)}）；"
                  f"读到 {describe_result(got)}；期望 {describe_result(exp)}")
        return s

    # ------------------------------------------------------------ 事务
    _lit = None

    async def write(self, addr, data):
        await self.step(wr=addr, wdata=data)

    async def read(self, addr, lit=None):
        self._lit = lit
        await self.step(rd=addr)

    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def reset(self, edges, rd=None, wr=None, wdata=0):
        for _ in range(edges):
            await self.step(rst_n=0, rd=rd, wr=wr, wdata=wdata)

    async def drain(self):
        """空闲到所有读都已应答（或超时失败），再空闲 8 拍确认没有多余 rvalid；核对读的总账。"""
        n = 0
        while self.pending:
            await self.step()
            n += 1
            if n > TIMEOUT_CYCLES + 8:
                self.fail("台架错误：排空超过 1031 拍")
        await self.idle(8)
        if self.issued != self.answered + self.dropped:
            self.fail(f"读的总账不平：发出 {self.issued}，应答 {self.answered}，复位丢弃 {self.dropped}")
