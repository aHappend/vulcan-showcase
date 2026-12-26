"""quad_dec 的 cocotb 台架：只经 softreg 总线驱动顶层，每个读应答都与 qd_model 逐拍对照。

做法（knowledge:orders/20261225-828741/verifier.md 第 3 行）：下降沿之后驱动输入，等下一个下降沿，
其间的上升沿采到输入；这时读 reg_rvalid/reg_rdata（该上升沿之后的值），再让模型走同一个沿并比较。
spec 第 6 节：读应答恰好在读请求的下一拍（该沿之后）有效一拍，rdata 是读请求那个沿之前的值。
长空闲用 Timer 跳过（模型同时快进）。
"""

from __future__ import annotations

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer

import qd_model as qm
from qd_model import QuadDec, name


class Bench:
    def __init__(self, dut, check_idle_rdata=False):
        self.dut = dut
        self.m = QuadDec()
        self.known = False          # 复位之前模型不知道设计的状态
        self.check_idle_rdata = check_idle_rdata
        self.cur = {}
        self.reads = 0
        self.edge = 0               # 已过的上升沿数（从 start 起）

    async def start(self):
        d = self.dut
        Clock(d.clk, 10, unit="ns").start()
        for sig, v in (("rst_n", 1), ("reg_read", 0), ("reg_write", 0), ("reg_addr", 0), ("reg_wdata", 0)):
            getattr(d, sig).value = v
            self.cur[sig] = v
        await FallingEdge(d.clk)

    def _drive(self, sig, v):
        if self.cur.get(sig) != v:
            getattr(self.dut, sig).value = v
            self.cur[sig] = v

    async def cycle(self, read=0, write=0, addr=0, wdata=0, rst_n=1, what=""):
        """一个上升沿。返回读到的 rdata（rvalid=1 时）或 None。"""
        self._drive("rst_n", rst_n)
        self._drive("reg_read", read)
        self._drive("reg_write", write)
        if read or write:
            self._drive("reg_addr", addr)
        if write:
            self._drive("reg_wdata", wdata)
        await FallingEdge(self.dut.clk)
        self.edge += 1
        rv_s = self.dut.reg_rvalid.value
        rd_s = self.dut.reg_rdata.value
        if not self.known:
            if not rst_n:
                self.m.reset_state()
                self.known = True
            return None
        want_rv, want_rd = self.m.edge(read, write, addr, wdata, rst_n)
        assert rv_s.is_resolvable, f"edge {self.edge}: reg_rvalid is {rv_s} (X/Z) {what}"
        rv = int(rv_s)
        if rv != want_rv:
            if want_rv:
                raise AssertionError(
                    f"edge {self.edge}: read of {name(addr)} (addr {addr:#x}) at this edge: reg_rvalid=0 after it, "
                    f"want 1 (spec 6: answered on the next cycle, exactly one cycle) {what}")
            raise AssertionError(
                f"edge {self.edge}: reg_rvalid=1 with no read at the edge before "
                f"(read={read} write={write} rst_n={rst_n} addr {addr:#x}) {what}")
        if rv:
            assert rd_s.is_resolvable, f"edge {self.edge}: read of {name(addr)}: reg_rdata has X/Z: {rd_s} {what}"
            rd = int(rd_s)
            self.reads += 1
            if rd != want_rd:
                raise AssertionError(
                    f"edge {self.edge}: read {name(addr)} (addr {addr:#x}) = {rd:#018x}, want {want_rd:#018x} "
                    f"(model before this edge: {self.m_summary()}) {what}")
            return rd
        if self.check_idle_rdata and rd_s.is_resolvable and int(rd_s) != 0:
            raise AssertionError(f"edge {self.edge}: reg_rdata={int(rd_s):#x} while reg_rvalid=0, want 0 (spec 6) {what}")
        return None

    def m_summary(self):
        m = self.m
        return (f"pos={m.pos:#010x} dir={m.dir} err={m.err} idx={m.idx} f={m.f} busy={m.busy} done={m.done} "
                f"gstep={m.gstep} p={m.p} filt={m.filt} src_sel={m.src_sel}")

    async def reset(self, cycles=3, pre=2, reads_during=True):
        """先拉高 rst_n 几拍，再拉低若干拍（期间发读，要求不应答），再释放。"""
        for _ in range(pre):
            await self.cycle()
        for i in range(cycles):
            if reads_during and i > 0:
                await self.cycle(read=1, addr=qm.ID, rst_n=0, what="(read during reset: must not be answered)")
            else:
                await self.cycle(rst_n=0)
        self.known = True

    async def write(self, addr, data, what=""):
        await self.cycle(write=1, addr=addr, wdata=data & qm.M64, what=what)

    async def read(self, addr, what=""):
        v = await self.cycle(read=1, addr=addr, what=what)
        return v

    async def rw(self, addr, data, what=""):
        """同一拍又读又写（spec 6：读到旧值）。"""
        return await self.cycle(read=1, write=1, addr=addr, wdata=data & qm.M64, what=what)

    async def idle(self, n):
        """n 个没有访问的沿；n 大时用 Timer 跳过，模型快进。"""
        if n <= 0:
            return
        if n < 12 or self.check_idle_rdata:
            for _ in range(n):
                await self.cycle()
            return
        self._drive("reg_read", 0)
        self._drive("reg_write", 0)
        self._drive("rst_n", 1)
        # 第一拍单独走（它承接上一拍可能的读应答检查）
        await self.cycle()
        k = n - 1
        await Timer(10 * k - 2, unit="ns")
        await FallingEdge(self.dut.clk)
        self.edge += k
        self.m.idle(k)
        rv = self.dut.reg_rvalid.value
        assert rv.is_resolvable and int(rv) == 0, f"edge {self.edge}: reg_rvalid={rv} after {k} idle cycles, want 0"

    async def idle_raw(self, n):
        """n 个空闲沿，模型不跟（之后只能用 read_raw，按公式检查）。"""
        self.known = False
        self._drive("reg_read", 0)
        self._drive("reg_write", 0)
        await Timer(10 * n - 2, unit="ns")
        await FallingEdge(self.dut.clk)
        self.edge += n

    async def read_raw(self, addr):
        """不对照模型的读：要求下一拍 rvalid=1，返回 rdata（模型已不同步时用）。"""
        self.known = False
        self._drive("reg_read", 1)
        self._drive("reg_addr", addr)
        await FallingEdge(self.dut.clk)
        self._drive("reg_read", 0)
        self.edge += 1
        rv = self.dut.reg_rvalid.value
        if not (rv.is_resolvable and int(rv) == 1):
            raise AssertionError(f"edge {self.edge}: read of {name(addr)}: reg_rvalid={rv} on the next cycle, want 1")
        rd = self.dut.reg_rdata.value
        assert rd.is_resolvable, f"edge {self.edge}: read of {name(addr)}: reg_rdata has X/Z"
        return int(rd)

    async def watch(self, n, regs, what=""):
        """n 拍，每拍读一个寄存器（轮流），每个读都对照模型：拍级观察。"""
        for i in range(n):
            await self.read(regs[i % len(regs)], what=what)

    async def idle_until(self, pred, limit, chunk=None):
        """按模型预测，空闲到 pred(model) 为真（模型和设计同步走）。"""
        probe = self.m.clone()
        n = probe.run_until(pred, limit)
        await self.idle(n)
        return n

    async def wait_done(self, limit=10_000_000, watch_regs=None):
        """等发生器完成：模型预测完成沿，空闲到其前，再逐拍读 STATUS 看到 DONE。"""
        probe = self.m.clone()
        n = probe.run_until(lambda m: m.done and not m.busy, limit)
        if n > 4:
            await self.idle(n - 4)
        for _ in range(8):
            v = await self.read(qm.STATUS, what="(waiting for DONE)")
            if v is not None and (v & 3) == 2:
                return
        raise AssertionError(f"edge {self.edge}: generator not done when the model says it is ({self.m_summary()})")

    async def config(self, ctrl=None, manual=None, vel_win=None, steps=None, per=None, cfg=None, phase=None,
                     glitches=None, illegals=None, init=None, start=False):
        """按 spec 第 7 节规则 1 的顺序写（给 None 的不写）。"""
        if ctrl is not None:
            await self.write(qm.CTRL, ctrl)
        if manual is not None:
            await self.write(qm.MANUAL, manual)
        if vel_win is not None:
            await self.write(qm.VEL_WIN, vel_win)
        if steps is not None:
            await self.write(qm.GEN_STEPS, steps)
        if per is not None:
            await self.write(qm.GEN_PER, per)
        if cfg is not None:
            await self.write(qm.GEN_CFG, cfg)
        if phase is not None:
            await self.write(qm.GEN_PHASE, phase)
        if glitches is not None:
            gl = list(glitches) + [0] * (4 - len(glitches))
            for i in range(4):
                await self.write(qm.GLITCH0 + i, gl[i])
        if illegals is not None:
            il = list(illegals) + [0] * (4 - len(illegals))
            for i in range(4):
                await self.write(qm.ILLEGAL0 + i, il[i])
        if init is not None:
            await self.write(qm.INIT, init)
        if start:
            await self.write(qm.GEN_CTRL, 1)

    async def read_all(self, regs=None, what=""):
        regs = regs or [qm.POS, qm.DIR, qm.ERR_CNT, qm.IDX_CNT, qm.STATUS, qm.GEN_STEP, qm.GEN_PHASE,
                        qm.VEL_CNT, qm.VEL_LAST] + list(range(qm.VEL_BUF0, qm.VEL_BUF0 + 16))
        out = {}
        for r in regs:
            out[r] = await self.read(r, what=what)
        return out


async def new_bench(dut, check_idle_rdata=False) -> Bench:
    b = Bench(dut, check_idle_rdata)
    await b.start()
    await b.reset()
    return b
