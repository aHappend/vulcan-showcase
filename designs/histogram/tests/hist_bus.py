"""softreg 寄存器总线驱动（cocotb），只经顶层端口。

时基：clk 周期 10 ns。驱动在每个下降沿做两件事：先采样输出（寄存器输出在这一周期稳定，等于下一个上升沿
采到的值），再设置输入（下一个上升沿采到）。self.e 是“当前正在设置输入的那个上升沿”的编号。

每一次读都核对 R-6：在沿 k 采到的读，reg_rvalid 恰好在沿 k+24 被采为 1，只这一拍；其他任何一沿
reg_rvalid=1（没有读在等）都算失败，缺失也算失败。所以总线上每一拍都被检查。
R-7：读的 rvalid 那一沿（k+24）就可以发起下一次访问；read() 返回时 self.e == k+24，下一次访问默认紧贴
k+24，gap 参数可以再空几拍。
期望值：write() 同步更新参考模型，read() 发起时从模型取期望值（= 沿 < k 的所有写和清零之后的状态，R-5）。
"""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge
from cocotb.utils import get_sim_time

from hist_model import (READ_LATENCY, REG_MAX_BIN, REG_STAT_CLEARS, REG_STAT_LAST, REG_STAT_WRITES,
                        REG_TOTAL, REG_ID, BIN_BASE, REG_SAMPLE, REG_CLEAR, M64, reg_name)


class Bus:
    def __init__(self, dut, model, rng=None):
        self.dut = dut
        self.m = model
        self.rng = rng
        self.e = 0
        self.pending = {}   # 期望出 rvalid 的沿 -> (addr, 发起沿)
        self.got = {}
        self.reads = 0
        self.writes = 0
        self.reads_dropped = 0
        self.max_gap_seen = 0
        self.junk = random.Random(0x7A11)

    # ---- 底层 ----
    def _idle_inputs(self):
        """没有选通的拍：reg_read=reg_write=0，reg_addr/reg_wdata 送随机值（只有选通那一沿的地址和数据有意义，
        设计不得在选通之后再取端口上的值）。用单独的随机源，不影响测试本身的激励序列。"""
        self.dut.reg_read.value = 0
        self.dut.reg_write.value = 0
        self.dut.reg_addr.value = self.junk.getrandbits(18)
        self.dut.reg_wdata.value = self.junk.getrandbits(64)

    async def _advance(self):
        await FallingEdge(self.dut.clk)
        self.e += 1
        e = self.e
        rv = self.dut.reg_rvalid.value
        if not rv.is_resolvable:
            raise AssertionError(f"edge {e} (t={get_sim_time('ns')} ns): reg_rvalid is X/Z ({rv})")
        rv = int(rv)
        if e in self.pending:
            addr, k = self.pending[e]
            if not rv:
                raise AssertionError(
                    f"read of {reg_name(addr)} (index {addr:#07x}) captured at edge {k}: reg_rvalid=0 at edge "
                    f"{e} = k+{READ_LATENCY} (t={get_sim_time('ns')} ns); R-6 wants reg_rvalid=1 exactly at k+24")
            d = self.dut.reg_rdata.value
            if not d.is_resolvable:
                raise AssertionError(f"edge {e}: reg_rdata is X/Z with reg_rvalid=1 ({d}), read of {reg_name(addr)}")
            self.got[e] = int(d)
            del self.pending[e]
        elif rv:
            due = sorted(self.pending.items())
            raise AssertionError(
                f"edge {e} (t={get_sim_time('ns')} ns): reg_rvalid=1 but no read is due at this edge "
                f"(reads due: {[(ed, reg_name(a), 'issued@' + str(k)) for ed, (a, k) in due] or 'none'}); "
                f"R-6: rvalid only at k+24 of a read captured at edge k, for exactly one cycle")
        self._idle_inputs()

    async def start(self, reset_cycles=5):
        d = self.dut
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        Clock(d.clk, 10, unit="ns").start()
        await self.reset(reset_cycles)

    async def reset(self, cycles=4, strobes=False):
        """rst_n 低 cycles 拍（同步）；strobes=True 时复位期间每拍都送 SAMPLE/CLEAR 写选通（R-10：忽略）。"""
        assert not self.pending, "reset with a read in flight is not tested"
        d = self.dut
        for i in range(cycles):
            d.rst_n.value = 0
            if strobes:
                d.reg_write.value = 1
                d.reg_addr.value = REG_SAMPLE if i % 2 == 0 else REG_CLEAR
                d.reg_wdata.value = 0x0123456789ABCDEF ^ (i * 0x1111111111111111)
            await self._advance()
        d.rst_n.value = 1
        # 复位释放前一拍端口上留着一次 SAMPLE 写的地址/数据（不带选通），R-10：不得当成访问
        d.reg_addr.value = REG_SAMPLE
        d.reg_wdata.value = 0x5A5A5A5A5A5A5A5A
        self.m.reset()

    async def read_cut_by_reset(self, addr, d, cycles=1, strobes=False):
        """R-10：沿 k 发起读，沿 k+d（1 <= d <= 23）起 rst_n 低 cycles 拍。这次读必须丢弃：不登记 rvalid，
        之后任何一沿出 rvalid（包括本来的 k+24）都由 _advance 判为失败。"""
        assert 1 <= d <= READ_LATENCY - 1 and not self.pending
        dd = self.dut
        k = self.e
        dd.reg_read.value = 1
        dd.reg_addr.value = addr
        self.reads_dropped += 1
        await self._advance()            # 沿 k 采到读
        for _ in range(d - 1):           # 沿 k+1 .. k+d-1：空闲
            await self._advance()
        assert self.e == k + d
        await self.reset(cycles, strobes)  # rst_n 在沿 k+d .. k+d+cycles-1 被采为 0

    async def idle(self, n=1):
        for _ in range(n):
            await self._advance()

    # ---- 访问 ----
    async def write(self, addr, data):
        d = self.dut
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data & M64
        self.m.write(addr, data)
        self.writes += 1
        await self._advance()

    async def sample(self, w):
        await self.write(REG_SAMPLE, w)

    async def burst(self, words):
        """每拍一次 SAMPLE 写，背靠背。"""
        for w in words:
            await self.write(REG_SAMPLE, w)

    async def clear(self, data=0):
        await self.write(REG_CLEAR, data)

    async def read(self, addr, ctx="", gap=0, expect=None):
        """发起读并核对：rvalid 在 k+24、值等于模型。返回读到的值。gap：返回前再空几拍（0：下一次访问在 k+24）。"""
        want = self.m.read(addr) if expect is None else expect
        d = self.dut
        k = self.e
        d.reg_read.value = 1
        d.reg_addr.value = addr
        self.pending[k + READ_LATENCY] = (addr, k)
        self.reads += 1
        for _ in range(READ_LATENCY):
            await self._advance()
        got = self.got.pop(k + READ_LATENCY)
        if got != want:
            raise AssertionError(
                f"read of {reg_name(addr)} (index {addr:#07x}) captured at edge {k}: got {got:#x}, "
                f"model wants {want:#x}{' — ' + ctx if ctx else ''} "
                f"[model: TOTAL={self.m.total} MAX_BIN={self.m.max_bin():#04x} writes={self.m.stat_writes} "
                f"clears={self.m.stat_clears}]")
        if gap:
            self.max_gap_seen = max(self.max_gap_seen, gap)
            await self.idle(gap)
        return got

    def _gap(self):
        # 扫桶时大多数紧贴 k+24（R-7 允许的最早一沿），少数空 1..3 拍
        if self.rng is None:
            return 0
        r = self.rng.random()
        return 0 if r < 0.75 else self.rng.randint(1, 3)

    async def dump(self, ctx, order=None):
        """读全部 256 个桶、TOTAL、MAX_BIN、三个状态寄存器，逐个与模型比较。"""
        idx = list(range(256)) if order is None else order
        if self.rng is not None and order is None and self.rng.random() < 0.5:
            self.rng.shuffle(idx)
        for i in idx:
            await self.read(BIN_BASE + i, ctx, gap=self._gap())
        for a in (REG_TOTAL, REG_MAX_BIN, REG_STAT_WRITES, REG_STAT_CLEARS, REG_STAT_LAST):
            await self.read(a, ctx, gap=self._gap())

    async def stats(self, ctx):
        for a in (REG_TOTAL, REG_MAX_BIN, REG_STAT_WRITES, REG_STAT_CLEARS, REG_STAT_LAST):
            await self.read(a, ctx, gap=self._gap())

    async def drain(self):
        """结束前再走 30 拍，确认没有多余的 rvalid。"""
        assert not self.pending
        await self.idle(30)


# 只读寄存器和未映射索引（含 SAMPLE/CLEAR 的各种别名）：写无效，读为 0（未映射）
UNMAPPED = [0x00008, 0x00009, 0x0000A, 0x0000F, 0x00010, 0x000FF, 0x00200, 0x00201, 0x002FF, 0x00300,
            0x01001, 0x01002, 0x10000, 0x10001, 0x10002, 0x10003, 0x10100, 0x101FF, 0x20001, 0x20002,
            0x30100, 0x3FF01, 0x3FF02, 0x1FF00, 0x3FFFF, 0x0FFFF, 0x08001, 0x04002]
READ_ONLY = [REG_ID, REG_TOTAL, REG_MAX_BIN, REG_STAT_WRITES, REG_STAT_CLEARS, REG_STAT_LAST,
             BIN_BASE + 0x00, BIN_BASE + 0x01, BIN_BASE + 0x02, BIN_BASE + 0x55, BIN_BASE + 0xFF]
