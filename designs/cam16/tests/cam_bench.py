"""cam16 的寄存器总线台架（cocotb 2）：逐拍驱动 softreg 总线，逐拍检查 reg_rvalid / reg_rdata。

每拍：下降沿驱动本拍的输入（reg_read、reg_write、reg_addr、reg_wdata、rst_n），ReadOnly 读输出
（下一个上升沿 k 采到的 reg_rvalid / reg_rdata：rst_n 的组合门控也在其中），再按沿 k 的语义更新参考模型：
- rst_n=0：要求 reg_rvalid=0；模型复位，在途的读全部丢弃（之后再出现的 rvalid 都算多余）；本拍的读写忽略。
- rst_n=1：rvalid=1 时配最早的未应答读，检查 1 ≤ 延迟 ≤ 16 与读数；没有未应答读却 rvalid=1 是错误；
  最早的未应答读到第 16 拍还没应答也是错误。本拍的读按沿 k 之前的模型状态记下期望值，然后写在沿 k 生效。
"""
from collections import deque

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly

import cam_model as cm

MAX_LAT = 16


class BusError(AssertionError):
    pass


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.m = cm.CamRegs()
        self.cyc = 0
        self.pending = deque()
        self.lats = set()
        self.reads_issued = 0
        self.reads_checked = 0
        self.reads_dropped = 0
        self.ctx = ""
        self._drv = {}
        self.rvalid_cycles = []  # 可选记录：每个 rvalid 的拍号
        self.record_rvalid = False

    def _set(self, name, v):
        if self._drv.get(name) != v:
            getattr(self.dut, name).value = v
            self._drv[name] = v

    async def start(self, reset_cycles=4):
        for n in ("reg_read", "reg_write", "reg_addr", "reg_wdata"):
            self._set(n, 0)
        self._set("rst_n", 0)
        Clock(self.dut.clk, 10, unit="ns").start()
        await FallingEdge(self.dut.clk)
        for _ in range(reset_cycles):
            await self.step(rst_n=0)

    async def step(self, rd=0, wr=0, addr=0, wdata=0, rst_n=1, mask=cm.M64):
        d = self.dut
        self._set("rst_n", rst_n)
        self._set("reg_read", rd)
        self._set("reg_write", wr)
        if rd or wr:
            self._set("reg_addr", addr)
        if wr:
            self._set("reg_wdata", wdata & cm.M64)
        await ReadOnly()
        k = self.cyc
        rv = int(d.reg_rvalid.value)
        if rst_n == 0:
            if rv:
                raise BusError(f"cycle {k}: reg_rvalid=1 in a cycle with rst_n=0 (spec §1: rvalid must be low "
                               f"in every rst_n-low cycle, the reset edge included); context: {self.ctx}")
            self.reads_dropped += len(self.pending)  # 在途的读被复位丢弃（spec §1），不应答
            self.pending.clear()
            self.m.reset()
        else:
            if rv:
                if self.record_rvalid:
                    self.rvalid_cycles.append(k)
                if not self.pending:
                    raise BusError(f"cycle {k}: reg_rvalid=1 but no read is outstanding (every read gets exactly "
                                   f"one rvalid pulse; reads issued or in flight at a reset get none); "
                                   f"context: {self.ctx}")
                t, a, want, msk, ctx, snap = self.pending.popleft()
                lat = k - t
                self.lats.add(lat)
                got = int(d.reg_rdata.value)
                if (got ^ want) & msk:
                    extra = ""
                    if snap is not None:
                        extra = f"; lookup key {snap[0]:#010x} on table: {self.m.table_text(snap[1])}"
                    raise BusError(
                        f"cycle {k}: read of {cm.reg_name(a)} (reg_addr {a:#x}) issued at cycle {t} (latency {lat}) "
                        f"returned {got:#018x} [{cm.describe(a, got)}], want {want:#018x} [{cm.describe(a, want)}], "
                        f"differing bits {(got ^ want) & msk:#x}; context: {ctx}{extra}")
                self.reads_checked += 1
            if self.pending and k - self.pending[0][0] >= MAX_LAT:
                t, a = self.pending[0][0], self.pending[0][1]
                raise BusError(f"cycle {k}: read of {cm.reg_name(a)} (reg_addr {a:#x}) issued at cycle {t} has had "
                               f"no reg_rvalid after {k - t} cycles (limit {MAX_LAT}); context: {self.pending[0][4]}")
            if rd:
                snap = self.m.result_snapshot if addr == cm.RESULT else None
                self.pending.append((k, addr, self.m.read(addr), mask, self.ctx, snap))
                self.reads_issued += 1
            if wr:
                self.m.write(addr, wdata)
        self.cyc += 1
        await FallingEdge(d.clk)

    # ---- 便利函数：每个调用占一拍 ----
    async def write(self, addr, data):
        await self.step(wr=1, addr=addr, wdata=data)

    async def read(self, addr, mask=cm.M64):
        await self.step(rd=1, addr=addr, mask=mask)

    async def expect_read(self, addr, want):
        """先自查模型给出的期望值等于 want（激励确实到了这个角落），再发读。"""
        got = self.m.read(addr)
        assert got == want, (f"bench self-check: the model's {cm.reg_name(addr)} is {got:#x} "
                             f"[{cm.describe(addr, got)}], the test expected {want:#x}; context: {self.ctx}")
        await self.read(addr)

    async def rw(self, addr, data):
        """同一拍读和写同一个下标。"""
        await self.step(rd=1, wr=1, addr=addr, wdata=data)

    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def reset(self, n=1):
        for _ in range(n):
            await self.step(rst_n=0)

    async def drain(self):
        for _ in range(MAX_LAT + 2):
            if not self.pending:
                break
            await self.step()
        assert not self.pending, f"cycle {self.cyc}: reads still outstanding after drain"
        assert self.reads_issued == self.reads_checked + self.reads_dropped, (
            f"{self.reads_issued} reads issued, {self.reads_checked} answered and checked, "
            f"{self.reads_dropped} dropped by a reset")
        # 最后再空几拍，确认没有多余的 rvalid
        for _ in range(4):
            await self.step()

    async def read_all_regs(self):
        for a in range(cm.NREG):
            await self.read(a)

    async def read_entry(self, i, junk=0):
        await self.write(cm.SEL, (i & 0xF) | (junk & ~0xF & cm.M64))
        await self.read(cm.ENTRY_KM)
        await self.read(cm.ENTRY_V)

    async def read_counters(self):
        await self.read(cm.WR_COUNT)
        await self.read(cm.INV_COUNT)
        await self.read(cm.LOOKUP_COUNT)

    async def run_op(self, op, rng=None, counters=True):
        """执行 OpStream 的一个操作，并读回：写入/失效后按项号读该项与 VALID，查找后下一拍读 RESULT、再读 LOOKUP。"""
        for a, d in op["writes"]:
            await self.write(a, d)
        if op["kind"] == "lk":
            await self.read(cm.RESULT)
            await self.read(cm.LOOKUP)
        else:
            junk = rng.getrandbits(64) if rng is not None else 0
            await self.read_entry(op["entry"], junk)
            await self.read(cm.VALID)
        if counters:
            await self.read_counters()
        if rng is not None and rng.random() < 0.05:
            await self.idle(rng.randint(1, 3))
