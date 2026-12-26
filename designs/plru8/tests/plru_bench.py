"""plru8 的 softreg 总线台架（Verifier 的，按 spec 第 5 节和合同 BUS 写，不读 RTL）。

每拍只等一个 FallingEdge：下降沿驱动下一拍的输入，下一个下降沿时刚过的上升沿已采样它们，
寄存器输出就是那一沿之后的值。每个上升沿 t（edge 编号）按顺序：
  1. rst_n 为低：模型复位，要求 reg_rvalid = 0（spec 5.6），这拍的读写忽略；
  2. 否则：读先取模型快照作为期望（读到的是沿 t 之前的状态，spec 5.1），写再生效；
  3. reg_rvalid 为 1：配给最早的未应答读，比对 reg_rdata；没有未应答读就是多余的 rvalid（失败）；
  4. 最早的未应答读超过 1023 拍还没有应答：失败。
应答按顺序配给读，不假定固定延迟；延迟记在 lat_min / lat_max。
每一次读都和模型比对，失败消息给出拍号、寄存器、读到的值、期望值和模型的上下文。
"""

import random
from collections import Counter, deque

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

from plru_model import MASK64, Plru8Regs, regname

TIMEOUT = 1023


class Bus:
    def __init__(self, dut, noise_seed=None):
        self.dut = dut
        self.m = Plru8Regs()
        self.edge = 0
        self.pending = deque()   # (edge, addr, want, rid)
        self.hist = deque(maxlen=10)
        self.drv = {}
        self.armed = False       # 第一次复位沿之后才检查 rvalid
        self.reads_issued = 0
        self.rvalids = 0
        self.lat_min = None
        self.lat_max = 0
        self.capture = None
        self.last_got = None
        self.stats = Counter()
        # 空闲拍里随机摆动 reg_addr / reg_wdata（没有选通时它们不应有任何作用）
        self.noise = random.Random(noise_seed) if noise_seed is not None else None

    def _set(self, name, v):
        if self.drv.get(name) != v:
            getattr(self.dut, name).value = v
            self.drv[name] = v

    def _int(self, sig, what):
        v = sig.value
        if not v.is_resolvable:
            self.fail(f"{what} 不是确定值（{v}）")
        return int(v)

    def fail(self, msg):
        raise AssertionError(f"edge {self.edge}: {msg}; 最近的总线操作: {self._hist()}")

    def _hist(self):
        out = []
        for e, rd, wr, rst in self.hist:
            if rst:
                out.append(f"{e}:rst")
            else:
                p = []
                if rd is not None:
                    p.append(f"R {regname(rd)}")
                if wr is not None:
                    p.append(f"W {regname(wr[0])}={wr[1]:#x}")
                out.append(f"{e}:" + ("+".join(p) if p else "idle"))
        return ", ".join(out)

    async def start(self, reset_cycles=4):
        """启动时钟；rst_n 先为高两拍（不检查），再拉低 reset_cycles 拍，放开后空闲 3 拍。"""
        Clock(self.dut.clk, 10, unit="ns").start()
        for n in ("reg_read", "reg_write", "reg_addr", "reg_wdata"):
            self._set(n, 0)
        self._set("rst_n", 1)
        await FallingEdge(self.dut.clk)
        await self.idle(2)
        await self.reset(reset_cycles)
        await self.idle(3)

    async def step(self, rd=None, wr=None, rst=False):
        """一拍。rd：读的地址；wr：(地址, 数据)。同拍读写共用一根 reg_addr，所以地址必须相同。"""
        if rd is not None and wr is not None and rd != wr[0]:
            raise ValueError("台架错误：同拍读写必须是同一地址（只有一根 reg_addr）")
        if rd is not None:
            addr = rd
        elif wr is not None:
            addr = wr[0]
        elif self.noise is not None:
            addr = self.noise.getrandbits(18)
        else:
            addr = self.drv.get("reg_addr", 0)
        self._set("reg_read", 1 if rd is not None else 0)
        self._set("reg_write", 1 if wr is not None else 0)
        self._set("reg_addr", addr)
        if wr is not None:
            self._set("reg_wdata", wr[1] & MASK64)
        elif self.noise is not None:
            self._set("reg_wdata", self.noise.getrandbits(64))
        self._set("rst_n", 0 if rst else 1)
        await FallingEdge(self.dut.clk)
        e = self.edge
        self.hist.append((e, rd, wr, rst))
        if rst:
            if self.pending:
                ei, a, want, rid = self.pending[0]
                self.fail(f"复位沿到来时，edge {ei} 发出的 {regname(a)} 读仍未应答（台架在复位前留了空闲拍）")
            self.m.reset()
            self.armed = True
            if self._int(self.dut.reg_rvalid, "reg_rvalid") != 0:
                self.fail("rst_n 为低的沿之后 reg_rvalid = 1，spec 5.6 要求为 0（复位期间的读不应答）")
        elif self.armed:
            if rd is not None:
                self.pending.append((e, rd, self.m.read(rd), self.reads_issued))
                self.reads_issued += 1
            if wr is not None:
                self.m.write(wr[0], wr[1] & MASK64)
            if self._int(self.dut.reg_rvalid, "reg_rvalid"):
                if not self.pending:
                    self.fail("reg_rvalid = 1，但没有未应答的读（多余的 rvalid 脉冲；每次读应恰好一个）")
                ei, a, want, rid = self.pending.popleft()
                got = self._int(self.dut.reg_rdata, "reg_rdata")
                lat = e - ei + 1
                if self.lat_min is None or lat < self.lat_min:
                    self.lat_min = lat
                if lat > self.lat_max:
                    self.lat_max = lat
                self.rvalids += 1
                self.last_got = got
                if got != want:
                    self.fail(f"读 {regname(a)}（地址 {a:#07x}，edge {ei} 发出，{lat} 拍后应答）"
                              f"读到 {got:#x}，期望 {want:#x}；{self.m.describe(a)}")
                if self.capture is not None:
                    self.capture[rid] = got
            if self.pending and e - self.pending[0][0] + 1 > TIMEOUT:
                ei, a, want, rid = self.pending[0]
                self.fail(f"edge {ei} 发出的 {regname(a)} 读 {TIMEOUT} 拍内没有 reg_rvalid 应答")
        self.edge += 1

    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def reset(self, n, rd=None, wr=None):
        """拉低 rst_n n 拍；rd/wr 给出时在复位拍里照样发（spec 第 1 节：应被忽略）。"""
        for _ in range(n):
            await self.step(rd=rd, wr=wr, rst=True)

    async def write(self, a, d):
        await self.step(wr=(a, d))

    async def drain(self):
        while self.pending:
            await self.step()

    async def read(self, a):
        """发一个读并等它的应答（与模型比对后）返回读到的值。"""
        rid = self.reads_issued
        await self.step(rd=a)
        while self.rvalids <= rid:
            await self.step()
        return self.last_got

    async def read_many(self, addrs):
        """背靠背发出一串读，等全部应答，返回读到的值（每个都已与模型比对）。"""
        self.capture = {}
        rids = []
        for a in addrs:
            rids.append(self.reads_issued)
            await self.step(rd=a)
        await self.drain()
        cap, self.capture = self.capture, None
        return [cap[r] for r in rids]
