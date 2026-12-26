"""softreg 寄存器总线的 cocotb 驱动（spi_host 顶层测试共用）。

时钟：Clock(start_high=False)，沿 e 在 10e+5 ns，下降沿在 10e ns。输入在下降沿驱动，
在时刻 10c 驱动的脉冲被沿 c 采样（c = 时刻/10），持续一拍。
一次只有一个访问在途（R-3）。读的配对不假定延迟：读在沿 s 被采样，应答是之后第一个 reg_rvalid=1 的周期
[e, e+1)，延迟 = e - (s-1) 拍（从 reg_read 为高的那一拍到 reg_rvalid 为高的那一拍；普通读 1，最多 961）。
1100 拍内没有应答的读、没有在途读时出现的 rvalid 都判失败。

两种模式：
- 快（默认）：按 reg_rvalid 的变化配对（不逐拍跑 Python）；读与上一个读的应答之间至少空一拍，
  这样每个应答都有自己的上升沿；rvalid 必须恰好高一拍。
- 精确（exact=True）：每个下降沿采样 reg_rvalid，允许背靠背的读；每一拍的 rvalid=1 都要对应一个在途读。
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, ReadOnly, Timer, Event, First
from cocotb.utils import get_sim_time

import spi_ref as R

READ_TIMEOUT = 1100


def now_ns():
    return get_sim_time("ns")


class Bus:
    def __init__(self, dut, exact=False):
        self.dut = dut
        self.exact = exact
        self.outstanding = None     # 在途读的采样沿
        self.resp = None
        self.ev = Event()
        self.errors = []
        self.max_latency = 0
        self.lat_hist = {}
        self.reads = 0
        self.writes = 0
        self.last_resp = -10
        self.in_reset = True

    # ---- 启动、复位
    async def start(self):
        d = self.dut
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        d.rst_n.value = 0
        Clock(d.clk, 10, unit="ns").start(start_high=False)
        cocotb.start_soon(self._monitor_exact() if self.exact else self._monitor_fast())

    async def reset(self, cycles=5):
        """rst_n 拉低 cycles 拍。返回最后一个复位采样沿 r（之后的沿都不在复位中）。"""
        d = self.dut
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.rst_n.value = 0
        self.in_reset = True
        self.outstanding = None
        for _ in range(cycles):
            await FallingEdge(d.clk)
        # 现在时刻 10c：这里驱动的 1 被沿 c 采样，所以最后一个复位沿是 c-1
        r = round(now_ns()) // 10 - 1
        d.rst_n.value = 1
        await FallingEdge(d.clk)
        self.in_reset = False
        return r

    def _got(self, e, data):
        if self.outstanding is None or e < self.outstanding:
            if not self.in_reset:
                self.errors.append(f"沿 {e}：没有在途读却出现 reg_rvalid=1（reg_rdata={data}）")
        else:
            self.resp = (e, data)
            self.outstanding = None
            self.ev.set()

    async def _monitor_fast(self):
        d = self.dut
        while True:
            await RisingEdge(d.reg_rvalid)
            t = now_ns()
            e = round(t - 5) // 10
            await ReadOnly()
            v = d.reg_rdata.value
            self._got(e, int(v) if v.is_resolvable else None)
            await FallingEdge(d.reg_rvalid)
            dt = now_ns() - t
            if dt != 10:
                self.errors.append(f"沿 {e}：reg_rvalid 连续高了 {dt} ns，一个读应恰好一拍（10 ns）")

    async def _monitor_exact(self):
        d = self.dut
        while True:
            await FallingEdge(d.clk)
            if d.reg_rvalid.value.is_resolvable and int(d.reg_rvalid.value) == 1:
                e = round(now_ns()) // 10 - 1
                v = d.reg_rdata.value
                self._got(e, int(v) if v.is_resolvable else None)

    def check_errors(self):
        assert not self.errors, "总线错误：" + "；".join(self.errors[:5])

    # ---- 访问
    async def _slot(self, gap):
        for _ in range(gap):
            await FallingEdge(self.dut.clk)

    def _edge_now(self):
        t = round(now_ns())
        assert t % 10 == 0, f"总线驱动不在下降沿：{t} ns"
        return t // 10

    async def write(self, addr, data, gap=0):
        """返回写被采样的沿 s。"""
        d = self.dut
        await self._slot(gap)
        s = self._edge_now()
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data & R.M64
        await FallingEdge(d.clk)
        d.reg_write.value = 0
        self.writes += 1
        return s

    async def read(self, addr, gap=0, what=""):
        """返回 (采样沿 s, 应答沿 e, 数据)。"""
        d = self.dut
        await self._slot(gap)
        if not self.exact and self._edge_now() <= self.last_resp + 1:
            await FallingEdge(d.clk)     # 快模式：与上一个应答之间空一拍
        s = self._edge_now()
        self.check_errors()
        self.ev.clear()
        self.resp = None
        self.outstanding = s
        d.reg_read.value = 1
        d.reg_addr.value = addr
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        if self.resp is None:
            tmo = Timer(READ_TIMEOUT * 10, unit="ns")
            r = await First(self.ev.wait(), tmo)
            if r is tmo or self.resp is None:
                self.outstanding = None
                raise AssertionError(
                    f"读 {what or hex(addr)}（索引 {addr:#x}，沿 {s} 采样）在 {READ_TIMEOUT} 拍内没有 reg_rvalid")
            if round(now_ns()) % 10:
                await FallingEdge(d.clk)
        e, data = self.resp
        assert data is not None, f"读 {what or hex(addr)}（沿 {s}）：reg_rdata 含 X/Z"
        lat = e - (s - 1)
        self.max_latency = max(self.max_latency, lat)
        self.lat_hist[lat] = self.lat_hist.get(lat, 0) + 1
        self.reads += 1
        self.last_resp = e
        self.check_errors()
        return s, e, data
