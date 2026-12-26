"""softreg 总线台架：每拍只等一个 FallingEdge。

- 第 i 次迭代：等下降沿，先采样 reg_rvalid/reg_rdata（反映刚过的上升沿），再驱动这一拍的访问（在下一个上升沿被采样），
  同时让模型 RegModel 走这一沿（读的期望取沿前状态）。
- 每个 reg_rvalid 按顺序配给最早的未应答读，比对模型期望；没有未应答读时的 reg_rvalid、超过 MAX_LAT 拍没应答的读都是错。
  strict_latency=True 时还要求应答恰在下一拍（spec §3 规则 2）。
- 复位沿：模型复位、在途读作废，下一次采样要求 reg_rvalid=0（规则 6）。
只经端口：只写顶层输入，只读 reg_rdata / reg_rvalid。
"""

from __future__ import annotations

from collections import deque

from cocotb.triggers import FallingEdge, RisingEdge

from enc8b10b_model import NAMES, RegModel, describe

MAX_LAT = 64


def W(addr, data, tag=None):
    return ("w", addr, data, tag)


def R(addr, tag=None):
    return ("r", addr, None, tag)


IDLE = None


class BusError(AssertionError):
    pass


class SoftRegBus:
    def __init__(self, dut, strict_latency=False):
        self.dut = dut
        self.m = RegModel()
        self.cycle = 0          # 已驱动的拍数（第 cycle 拍的访问在第 cycle 个上升沿被采样）
        self.pending = deque()  # [issue_cycle, addr, exp, tag, slot]
        self.results = []       # 每个读：[issue_cycle, addr, exp, got, tag]
        self.strict = strict_latency
        self.reads_checked = 0
        self._cur = {}
        self._expect_rvalid0 = False
        for s, v in (("rst_n", 0), ("reg_read", 0), ("reg_write", 0), ("reg_addr", 0), ("reg_wdata", 0)):
            self._set(s, v)

    def _set(self, sig, v):
        if self._cur.get(sig) != v:
            getattr(self.dut, sig).value = v
            self._cur[sig] = v

    def _sample(self):
        rv = int(self.dut.reg_rvalid.value)
        if self._expect_rvalid0:
            self._expect_rvalid0 = False
            if rv:
                raise BusError(f"第 {self.cycle} 拍：复位沿之后 reg_rvalid=1，应为 0（spec §3 规则 6）")
            return
        if rv:
            if not self.pending:
                raise BusError(f"第 {self.cycle} 拍：reg_rvalid=1，但没有未应答的读（每个读只应答一拍，spec §3 规则 2）")
            ic, addr, exp, tag, slot = self.pending.popleft()
            got = int(self.dut.reg_rdata.value)
            lat = self.cycle - ic + 1  # 采样时 cycle 仍是上一拍的序号：下一拍应答 = 1
            if self.strict and lat != 1:
                raise BusError(f"第 {ic} 拍的读 {NAMES.get(addr, addr)}({addr}) 在 {lat} 拍后应答，spec §3 规则 2 要求 1 拍")
            slot[3] = got
            if got != exp:
                raise BusError(
                    f"第 {ic} 拍采样的读 {NAMES.get(addr, addr)}({addr:#x}) 读得 {got:#018x} [{describe(addr, got)}]，"
                    f"参考模型期望 {exp:#018x} [{describe(addr, exp)}]" + (f"；{tag}" if tag else ""))
            self.reads_checked += 1
        if self.pending and self.cycle - self.pending[0][0] > MAX_LAT:
            ic, addr = self.pending[0][0], self.pending[0][1]
            raise BusError(f"第 {ic} 拍的读 {NAMES.get(addr, addr)}({addr:#x}) 过了 {MAX_LAT} 拍还没有 reg_rvalid")

    async def _edge(self, op, rst=False):
        await FallingEdge(self.dut.clk)
        self._sample()
        self.cycle += 1
        if rst:
            self._set("rst_n", 0)
            self._set("reg_read", 0)
            self._set("reg_write", 0)
            self.m.reset()
            self.pending.clear()
            self._expect_rvalid0 = True
            return
        self._set("rst_n", 1)
        if op is None:
            self._set("reg_read", 0)
            self._set("reg_write", 0)
            self.m.step(None)
            return
        kind, addr, data, tag = op
        self._set("reg_addr", addr)
        if kind == "w":
            self._set("reg_write", 1)
            self._set("reg_read", 0)
            self._set("reg_wdata", data)
            self.m.step(("w", addr, data))
        else:
            self._set("reg_write", 0)
            self._set("reg_read", 1)
            exp = self.m.step(("r", addr))
            slot = [self.cycle, addr, exp, None, tag]
            self.results.append(slot)
            self.pending.append([self.cycle, addr, exp, tag, slot])

    async def reset(self, cycles=4):
        for _ in range(cycles):
            await self._edge(None, rst=True)

    async def run(self, ops, drain=True):
        """依次驱动 ops（每项一拍），返回这些 ops 里每个读的 [issue_cycle, addr, exp, got, tag]（drain 后 got 已填）。"""
        first = len(self.results)
        for op in ops:
            await self._edge(op)
        if drain:
            await self.drain()
        return self.results[first:]

    async def drain(self):
        n = 0
        while self.pending:
            await self._edge(None)
            n += 1
        # 再多看两拍，确认没有多余的 reg_rvalid
        await self._edge(None)
        await self._edge(None)

    async def end_on_rising_edge(self):
        await RisingEdge(self.dut.clk)
