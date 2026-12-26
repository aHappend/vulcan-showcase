"""逐拍台架：在每个上升沿之前的下降沿驱动总线，ReadOnly 之后检查这一拍的 reg_rvalid
（以及 rvalid=1 时的 reg_rdata），再让参考模型走过这个上升沿。

- 每拍都比较 reg_rvalid；应答拍比较 reg_rdata（R5）。
- 长的空闲等待用一个 Timer 跳过：只在模型预计这段时间没有应答时跳；跳的同时数 reg_rvalid 的
  上升沿，必须为 0。模型用闭式推进（wdt_ref.Model.advance，与逐拍定义自检过）。
- 所有等待都有固定的拍数上限，不等输出，所以在 null 设计上也会自己结束。
"""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer

import wdt_ref as R

PERIOD_NS = 10
SKIP_MIN = 40


class Bench:
    def __init__(self, dut, label=""):
        self.dut = dut
        self.m = R.Model()
        self.expect = None          # 沿 t 之后这一拍的 (rvalid, rdata, tag)
        self.last_idle = False
        self.label = label
        self.resp = {}              # tag -> 读到的值
        self.last_resp = None
        self.reads_checked = 0
        self.cycles = 0

    async def start(self):
        d = self.dut
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        d.rst_n.value = 0
        Clock(d.clk, PERIOD_NS, unit="ns").start()

    def _fail(self, msg):
        raise AssertionError(f"[{self.label}] {msg}")

    def _check(self):
        if self.expect is None:
            return
        d = self.dut
        ev, ed, tag = self.expect
        t = self.m.edge_no
        rv = d.reg_rvalid.value
        if not rv.is_resolvable:
            self._fail(f"沿 {t} 之后这一拍 reg_rvalid 不是 0/1（{rv}）")
        rv = int(rv)
        if rv != ev:
            if ev:
                self._fail(f"沿 {t} 之后这一拍 reg_rvalid=0，应为 1：应答 {self._tagtxt(tag)}，"
                           f"期望 reg_rdata={ed:#018x}")
            self._fail(f"沿 {t} 之后这一拍 reg_rvalid=1，应为 0（此时没有应答到期；"
                       f"挂起的延时读结束沿={self.m.pend_end}）")
        if ev:
            rd = d.reg_rdata.value
            if not rd.is_resolvable:
                self._fail(f"沿 {t} 之后这一拍 reg_rdata 不是 0/1：{self._tagtxt(tag)}")
            rd = int(rd)
            if rd != ed:
                self._fail(f"沿 {t} 之后这一拍应答 {self._tagtxt(tag)}：reg_rdata={rd:#018x}，"
                           f"期望 {ed:#018x}")
            self.resp[tag] = rd
            self.last_resp = (tag, rd)
            self.reads_checked += 1

    @staticmethod
    def _tagtxt(tag):
        if tag is None:
            return "?"
        _, a, t = tag[:3]
        return f"沿 {t} 的读 {R.name(a)}"

    async def step(self, op=None, addr=0, data=0, rst_n=1):
        d = self.dut
        await FallingEdge(d.clk)
        d.rst_n.value = rst_n
        d.reg_read.value = 1 if op == 'r' else 0
        d.reg_write.value = 1 if op == 'w' else 0
        d.reg_addr.value = addr if op else 0
        d.reg_wdata.value = (data & R.M64) if op == 'w' else 0
        await ReadOnly()
        self._check()
        self.expect = self.m.edge(op, addr, data, rst_n)
        self.last_idle = op is None and rst_n == 1
        self.cycles += 1
        return self.m.edge_no

    async def reset(self, n=4):
        for _ in range(n):
            await self.step(rst_n=0)
        await self.step()

    async def write(self, addr, data):
        return await self.step('w', addr, data)

    async def read_issue(self, addr):
        """只发读（不等应答），返回读所在的沿。"""
        return await self.step('r', addr)

    async def read(self, addr):
        """读并等到应答被检查过，返回读到的值。"""
        t = await self.step('r', addr)
        tag = ('r', addr, t)
        await self.idle(R.W + 1 if R.is_delay(addr) else 1)
        if tag not in self.resp:
            self._fail(f"沿 {t} 的读 {R.name(addr)} 没有应答（模型认为被挂起的延时读忽略）")
        return self.resp[tag]

    async def reads(self, addrs):
        """背靠背地每拍发一个普通读，最后返回各自读到的值。"""
        tags = []
        for a in addrs:
            t = await self.step('r', a)
            tags.append(('r', a, t))
        await self.idle(1)
        return [self.resp.get(tg) for tg in tags]

    async def idle(self, n):
        """n 个空闲沿，逐拍检查；能跳就用 Timer 跳过。"""
        while n > 0:
            if n < SKIP_MIN or not self.last_idle or self.expect[0]:
                await self.step()
                n -= 1
                continue
            t = self.m.edge_no
            lim = n
            if self.m.pend_end is not None:
                lim = min(lim, self.m.pend_end - t - 1)
            if lim < SKIP_MIN:
                await self.step()
                n -= 1
                continue
            rises = [0]

            async def watch():
                while True:
                    await RisingEdge(self.dut.reg_rvalid)
                    rises[0] += 1

            w = cocotb.start_soon(watch())
            await Timer(PERIOD_NS * (lim + 1) - 2, unit="ns")
            w.cancel()
            if rises[0]:
                self._fail(f"沿 {t + 1}..{t + lim} 之间（没有应答到期）reg_rvalid 出现了 "
                           f"{rises[0]} 次上升")
            self.m.advance(lim)
            self.expect = (0, 0, None)
            self.cycles += lim
            n -= lim

    async def check_all(self, extra=()):
        """背靠背读一遍所有映射的寄存器（每个都和模型比较）。"""
        addrs = [a for a in R.MAPPED] + list(extra)
        return await self.reads(addrs)
