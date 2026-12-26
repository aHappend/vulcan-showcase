"""crc32_stream 的逐拍寄存器总线驱动 + 参考模型（Verifier 的测试共用）。

只经端口：驱动 rst_n / reg_read / reg_write / reg_addr / reg_wdata，采样 reg_rvalid / reg_rdata。

时序约定（spec/architecture.md §4）：
- 每个 op 对应一个 clk 上升沿 e。上一沿之后驱动该沿的输入，ReadOnly 采样“沿 e 将采到的”输出，然后等沿 e。
- 沿 e 上：rst_n=0 -> 模型复位，在途读全部丢弃（R-8）；否则读先按 R-4/R-5 取期望值（沿 e 之前的写），写再生效。
- 每个 reg_rvalid=1 的采样按序配对最早的在途读（不依赖读延迟），比较整 64 位 reg_rdata；
  没有在途读时出现 reg_rvalid=1 即判多余应答（R-7、R-8）；读在 1023 拍内未应答判超时。
- strict=True 时每个应答的延迟必须恰好是 R-3 的 2 拍（沿 t 接受、沿 t+2 采到）。
- 空闲拍的 reg_addr / reg_wdata 填随机垃圾（R-1：只有 strobe 为 1 的沿才接受）。
"""
import random
import zlib
from collections import deque

from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

START, DATA, LAST_BYTES, CRC, COUNT = 0, 1, 2, 3, 4
M64 = (1 << 64) - 1
NAMES = {START: "START", DATA: "DATA", LAST_BYTES: "LAST_BYTES", CRC: "CRC", COUNT: "COUNT"}
READ_TIMEOUT = 1023
SPEC_READ_LATENCY = 2
PERIOD_NS = 10


def rname(a):
    return NAMES.get(a, f"undef[{a:#x}]")


# op: (rst, wr, rd, addr, data, label, expect)
def IDLE():
    return (False, False, False, None, None, "", None)


def W(addr, data, label=""):
    return (False, True, False, addr, data & M64, label, None)


def R(addr, label="", expect=None):
    return (False, False, True, addr, None, label, expect)


def RW(addr, data, label="", expect=None):
    return (False, True, True, addr, data & M64, label, expect)


def RST(wr=False, rd=False, addr=None, data=None, label="reset"):
    return (True, wr, rd, addr, data, label, None)


def idles(n):
    return [IDLE() for _ in range(n)]


class Model:
    """§2/§3 的参考：CRC 用 zlib.crc32 增量计算（内部状态的取反值即读出值）。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.crc = 0
        self.count = 0
        self.p = 8

    def write(self, addr, v):
        if addr == START:
            self.reset()
        elif addr == DATA:
            n = self.p
            self.crc = zlib.crc32(v.to_bytes(8, "little")[:n], self.crc)
            self.count = (self.count + n) & M64
            self.p = 8
        elif addr == LAST_BYTES:
            if 1 <= v <= 8:
                self.p = v
        # CRC、COUNT、未定义编号：无效果

    def read(self, addr):
        if addr == CRC:
            return self.crc
        if addr == COUNT:
            return self.count
        return 0


def word_from(chunk, garbage="random"):
    """把 <=8 字节拼成 64 位小端字；不足 8 字节时高字节填非零垃圾。"""
    pad = 8 - len(chunk)
    if pad:
        if garbage == "ff":
            g = b"\xff" * pad
        else:
            g = bytes(random.randint(1, 255) for _ in range(pad))
        chunk = chunk + g
    return int.from_bytes(chunk, "little")


def frame_writes(data, start_val=None, gap_prob=0.0, max_gap=3, garbage="random"):
    """按合同的帧协议给出 op：START，DATA 字；帧尾不足 8 字节时紧接在最后一个 DATA 之前写 LAST_BYTES。"""
    ops = [W(START, random.getrandbits(64) if start_val is None else start_val, "START")]
    L = len(data)
    for i in range(0, L, 8):
        chunk = data[i:i + 8]
        if gap_prob and random.random() < gap_prob:
            ops += idles(random.randint(1, max_gap))
        if len(chunk) < 8:
            ops.append(W(LAST_BYTES, len(chunk), "LAST_BYTES"))
        ops.append(W(DATA, word_from(chunk, garbage), f"DATA@{i}"))
    return ops


class Bus:
    def __init__(self, dut, strict=False, name=""):
        self.dut = dut
        self.strict = strict
        self.name = name
        self.model = Model()
        self.pending = deque()
        self.edge = 0
        self.armed = False
        self.latencies = []
        self.issued = 0
        self.answered = 0
        self.dropped = 0
        self.writes = 0

    async def start(self):
        d = self.dut
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        Clock(d.clk, PERIOD_NS, unit="ns").start(start_high=False)
        await self.run([RST() for _ in range(3)])

    def _t(self, e):
        return f"edge {e} (t={PERIOD_NS * e + PERIOD_NS // 2} ns)"

    async def run(self, ops):
        d = self.dut
        for op in ops:
            rst, wr, rd, addr, data, label, expect = op
            if addr is None:
                addr = random.getrandbits(18)
            if data is None:
                data = random.getrandbits(64)
            d.rst_n.value = 0 if rst else 1
            d.reg_write.value = 1 if wr else 0
            d.reg_read.value = 1 if rd else 0
            d.reg_addr.value = addr
            d.reg_wdata.value = data
            await ReadOnly()
            self._observe()
            await RisingEdge(d.clk)
            self._apply(rst, wr, rd, addr, data, label, expect)
            self.edge += 1

    def _apply(self, rst, wr, rd, addr, data, label, expect):
        e = self.edge
        m = self.model
        if rst:
            m.reset()
            self.dropped += len(self.pending)
            self.pending.clear()
            self.armed = True
            return
        if rd:
            want = m.read(addr)
            if expect is not None and want != expect:
                raise AssertionError(
                    f"[test bug] {self._t(e)}: reference model predicts {want:#x} for {rname(addr)} "
                    f"({label}) but the test's independent expectation is {expect:#x}")
            self.pending.append((e, addr, want, label))
            self.issued += 1
        if wr:
            m.write(addr, data)
            self.writes += 1

    def _observe(self):
        if not self.armed:
            return
        n = self.edge
        d = self.dut
        if int(d.reg_rvalid.value):
            if not self.pending:
                raise AssertionError(
                    f"{self._t(n)}: reg_rvalid=1 sampled with no read outstanding (stray response; "
                    f"reads issued {self.issued}, answered {self.answered}; R-7/R-8: no read, no reg_rvalid)")
            t, a, want, label = self.pending.popleft()
            lat = n - t
            got = int(d.reg_rdata.value)
            if self.strict and lat != SPEC_READ_LATENCY:
                raise AssertionError(
                    f"{self._t(n)}: read of {rname(a)} accepted at edge {t} ({label}) answered after {lat} "
                    f"cycles, R-3 requires exactly {SPEC_READ_LATENCY} (reg_rvalid sampled at edge t+2); "
                    f"reg_rdata={got:#018x}, expected {want:#018x}")
            if got != want:
                raise AssertionError(
                    f"{self._t(n)}: read of {rname(a)} accepted at edge {t} ({label}) returned "
                    f"reg_rdata={got:#018x}, expected {want:#018x} (latency {lat})")
            self.latencies.append(lat)
            self.answered += 1
        if self.pending:
            t, a, want, label = self.pending[0]
            if n - t >= READ_TIMEOUT:
                raise AssertionError(
                    f"{self._t(n)}: read of {rname(a)} accepted at edge {t} ({label}) not answered within "
                    f"{READ_TIMEOUT} cycles (expected {want:#018x})")

    async def drain(self, extra=8):
        """等所有在途读应答（上限 1100 拍），再空闲 extra 拍看有没有多余应答。"""
        k = 0
        while self.pending and k < 1100:
            await self.run([IDLE()])
            k += 1
        assert not self.pending, f"{self._t(self.edge)}: {len(self.pending)} reads still unanswered after drain"
        await self.run(idles(extra))

    async def finish(self):
        await self.drain(16)
        assert self.issued == self.answered + self.dropped and self.answered > 0, (
            f"reads issued {self.issued}, answered {self.answered}, dropped by reset {self.dropped}")
