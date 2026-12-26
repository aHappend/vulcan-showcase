"""isqrt32 的共享台架：参考模型（spec/architecture.md 第 3-6 节）和逐拍 softreg 总线驱动。

时序约定（与 spec 第 2 节一致）：
- 时钟 start_high=False：0 ns 低，5 ns 上升沿，10 ns 下降沿。
- 每一拍 Bus.step() 先驱动下一个上升沿（沿 e）要采样的输入，同时让模型按沿 e 的输入走一步，
  然后等下降沿：这时沿 e 刚过，寄存器输出就是沿 e 之后的值。
- 沿 e 采到的读，按 spec 第 4 节，在沿 e 之后那一拍给 reg_rvalid=1（被沿 e+1 采样）：
  所以在 step(沿 e) 的下降沿就应看到它。延迟记作 lat = 应答所在的沿 - 读被采样的沿 + 1（spec 的 1 拍 = 1）。
- 应答按序配给最早的未应答读；没有未应答读却 rvalid=1 是多余脉冲；读 1023 拍未应答是超时。
- strict=True（test_regs）另外要求：lat 恰好 1，rvalid=0 时 reg_rdata=0。
- 模型的读期望在读被采样的那个沿取“沿前的值”（spec 第 4 节），同一沿的写之后才生效。
"""

import math
from collections import deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

L = 17
ID_VALUE = 0x0069737172743332
A_ID, A_X, A_STATUS, A_RESULT, A_ACC, A_IGN = range(6)
NAMES = {0: "ID", 1: "X", 2: "STATUS", 3: "RESULT", 4: "ACCEPT_CNT", 5: "IGNORE_CNT"}
M32 = 0xFFFFFFFF
M64 = (1 << 64) - 1
ADDR_SPACE = 1 << 18
READ_TIMEOUT = 1023


def ref(x):
    """Python 参考模型：r = isqrt(x)，rem = x - r*r。"""
    r = math.isqrt(x)
    return r, x - r * r


def result_word(x):
    r, rem = ref(x)
    return (rem << 32) | r


def aname(a):
    return f"{NAMES[a]}({a})" if a in NAMES else f"表外地址 {a:#x}"


class Model:
    """spec 第 3/5/6 节的逐沿模型。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self.x = 0
        self.busy = 0
        self.done = 0
        self.k = 0
        self.result = 0
        self.acc = 0
        self.ign = 0
        self.t0 = None

    def value(self, a):
        if a == A_ID:
            return ID_VALUE
        if a == A_X:
            return self.x
        if a == A_STATUS:
            return self.busy | (self.done << 1)
        if a == A_RESULT:
            return self.result
        if a == A_ACC:
            return self.acc
        if a == A_IGN:
            return self.ign
        return 0

    def state(self):
        return (f"模型沿前状态: X={self.x:#x} busy={self.busy} done={self.done} "
                f"RESULT={self.result:#x} ACCEPT_CNT={self.acc} IGNORE_CNT={self.ign} "
                f"最近被接受的写在沿 {self.t0}")

    def edge(self, e, rst_n, read, write):
        """沿 e 的输入；返回读的期望（沿前值），复位沿返回 None。"""
        if not rst_n:
            self.reset()
            return None
        val = self.value(read) if read is not None else None
        pre_busy = self.busy
        if self.busy:
            self.k += 1
            if self.k == L:
                self.result = result_word(self.x)
                self.busy = 0
                self.done = 1
        if write is not None and write[0] == A_X:
            if pre_busy:
                self.ign = (self.ign + 1) & M32
            else:
                self.x = write[1] & M32
                self.busy = 1
                self.done = 0
                self.k = 0
                self.acc = (self.acc + 1) & M32
                self.t0 = e
        return val


class Bus:
    def __init__(self, dut, strict=False, use_model=True, noise_rng=None):
        self.dut = dut
        self.strict = strict
        self.use_model = use_model
        self.model = Model()
        self.edge = 0
        self.open = deque()  # (沿, 地址, 期望)
        self.cur = {}
        self.noise_rng = noise_rng
        self.reads_answered = 0
        self.lat_seen = {}
        self.last_rst_edge = 0
        self._fe = FallingEdge(dut.clk)

    def _set(self, name, v):
        if self.cur.get(name) != v:
            getattr(self.dut, name).value = v
            self.cur[name] = v

    def rel(self, e):
        t0 = self.model.t0
        if t0 is None:
            return f"沿 {e}"
        return f"沿 {e}（最近被接受的写 t0={t0}，t0+{e - t0}）"

    async def step(self, rst_n=1, read=None, write=None):
        """驱动一拍。read: 地址；write: (地址, 数据)。返回本拍收到的应答 (地址, 读被采样的沿, 数据) 或 None。"""
        assert read is None or write is None, "台架不在同一拍同时读写（shell 不会这样做）"
        self.edge += 1
        e = self.edge
        self._set("rst_n", rst_n)
        self._set("reg_read", 1 if read is not None else 0)
        self._set("reg_write", 1 if write is not None else 0)
        if read is not None:
            self._set("reg_addr", read)
        elif write is not None:
            self._set("reg_addr", write[0])
            self._set("reg_wdata", write[1] & M64)
        elif self.noise_rng is not None:
            # 没有选通时地址和数据乱跳：设计不应理会它们
            self._set("reg_addr", self.noise_rng.getrandbits(18))
            self._set("reg_wdata", self.noise_rng.getrandbits(64))
        pre_state = self.model.state() if self.use_model else ""
        exp = self.model.edge(e, rst_n, read, write) if self.use_model else None
        if not rst_n:
            self.last_rst_edge = e
        if read is not None and rst_n:
            self.open.append((e, read, exp, pre_state))

        await self._fe

        try:
            rv = int(self.dut.reg_rvalid.value)
        except ValueError:
            raise AssertionError(f"{self.rel(e)} 之后 reg_rvalid 不是 0/1：{self.dut.reg_rvalid.value}")
        if rv:
            if not self.open:
                why = ""
                if self.last_rst_edge == e:
                    why = "（这个沿采到 rst_n=0：复位沿上的读不应答，复位后也不应有 rvalid）"
                raise AssertionError(
                    f"{self.rel(e)} 之后 reg_rvalid=1，但没有等待应答的读：多余的 rvalid 脉冲{why}")
            re, ra, rexp, rstate = self.open.popleft()
            lat = e - re + 1
            self.lat_seen[lat] = self.lat_seen.get(lat, 0) + 1
            data = int(self.dut.reg_rdata.value)
            if self.strict and lat != 1:
                raise AssertionError(
                    f"读 {aname(ra)}（{self.rel(re)} 采样）的 reg_rvalid 晚了：出现在沿 {e} 之后，"
                    f"读延迟 {lat} 拍，spec 第 4 节要求恰好 1 拍（沿 {re} 之后那一拍）")
            if self.use_model and data != rexp:
                raise AssertionError(
                    f"读 {aname(ra)}（{self.rel(re)} 采样）读到 {data:#018x}，期望 {rexp:#018x}；{rstate}")
            self.reads_answered += 1
            return (ra, re, data)
        if self.strict:
            if self.open and self.open[0][0] == e:
                raise AssertionError(
                    f"读 {aname(self.open[0][1])}（{self.rel(e)} 采样）在沿 {e} 之后那一拍没有 reg_rvalid："
                    f"spec 第 4 节要求读延迟恰好 1 拍")
            d = int(self.dut.reg_rdata.value)
            if d != 0:
                raise AssertionError(
                    f"{self.rel(e)} 之后 reg_rvalid=0 但 reg_rdata={d:#018x}：spec 第 4 节要求 rvalid=0 时 rdata=0")
        if self.open and e - self.open[0][0] >= READ_TIMEOUT:
            re, ra = self.open[0][0], self.open[0][1]
            raise AssertionError(
                f"读 {aname(ra)}（{self.rel(re)} 采样）过了 {READ_TIMEOUT} 拍仍没有 reg_rvalid：板上会读到 0xBBBBBBBBBBBBBBBB")
        return None

    async def idle(self, n):
        """空闲 n 拍（在途读的应答照常配对，并由 step() 按模型检查）。"""
        for _ in range(n):
            await self.step()

    async def read(self, a):
        """发一个读，等它的应答（不允许有别的读在途），返回 (数据, 读被采样的沿)。"""
        assert not self.open, "read() 前还有未应答的读"
        r = await self.step(read=a)
        e = self.edge
        while r is None:
            r = await self.step()
        return r[2], e

    async def write(self, a, d):
        r = await self.step(write=(a, d))
        return r

    async def reset(self, n=3, reads=None):
        """rst_n=0 保持 n 拍；reads: 复位拍上发出的读地址（不应应答）。"""
        for i in range(n):
            ra = reads[i % len(reads)] if reads else None
            r = await self.step(rst_n=0, read=ra)
            if r is not None:
                raise AssertionError(f"沿 {self.edge}（rst_n=0）之后收到应答 {r}")


async def start(dut, **kw):
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    Clock(dut.clk, 10, unit="ns").start(start_high=False)
    bus = Bus(dut, **kw)
    bus.cur.update(rst_n=0, reg_read=0, reg_write=0, reg_addr=0, reg_wdata=0)
    await bus.reset(4)
    await bus.idle(2)
    return bus
