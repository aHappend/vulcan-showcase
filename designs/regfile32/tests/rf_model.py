"""regfile32 的 Python 参考模型和逐拍驱动器（spec/architecture.md 第 3、4 节）。

只通过顶层端口驱动和观察，RTL 和门级网表都能用。

采样约定（固定）：
- 时钟 start_high=False：低半周期在前，上升沿在 P/2、3P/2 ...
- 每拍：上升沿之后立即驱动这一拍的输入；在下降沿（输入已稳定、下一个上升沿之前）
  读 rdata1/rdata2 并与模型比较；下一个上升沿到来时，模型按这一拍的输入更新寄存器。
- 第一次复位沿之前，寄存器内容未定义：模型不给期望值，不比较。
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge

MASK32 = 0xFFFFFFFF


class RegFileModel:
    """spec 第 3 节的逐拍定义。R[0] 恒 0；known=False 表示还没有复位过。"""

    def __init__(self):
        self.R = [0] * 32
        self.known = False

    def read(self, raddr, we, waddr, wdata, rst_n):
        """当拍组合读：返回期望值；第一次复位前返回 None（不比较）。"""
        if raddr == 0:
            return 0
        if not self.known:
            return None
        if we and rst_n and waddr != 0 and waddr == raddr:
            return wdata
        return self.R[raddr]

    def edge(self, we, waddr, wdata, rst_n):
        """上升沿的更新。"""
        if not rst_n:
            for i in range(1, 32):
                self.R[i] = 0
            self.known = True
        elif we and waddr != 0:
            self.R[waddr] = wdata & MASK32


class Driver:
    """逐拍驱动 + 比较。每次 step() 是一个完整时钟周期：驱动 -> 下降沿比较 -> 上升沿更新。"""

    def __init__(self, dut, period_ps=10000, name=""):
        self.dut = dut
        self.period_ps = period_ps
        self.m = RegFileModel()
        self.cycle = 0          # 已完成的周期数（下一拍的编号）
        self.compares = 0       # 做了比较的读口次数
        self.nonzero_checks = 0  # 期望值非 0 的比较次数（空设计全 0 会在这些上失败）
        self.name = name
        self.started = False

    async def start(self):
        dut = self.dut
        dut.rst_n.value = 1
        dut.we.value = 0
        dut.waddr.value = 0
        dut.wdata.value = 0
        dut.raddr1.value = 0
        dut.raddr2.value = 0
        Clock(dut.clk, self.period_ps, unit="ps").start(start_high=False)
        # 等第一个上升沿（P/2）：之后每次 step 从上升沿后开始
        await RisingEdge(dut.clk)
        self.started = True

    def _rd(self, sig, port):
        v = sig.value
        if not v.is_resolvable:
            raise AssertionError(
                f"[{self.name}] 第 {self.cycle} 拍: {port} 不可解析（X/Z）: {v}")
        return int(v)

    async def step(self, we=0, waddr=0, wdata=0, raddr1=0, raddr2=0, rst_n=1,
                   want1=None, want2=None, tag=""):
        """驱动一拍并比较。want1/want2：测试自己按需求写出的字面期望值（另加的检查，
        必须与模型一致，否则是测试错误）。返回 (rdata1, rdata2)。"""
        dut = self.dut
        wdata &= MASK32
        dut.we.value = we
        dut.waddr.value = waddr
        dut.wdata.value = wdata
        dut.raddr1.value = raddr1
        dut.raddr2.value = raddr2
        dut.rst_n.value = rst_n
        await FallingEdge(dut.clk)
        e1 = self.m.read(raddr1, we, waddr, wdata, rst_n)
        e2 = self.m.read(raddr2, we, waddr, wdata, rst_n)
        # 测试自查：字面期望必须与模型一致
        if want1 is not None:
            assert e1 is None or e1 == want1, (
                f"测试自身错误 [{self.name}{tag}] 第 {self.cycle} 拍: 字面期望 rdata1={want1:#010x}，模型 {e1:#010x}")
            e1 = want1
        if want2 is not None:
            assert e2 is None or e2 == want2, (
                f"测试自身错误 [{self.name}{tag}] 第 {self.cycle} 拍: 字面期望 rdata2={want2:#010x}，模型 {e2:#010x}")
            e2 = want2
        g1 = self._rd(dut.rdata1, "rdata1")
        g2 = self._rd(dut.rdata2, "rdata2")
        ctx = (f"we={we} waddr={waddr} wdata={wdata:#010x} raddr1={raddr1} raddr2={raddr2} rst_n={rst_n}")
        if e1 is not None:
            assert g1 == e1, (
                f"[{self.name}{tag}] 第 {self.cycle} 拍: rdata1={g1:#010x}，期望 {e1:#010x}"
                f"（{ctx}；寄存器 x{raddr1} 当前应为 {self.m.R[raddr1]:#010x}）")
            self.compares += 1
            if e1 != 0:
                self.nonzero_checks += 1
        if e2 is not None:
            assert g2 == e2, (
                f"[{self.name}{tag}] 第 {self.cycle} 拍: rdata2={g2:#010x}，期望 {e2:#010x}"
                f"（{ctx}；寄存器 x{raddr2} 当前应为 {self.m.R[raddr2]:#010x}）")
            self.compares += 1
            if e2 != 0:
                self.nonzero_checks += 1
        await RisingEdge(dut.clk)
        self.m.edge(we, waddr, wdata, rst_n)
        self.cycle += 1
        return g1, g2

    async def reset(self, cycles=2, **kw):
        """rst_n=0 保持 cycles 拍（其他输入可给，默认 0）。"""
        for _ in range(cycles):
            await self.step(rst_n=0, **kw)

    async def initial_reset(self):
        """测试开头：rst_n=1 两拍（不比较：未复位），再复位两拍。"""
        await self.start()
        await self.step(rst_n=1)
        await self.step(rst_n=1)
        await self.reset(2)
        assert self.m.known

    async def readback_all(self, tag=" readback", **kw):
        """we=0 下用两个读口读回 x0..x31（16 拍）。"""
        for i in range(16):
            await self.step(raddr1=2 * i, raddr2=2 * i + 1, tag=tag, **kw)

    async def fill(self, values, tag=" fill"):
        """连续 31 拍把 values[i] 写入 x_i（i=1..31）。"""
        for i in range(1, 32):
            await self.step(we=1, waddr=i, wdata=values[i], raddr1=i, raddr2=(i - 1), tag=tag)
