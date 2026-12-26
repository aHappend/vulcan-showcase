"""softreg 寄存器总线的主机（spec §5、§7），只经 idct8x8_host 的端口。

逐沿推进：每个上升沿 E 之前的下降沿是一个“决定点”。在那里先看 reg_rvalid / reg_rdata（寄存器输出此时已是
沿 E 要采样的值），据此决定沿 E 发什么访问，驱动输入，再 ReadOnly 读一遍输出核对（这才是沿 E 真正采样的值）。
主机规则：一次只有一个读在途，等到应答才发下一个访问；应答的那一沿就可以发新访问（R-6：沿 a 本身可以发）。
任何不配对的 reg_rvalid（没有在途读时、复位沿上）判失败；读 1023 沿内无应答判失败。

沿的编号：self.edge 是已处理的最后一个上升沿；“沿 E 采样到 X”= 沿 E 前那一拍稳定的值（spec §1）。
"""

from __future__ import annotations

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly

import idct_model as M

TIMEOUT = 1023


class BusError(AssertionError):
    pass


class Host:
    def __init__(self, dut):
        self.dut = dut
        self.edge = 0
        self.out = None          # 在途读：(发出的沿, 序号)
        self.claimed = False     # 决定点上已取走的应答（等 ReadOnly 核对）
        self.pre_rv = 0
        self.pre_rd = 0
        self.cur = {}
        self.rst_n = 0
        self.reads = 0
        self.writes = 0
        self.max_latency = 0
        self.lat_hist = {}

    # ---- 底层 -------------------------------------------------------------------------------------------------
    def _set(self, name, v):
        if self.cur.get(name) != v:
            getattr(self.dut, name).value = v
            self.cur[name] = v

    def _sample(self):
        rv = self.dut.reg_rvalid.value
        if not rv.is_resolvable:
            raise BusError(f"沿 {self.edge + 1}: reg_rvalid 不是 0/1（{rv}）")
        rv = int(rv)
        rd = 0
        if rv:
            d = self.dut.reg_rdata.value
            if not d.is_resolvable:
                raise BusError(f"沿 {self.edge + 1}: reg_rvalid=1 时 reg_rdata 有 X/Z（{d}）")
            rd = int(d)
        return rv, rd

    async def start(self, reset_edges=4):
        """起时钟，复位 reset_edges 个沿（rst_n=0），之后 rst_n=1。"""
        d = self.dut
        Clock(d.clk, 10, unit="ns").start()
        for n, v in (("reg_read", 0), ("reg_write", 0), ("reg_addr", 0), ("reg_wdata", 0), ("rst_n", 0)):
            getattr(d, n).value = v
            self.cur[n] = v
        await FallingEdge(d.clk)
        self.pre_rv, self.pre_rd = self._sample_pre()
        await self.reset(reset_edges)

    def _sample_pre(self):
        rv = self.dut.reg_rvalid.value
        if not rv.is_resolvable:
            return 0, 0
        rv = int(rv)
        rd = 0
        if rv and self.dut.reg_rdata.value.is_resolvable:
            rd = int(self.dut.reg_rdata.value)
        return rv, rd

    async def drive(self, read=0, write=0, addr=0, wdata=0, rst_n=1):
        """处理一个上升沿 E = self.edge + 1：驱动沿 E 采样的输入，核对沿 E 采样到的输出。"""
        E = self.edge + 1
        if (read or write) and self.out is not None:
            raise BusError(f"测试台错误：沿 {E} 有读在途（沿 {self.out[0]} 发出）时又发访问")
        rst_changed = rst_n != self.rst_n
        self._set("rst_n", rst_n)
        self._set("reg_read", 1 if read else 0)
        self._set("reg_write", 1 if write else 0)
        if read or write:
            self._set("reg_addr", addr)
        if write:
            self._set("reg_wdata", wdata)
        self.rst_n = rst_n
        await ReadOnly()
        rv, rd = self._sample()
        if not rst_changed and rv != self.pre_rv:
            raise BusError(f"沿 {E}: 驱动本沿的总线输入之前 reg_rvalid={self.pre_rv}，之后={rv}："
                           f"reg_rvalid 组合依赖本沿的 reg_read/reg_write/reg_addr/reg_wdata（R-2 规定读延迟正好 1 沿）")
        if not rst_changed and rv and self.claimed and rd != self.pre_rd:
            raise BusError(f"沿 {E}: reg_rdata 在驱动本沿输入前后不同（{self.pre_rd:#018x} -> {rd:#018x}）：组合依赖输入")
        if not rst_n:
            if rv:
                raise BusError(f"沿 {E}: rst_n=0 的沿采样到 reg_rvalid=1（R-7：复位沿上 reg_rvalid 必须是 0）")
            self.out = None
            self.claimed = False
        else:
            if rv:
                if self.claimed:
                    self.claimed = False
                elif self.out is not None:
                    self.out = None          # 在 idle 里到来的应答（测试没有等它）：配对后丢弃
                else:
                    raise BusError(f"沿 {E}: 多余的 reg_rvalid（没有在途的读；reg_rdata={rd:#018x}）（R-3）")
            elif self.claimed:
                raise BusError(f"沿 {E}: 决定点看到 reg_rvalid=1，采样时却是 0")
            if read and not write:
                self.out = (E, addr)
                self.reads += 1
            if write:
                self.writes += 1
        self.edge = E
        await FallingEdge(self.dut.clk)
        self.pre_rv, self.pre_rd = self._sample_pre()

    async def reset(self, n=4):
        for _ in range(n):
            await self.drive(rst_n=0)

    async def idle(self, n=1):
        for _ in range(n):
            await self.drive()

    # ---- 访问 -------------------------------------------------------------------------------------------------
    async def write(self, addr, data, gap=0):
        """先空 gap 个沿，再在下一沿写。"""
        await self.idle(gap)
        await self.drive(write=1, addr=addr, wdata=data & 0xFFFF_FFFF_FFFF_FFFF)

    async def issue_read(self, addr, gap=0):
        await self.idle(gap)
        await self.drive(read=1, addr=addr)
        return self.edge

    async def wait_answer(self):
        """等在途读的应答；返回 (值, 延迟=应答沿-发出沿, 应答沿)。返回时停在应答沿 a 的决定点上（沿 a 尚未驱动），
        下一个访问就在沿 a 发出。"""
        t, addr = self.out
        while True:
            a = self.edge + 1
            if self.pre_rv:
                self.out = None
                self.claimed = True
                lat = a - t
                self.max_latency = max(self.max_latency, lat)
                self.lat_hist[lat] = self.lat_hist.get(lat, 0) + 1
                return self.pre_rd, lat, a
            if a - t > TIMEOUT:
                raise BusError(f"读序号 {addr}（沿 {t} 发出）{TIMEOUT} 沿内没有 reg_rvalid 应答")
            await self.drive()

    async def read(self, addr, gap=0):
        """读一个寄存器：返回 (值, 延迟)。"""
        await self.issue_read(addr, gap)
        v, lat, _ = await self.wait_answer()
        return v, lat

    # ---- 一块 -------------------------------------------------------------------------------------------------
    async def write_block(self, words, gap=0, gapfn=None):
        """写 COEF0..COEF15（COEF15 最后写，即启动）；返回写 COEF15 的沿。"""
        for i, w in enumerate(words):
            await self.write(M.COEF + i, w, gapfn() if gapfn else gap)
        return self.edge

    async def read_block(self, gap=0, gapfn=None, order=None):
        """读 RES0..RES15；返回 (16 个字, 各次延迟)。"""
        order = order if order is not None else range(16)
        words = [None] * 16
        lats = [None] * 16
        for i in order:
            v, lat = await self.read(M.RES + i, gapfn() if gapfn else gap)
            words[i] = v
            lats[i] = lat
        return words, lats


def first_diff(got_words, want_words):
    """第一个不同的槽：(k, 读到, 期望)。"""
    for k in range(64):
        g = M.s16(got_words[k // 4] >> (16 * (k % 4)))
        w = M.s16(want_words[k // 4] >> (16 * (k % 4)))
        if g != w:
            return k, g, w
    return None
