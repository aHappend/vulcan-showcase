"""sincos16 测试的公共部分：参考值、softreg 总线驱动、寄存器序号（spec/architecture.md §4）。

计拍约定（全部测试一致）：
- 驱动总是在某个 clk 上升沿之后（非 ReadOnly 阶段）设置输入，由下一个上升沿 E0 采样。
- 读延迟 lat：reg_read 在沿 E0 被采样；若 reg_rvalid 在沿 E0+lat-1 之后的 ReadOnly 中为 1（即主机在沿 E0+lat
  采到它），则为 lat。spec §4.2 的“在沿 E+k 之后可见”即 lat = k+1：非 RESULT 读 k=0（lat 1），RESULT 读
  0 ≤ k ≤ 40（lat 1..41）。
- 每次读等待 reg_rvalid 都有自己的上限（spec 的界限再多几拍，以便报出实际延迟），超时立即判失败，空设计上不空等。
- 复位后服务从 R+4 开始（R：第一个采样到 rst_n=1 的沿）：reset() 释放后等到下一次访问在 R+after 被采样。
"""
import math

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge

# 寄存器序号（spec §4）
ID, INFO, PHASE, PHASE_REF, RESULT, CONTROL = 0, 1, 2, 3, 4, 5
SIN_MAXERR, SIN_CNT0, SIN_CNT1, SIN_CNT2, SIN_CNTGT2 = 8, 9, 10, 11, 12
COS_MAXERR, COS_CNT0, COS_CNT1, COS_CNT2, COS_CNTGT2 = 13, 14, 15, 16, 17
TOTAL = 18
STATS_REGS = list(range(8, 19))
STAT_NAMES = {8: "SIN_MAXERR", 9: "SIN_CNT0", 10: "SIN_CNT1", 11: "SIN_CNT2", 12: "SIN_CNTGT2",
              13: "COS_MAXERR", 14: "COS_CNT0", 15: "COS_CNT1", 16: "COS_CNT2", 17: "COS_CNTGT2",
              18: "TOTAL"}
ID_VALUE = 0x53494E434F533136
PLAIN_LAT = 1               # spec §4.2：非 RESULT 读在采样沿 E 之后可见（k=0）
RESULT_MAX_LAT = 41         # spec §4.2：RESULT 读 0 <= k <= 40，即 lat 1..41
WAIT_MARGIN = 8             # 等待上限比界限多几拍，以便报出实际延迟
FULL = 32767


def ref(p):
    """参考值：round(32767·sin θ), round(32767·cos θ)，θ = 2π·p/65536，双精度（全部相位无 .5 的情况）。"""
    th = 2.0 * math.pi * p / 65536.0
    return round(FULL * math.sin(th)), round(FULL * math.cos(th))


def s16(v):
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def pack_phase_ref(p, rs, rc):
    assert -32768 <= rs <= 32767 and -32768 <= rc <= 32767
    return (p & 0xFFFF) | ((rs & 0xFFFF) << 16) | ((rc & 0xFFFF) << 32)


def unpack_result(w):
    """RESULT：[15:0] sin，[31:16] cos，[47:32] 相位，[48] HAVE，[63:49] 应为 0。"""
    return s16(w), s16(w >> 16), (w >> 32) & 0xFFFF, (w >> 48) & 1, w >> 49


class Bus:
    """softreg 主机模型：一次只有一个访问在途，读等到应答（最多 1023 拍）。"""

    def __init__(self, dut):
        self.dut = dut
        self.clk = dut.clk
        self.cycle = 0          # 测试开始后经过的上升沿数
        self.reads = 0          # 发出的读次数
        self.rises = 0          # 监视到的 reg_rvalid 上升次数
        self.min_lat = {}
        self.max_lat = {}
        self._mon = None

    async def edge(self, n=1):
        for _ in range(n):
            await RisingEdge(self.clk)
            self.cycle += 1

    async def _monitor(self):
        while True:
            await RisingEdge(self.dut.reg_rvalid)
            self.rises += 1

    def start_monitor(self):
        self._mon = cocotb.start_soon(self._monitor())

    def idle_inputs(self):
        d = self.dut
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0

    async def reset(self, low=5, after=5):
        """rst_n 低 `low` 拍，然后高：设 R 为第一个采样到 rst_n=1 的沿，返回时下一次访问在 R+after 被采样
        （spec §4.2：R+4 或更晚才保证服务，所以 after >= 4）。调用前后都处在某个上升沿之后。"""
        assert after >= 4
        self.idle_inputs()
        self.dut.rst_n.value = 0
        await self.edge(low)
        self.dut.rst_n.value = 1
        await self.edge(after)

    async def write(self, addr, data):
        d = self.dut
        d.reg_addr.value = addr
        d.reg_wdata.value = data & 0xFFFFFFFFFFFFFFFF
        d.reg_write.value = 1
        await self.edge()            # 沿 E0 采样这次写
        d.reg_write.value = 0
        d.reg_wdata.value = 0
        # 返回时处在 E0 之后：紧接着的 read() 在 E0+1 被采样（写后 0 拍读）

    async def read(self, addr, what="", bound=PLAIN_LAT):
        """读一个寄存器，返回 (值, lat)。最多等 bound+WAIT_MARGIN 拍；检查 reg_rvalid 只高一拍。"""
        d = self.dut
        d.reg_addr.value = addr
        d.reg_read.value = 1
        await self.edge()            # 沿 E0 采样这次读
        start = self.cycle
        d.reg_read.value = 0
        lat = None
        limit = bound + WAIT_MARGIN
        for k in range(1, limit + 1):
            await ReadOnly()
            if d.reg_rvalid.value.is_resolvable and int(d.reg_rvalid.value) == 1:
                lat = k
                if not d.reg_rdata.value.is_resolvable:
                    raise AssertionError(
                        f"cycle {self.cycle}: 读寄存器 {addr} {what} 应答时 reg_rdata 含 X/Z：{d.reg_rdata.value}")
                val = int(d.reg_rdata.value)
                break
            await self.edge()
        if lat is None:
            raise AssertionError(
                f"cycle {start}: 读寄存器 {addr} {what}：采样沿之后 {limit} 拍内都没有 reg_rvalid"
                f"（spec §4.2 的界限是 {bound} 拍，lat 计法见 tests/sincos_common.py）")
        self.reads += 1
        await self.edge()            # 主机在此沿采到应答
        await ReadOnly()
        rv = d.reg_rvalid.value
        if rv.is_resolvable and int(rv) != 0:
            raise AssertionError(
                f"cycle {self.cycle}: 读寄存器 {addr} {what}：reg_rvalid 在应答后的下一拍仍为 1（应只高一拍）")
        await self.edge()
        self.min_lat[addr] = min(self.min_lat.get(addr, lat), lat)
        self.max_lat[addr] = max(self.max_lat.get(addr, lat), lat)
        return val, lat

    async def read_plain(self, addr, what=""):
        """非 RESULT 的读：spec §4.2 规定恰好下一拍应答（lat == 1）。"""
        val, lat = await self.read(addr, what, PLAIN_LAT)
        assert lat == PLAIN_LAT, (
            f"cycle {self.cycle}: 读寄存器 {addr} {what}：reg_rvalid 在采样沿 E 之后第 {lat - 1} 个沿之后才可见，"
            f"spec §4.2 要求在沿 E 之后即可见（k=0）")
        return val

    async def read_result(self, what=""):
        val, lat = await self.read(RESULT, what, RESULT_MAX_LAT)
        assert 1 <= lat <= RESULT_MAX_LAT, (
            f"cycle {self.cycle}: 读 RESULT {what}：reg_rvalid 在采样沿 E 之后 E+{lat - 1} 才可见，"
            f"spec §4.2 要求 0 <= k <= 40")
        return val, lat

    def check_rvalid_count(self):
        assert self.rises == self.reads, (
            f"cycle {self.cycle}: reg_rvalid 上升 {self.rises} 次，但只发了 {self.reads} 次读"
            f"（有多余的 reg_rvalid 脉冲，或某次应答不是单独一个脉冲）")
