"""irq_ctrl 的逐拍台架：只通过端口驱动和观察，每拍与 irq_model 比较。

每个拍 t：等拍 t 的下降沿 → 驱动拍 t 的输入 → ReadOnly 采样拍 t 的输出（reg_rvalid 与 rst_n 是组合相与，A-7）
→ 与模型在拍 t 的输出比较 → 模型走一拍。读必须在选通拍 +8 恰好应答一拍（A-1），值与模型一致。
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer

from irq_model import (IrqCtrlModel, IDX_BUS_ADDR, IDX_BUS_SIZE, IDX_BUS_DATA, IDX_IRQ_LINES,
                       IDX_IRQ_STATUS, IDX_BUS_COUNT, MASK64, ST_MSIP, ST_MTIP, ST_MEIP)

IDX_NAME = {0: "ID", 1: "BUS_ADDR", 2: "BUS_SIZE", 3: "BUS_DATA", 4: "IRQ_LINES", 5: "IRQ_STATUS",
            6: "BUS_COUNT"}


def idx_name(i):
    return IDX_NAME.get(i, f"idx{i}")


def describe(rd):
    s = f"读 {idx_name(rd.idx)}（选通拍 {rd.t}"
    if rd.idx == IDX_BUS_DATA:
        if rd.kind == "dropped":
            s += "，A-6 占用期内被丢弃"
        else:
            s += f"，地址 {rd.addr:#010x}，宽度 {rd.size}，{rd.kind}"
    if rd.tag:
        s += f"，{rd.tag}"
    return s + "）"


def status_str(v):
    return f"{v:#x}（MSIP={(v >> 3) & 1} MTIP={(v >> 7) & 1} MEIP={(v >> 11) & 1}）"


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.m = IrqCtrlModel()
        self.cur = {}
        self.accepted = 0        # 被模型接受的读
        self.answered = 0
        self.reset_dropped = 0   # 被复位丢弃的读（A-7）

    # ------------------------------------------------------------ 基础
    def _drive(self, name, v):
        if self.cur.get(name) != v:
            getattr(self.dut, name).value = v
            self.cur[name] = v

    async def start(self):
        d = self.dut
        for n, v in (("rst_n", 0), ("reg_read", 0), ("reg_write", 0), ("reg_addr", 0), ("reg_wdata", 0)):
            self._drive(n, v)
        Clock(d.clk, 10, unit="ns").start(start_high=False)   # 上升沿在 5, 15, 25 ... ns
        self.m.step(rst_n=0)                                  # 拍 0 的输入（rst_n=0）在第 1 个沿被采样

    @property
    def t(self):
        return self.m.t

    async def cycle(self, rst_n=1, read=0, write=0, addr=0, wdata=0):
        """一拍：驱动拍 t 的输入、检查拍 t 的输出、模型走一拍。返回被接受的读。"""
        d = self.dut
        await FallingEdge(d.clk)
        self._drive("rst_n", rst_n)
        self._drive("reg_read", read)
        self._drive("reg_write", write)
        if read or write:
            self._drive("reg_addr", addr)
        if write:
            self._drive("reg_wdata", wdata)
        await ReadOnly()
        self._check(rst_n)
        if not rst_n and self.m.known:
            self.reset_dropped += len(self.m.resp)
        rd = self.m.step(rst_n, read, write, addr, wdata)
        if rd is not None:
            self.accepted += 1
        return rd

    def _check(self, rst_n):
        d, m, t = self.dut, self.m, self.m.t
        rv = d.reg_rvalid.value
        if not rv.is_resolvable:
            raise AssertionError(f"拍 {t}：reg_rvalid 是 X/Z")
        got_v = int(rv)
        q, val, rd = m.output()
        want_v = q & rst_n
        if got_v != want_v:
            if got_v:
                nxt = m.resp[0][1] if m.resp else None
                why = "rst_n 为低的拍 reg_rvalid 必须为 0（A-7）" if not rst_n else "此拍没有应答到期的读（A-1：读在选通拍 T 之后恰好在拍 T+8 应答一拍）"
                more = f"；最早未应答的是{describe(nxt)}，应在拍 {nxt.t + 8} 应答" if nxt else "；没有未应答的读"
                raise AssertionError(f"拍 {t}：reg_rvalid=1，期望 0：{why}{more}")
            raise AssertionError(f"拍 {t}：{describe(rd)} 应在拍 {rd.t}+8={t} 由 reg_rvalid=1 应答（A-1），实际 reg_rvalid=0")
        if got_v:
            dv = d.reg_rdata.value
            if not dv.is_resolvable:
                raise AssertionError(f"拍 {t}：{describe(rd)} 的 reg_rdata 含 X/Z：{dv}")
            g = int(dv)
            rd.got = g
            self.answered += 1
            if g != val:
                extra = ""
                if rd.idx == IDX_IRQ_STATUS:
                    extra = f"；读到 {status_str(g)}，期望 {status_str(val)}"
                raise AssertionError(f"拍 {t}：{describe(rd)} 读回 {g:#x}，期望 {val:#x}{extra}")

    # ------------------------------------------------------------ 操作
    async def idle(self, n=1):
        for _ in range(n):
            await self.cycle()

    async def skip(self, n):
        """空闲 n 拍。模型静止时用一个 Timer 跳过（期间监视多余的 reg_rvalid）。"""
        m = self.m
        while n > 0 and (not m.quiet() or m._unsettled()):
            await self.cycle()
            n -= 1
        if n < 8:
            await self.idle(n)
            return
        await self.cycle()
        j = n - 1
        strays = []

        async def watch():
            while True:
                await RisingEdge(self.dut.reg_rvalid)
                strays.append(1)

        w = cocotb.start_soon(watch())
        await Timer(10 * j + 7, unit="ns")
        w.cancel()
        t0 = m.t
        m.idle(j)
        if strays:
            raise AssertionError(f"拍 {t0}..{m.t - 1} 没有任何读，reg_rvalid 却出现了 {len(strays)} 次上升（A-1）")

    async def wr(self, idx, v):
        await self.cycle(write=1, addr=idx, wdata=v & MASK64)

    async def rd(self, idx, tag=None):
        r = await self.cycle(read=1, addr=idx)
        r.tag = tag
        return r

    async def reset(self, n=3):
        for _ in range(n):
            await self.cycle(rst_n=0)

    async def wait_free(self):
        """等到下一次 BUS_DATA 访问不会被 A-6 丢弃。"""
        while self.m.busy():
            await self.cycle()

    async def setup(self, addr, size):
        if self.m.bus_addr != addr:
            await self.wr(IDX_BUS_ADDR, addr)
        if self.m.bus_size != size:
            await self.wr(IDX_BUS_SIZE, size)

    async def bus_wr(self, addr, data, size=4):
        await self.setup(addr, size)
        await self.wait_free()
        await self.wr(IDX_BUS_DATA, data)

    async def bus_rd(self, addr, size=4, tag=None):
        await self.setup(addr, size)
        await self.wait_free()
        return await self.rd(IDX_BUS_DATA, tag)

    async def lines(self, v):
        await self.wr(IDX_IRQ_LINES, v)

    async def drain(self):
        """等所有在途的读应答、设备访问完成（上界：模型的在途量，至多几十拍）。"""
        for _ in range(64):
            if self.m.quiet() and not self.m.busy():
                break
            await self.cycle()
        assert self.m.quiet(), f"拍 {self.t}：台架自身错误，64 拍后模型仍有在途访问"
        await self.cycle()

    async def settle(self):
        """drain 之后再走到 MEIP/MTIP/待处理都静止。"""
        await self.drain()
        for _ in range(16):
            if not self.m._unsettled():
                break
            await self.cycle()

    def finish(self):
        assert self.answered == self.accepted - self.reset_dropped, \
            (f"台架自身错误：接受 {self.accepted} 次读，复位丢弃 {self.reset_dropped} 次，"
             f"应答 {self.answered} 次")
        assert self.answered > 0, "台架自身错误：没有任何读被应答"


def expect(r, want, what):
    """对一次已应答的读做字面检查（独立于模型，防止模型与设计犯同一个错）。"""
    assert r.got is not None, f"{describe(r)} 还没有应答（台架自身错误）"
    assert r.got == want, f"{what}：{describe(r)} 读回 {r.got:#x}，期望 {want:#x}"
