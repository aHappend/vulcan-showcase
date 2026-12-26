"""rtc_cal 的寄存器总线驱动（Verifier 的台架，只驱动顶层输入、只读顶层输出）。

时间基准：clk 周期 10 ns，cocotb Clock 从 0 ns 起高电平，上升沿在 10k ns，记为“沿 k”。
台架只停在“沿 k 之前的槽位”（10k-3 ns）：此时驱动的输入在沿 k 被采样；此时读到的输出是
沿 k-1 更新后的值，也就是在沿 k 被采样的值（spec 第 2 节的“沿 k-1 之后的值”）。
所以 reg_rvalid 在槽位 k 读为 1，就是“读应答在沿 k 被采样”。
空闲拍用一个 Timer 跳过，每拍不做 Python 工作；只有在等读应答时逐拍看 reg_rvalid（≤ 1,023 拍）。
"""
from __future__ import annotations

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import Timer, RisingEdge
from cocotb.utils import get_sim_time

PERIOD_NS = 10
SLOT_NS = 3                  # 槽位在上升沿前 3 ns
READ_TIMEOUT = 1023


class BusError(AssertionError):
    pass


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.reads = 0
        self.stray = 0
        self.max_lat = 0
        self.lat_hist = {}

    # ------------------------------------------------------------- 时间
    def now_ns(self) -> int:
        return int(get_sim_time("ns"))

    def slot(self) -> int:
        """当前所在槽位的沿号（必须正好停在槽位上）。"""
        t = self.now_ns()
        assert (t + SLOT_NS) % PERIOD_NS == 0, f"台架不在槽位上: t={t} ns"
        return (t + SLOT_NS) // PERIOD_NS

    async def goto(self, edge: int):
        """跳到沿 edge 之前的槽位（edge 必须不早于当前槽位）。"""
        cur = self.slot()
        assert edge >= cur, f"台架内部错误：goto({edge}) 早于当前槽位 {cur}"
        if edge > cur:
            await Timer((edge - cur) * PERIOD_NS, unit="ns")

    async def start(self, reset_cycles: int = 5) -> int:
        """起时钟、复位；返回 E0（rst_n=0 最后一次被采样的沿）。"""
        d = self.dut
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        t = self.now_ns()
        if t % PERIOD_NS:                              # 上一个测试结束时不在 10 ns 整数倍上：先对齐
            await Timer(PERIOD_NS - t % PERIOD_NS, unit="ns")
        Clock(d.clk, PERIOD_NS, unit="ns").start(start_high=True)
        await Timer(PERIOD_NS - SLOT_NS, unit="ns")    # 下一沿的槽位
        first = self.slot()
        await self.goto(first + reset_cycles)
        return await self.reset_release()

    async def reset_release(self) -> int:
        d = self.dut
        e0 = self.slot() - 1              # 上一沿采样到 rst_n=0
        d.rst_n.value = 1                 # 在当前沿采样到 1
        return e0

    async def reset(self, cycles: int = 4, reads_during=()) -> int:
        """在当前槽位起拉低 rst_n cycles 拍；期间发 reads_during 中的读并检查不被应答。返回新的 E0。"""
        d = self.dut
        d.rst_n.value = 0
        first = self.slot()
        pending = list(reads_during)
        for k in range(cycles):
            await self.goto(first + k)
            if k > 0 and int(d.reg_rvalid.value) != 0:
                raise BusError(f"沿 {first + k}: rst_n=0 期间 reg_rvalid=1（应为 0，spec 第 3 节）")
            if pending and k % 2 == 0 and k + 1 < cycles:
                d.reg_read.value = 1
                d.reg_addr.value = pending.pop(0)
            else:
                d.reg_read.value = 0
                d.reg_write.value = 0
        await self.goto(first + cycles)
        if int(d.reg_rvalid.value) != 0:
            raise BusError(f"沿 {first + cycles}: rst_n=0 期间 reg_rvalid=1（应为 0）")
        d.reg_read.value = 0
        return await self.reset_release()

    # ------------------------------------------------------------- 访问
    def _idle(self):
        self.dut.reg_read.value = 0
        self.dut.reg_write.value = 0

    async def write(self, addr: int, data: int, at: int | None = None) -> int:
        """发一次写；返回它被采样的沿号。之后台架停在下一沿的槽位（可紧接下一次访问）。"""
        if at is not None:
            await self.goto(at)
        e = self.slot()
        d = self.dut
        d.reg_write.value = 1
        d.reg_read.value = 0
        d.reg_addr.value = addr
        d.reg_wdata.value = data & 0xFFFF_FFFF_FFFF_FFFF
        await Timer(PERIOD_NS, unit="ns")
        self._idle()
        return e

    async def writes(self, items, at: int | None = None) -> list[int]:
        """连续写（相邻两拍，间隔 0）。"""
        if at is not None:
            await self.goto(at)
        return [await self.write(a, v) for a, v in items]

    async def read_raw(self, addr: int, at: int | None = None, timeout: int = READ_TIMEOUT):
        """发一次读，等应答。返回 (采样沿 E, 应答沿 A, 数据)。超时抛 BusError。
        检查应答只有一拍；返回时台架停在 A+1 的槽位（应答后的下一拍，可发下一次访问）。"""
        if at is not None:
            await self.goto(at)
        e = self.slot()
        d = self.dut
        if int(d.reg_rvalid.value) != 0:
            raise BusError(f"沿 {e}: 没有读在途时 reg_rvalid=1（多余的应答）")
        d.reg_read.value = 1
        d.reg_write.value = 0
        d.reg_addr.value = addr
        await Timer(PERIOD_NS, unit="ns")
        self._idle()
        k = 1
        while True:
            if int(d.reg_rvalid.value) == 1:
                break
            if k >= timeout:
                raise BusError(f"读 reg {addr:#x}（沿 {e} 采样）在 {timeout} 拍内没有应答")
            await Timer(PERIOD_NS, unit="ns")
            k += 1
        a = e + k
        val = d.reg_rdata.value
        if not val.is_resolvable:
            raise BusError(f"读 reg {addr:#x}（沿 {e}）应答的 reg_rdata 含 X/Z: {val}")
        data = int(val)
        await Timer(PERIOD_NS, unit="ns")
        if int(d.reg_rvalid.value) != 0:
            raise BusError(f"读 reg {addr:#x}（沿 {e}）: reg_rvalid 在沿 {a} 和 {a + 1} 连续两拍为 1（应恰好一拍）")
        self.reads += 1
        self.max_lat = max(self.max_lat, k)
        self.lat_hist[k] = self.lat_hist.get(k, 0) + 1
        return e, a, data

    async def read(self, addr: int, at: int | None = None) -> int:
        """不应等待的读：断言读延迟恰好 1 拍（spec 第 2 节），返回数据。"""
        e, a, data = await self.read_raw(addr, at)
        if a - e != 1:
            raise BusError(f"读 reg {addr:#x}（沿 {e} 采样）延迟 {a - e} 拍，spec 第 2 节要求不忙时固定 1 拍")
        self.fixed_reads = getattr(self, "fixed_reads", 0) + 1
        return data

    async def idle(self, cycles: int):
        await self.goto(self.slot() + cycles)
