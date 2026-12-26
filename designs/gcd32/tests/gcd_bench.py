"""gcd32 的 softreg 总线台架：只经顶层端口驱动和观察（spec 7.1），不读内部信号。

每拍只等一个 FallingEdge（knowledge:orders/20261225-828741/verifier.md）：下降沿之前设好输入，
`await FallingEdge` 时刚过的上升沿 E 已采样这些输入，寄存器输出就是沿 E 之后的值。
spec 5.2：沿 Er 采样到的读，reg_rvalid 在沿 Er 与 Er+1 之间为 1、恰好一拍，数据是沿 Er 之前的值。
所以 step() 发出的读，在同一次 step() 返回时就能看到它的应答；没有读的拍 reg_rvalid 必须为 0。
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

from gcd_ref import (MASK64, REG_A, REG_B, REG_CTRL, REG_STATUS, REG_RESULT, REG_CYCLES,
                     ST_BUSY, ST_DONE)

POLL_LIMIT = 200  # spec 7.4：轮询 done 的上限（拍）


class Bus:
    def __init__(self, dut, period=10, unit="ns"):
        self.dut = dut
        self.edge = 0          # 已过去的上升沿数（本台架自己数，从时钟启动算起）
        self.rst = 1
        self._drv = {}         # 端口 -> 当前驱动值（只在变化时赋值）
        self.period = period
        self.unit = unit
        self.started = False
        self.first_check = True

    def _set(self, name, val):
        if self._drv.get(name) != val:
            getattr(self.dut, name).value = val
            self._drv[name] = val

    async def start(self):
        for n, v in (("rst_n", 0), ("reg_read", 0), ("reg_write", 0), ("reg_addr", 0), ("reg_wdata", 0)):
            getattr(self.dut, n).value = v
            self._drv[n] = v
        self.rst = 0
        Clock(self.dut.clk, self.period, unit=self.unit).start(start_high=False)
        self.started = True

    async def step(self, rd=None, wr=None, rst_n=None, ctx=""):
        """推进一拍。rd：读的索引；wr：(索引, 数据)；两者同拍时共用 reg_addr（必须同一索引）。
        返回读到的 64 位值（rd 为 None 时返回 None）。"""
        if rst_n is not None:
            self.rst = rst_n
        self._set("rst_n", self.rst)
        if rd is not None and wr is not None:
            assert rd == wr[0], "台架错误：同拍读写必须同一索引"
        if wr is not None:
            self._set("reg_addr", wr[0])
            self._set("reg_wdata", wr[1] & MASK64)
        elif rd is not None:
            self._set("reg_addr", rd)
        self._set("reg_read", 1 if rd is not None else 0)
        self._set("reg_write", 1 if wr is not None else 0)
        await FallingEdge(self.dut.clk)
        self.edge += 1
        rv = int(self.dut.reg_rvalid.value)
        in_reset = self.rst == 0
        if self.first_check:
            # 第一个沿之前触发器没有确定的值；从第一个采样到复位的沿之后才检查
            self.first_check = False
            if in_reset:
                return None
        if rd is not None and not in_reset:
            assert rv == 1, (f"沿 {self.edge}：读索引 {rd} 后下一拍 reg_rvalid = 0，"
                             f"spec 5.2 要求读延迟 1 拍、reg_rvalid 恰好一拍为 1 {ctx}")
            return int(self.dut.reg_rdata.value)
        if in_reset:
            assert rv == 0, (f"沿 {self.edge}：复位沿（rst_n=0）之后 reg_rvalid = 1，spec 2/5.3 要求复位期间"
                             f"读写一律忽略、不产生 reg_rvalid {ctx}")
        else:
            assert rv == 0, (f"沿 {self.edge}：这一沿没有采样到读请求，reg_rvalid 却为 1"
                             f"（spec 5.2：每个读恰好一拍应答）{ctx}")
        return None

    async def idle(self, n, ctx=""):
        for _ in range(n):
            await self.step(ctx=ctx)

    async def reset(self, cycles=4):
        if not self.started:
            await self.start()
        for _ in range(cycles):
            await self.step(rst_n=0, ctx="（复位中）")
        self.rst = 1

    async def read(self, idx, ctx=""):
        return await self.step(rd=idx, ctx=ctx)

    async def write(self, idx, data, ctx=""):
        await self.step(wr=(idx, data), ctx=ctx)


class OpResult:
    __slots__ = ("A", "B", "e0", "n_bus", "result", "cycles", "statuses")


async def gcd_op(bus, A, B, *, write_a=True, write_b=True, ctrl=1, hi_a=0, hi_b=0,
                 gap_ab=0, gap_start=0, ctx="", strict_status=True):
    """一次运算：写 A、写 B、写 CTRL 启动（沿 E0），每拍读 STATUS 直到 done，再读 RESULT 和 CYCLES。

    返回 OpResult：n_bus 是从总线外部数出的拍数——第一次读到 done=1 的读在沿 Er 采样，
    它读的是沿 Er 之前的值，此前在沿 Er-1 采样的读还读到 busy，所以 done 在沿 Er-1 置位，n = Er-1-E0（spec 5.2、5.3）。
    strict_status：每个 STATUS 读必须是 busy（0x1）或 done（0x2），第一读（沿 E0+1）必须是 busy。
    """
    c = f"A={A:#010x} B={B:#010x} {ctx}"
    if write_a:
        await bus.write(REG_A, (hi_a << 32) | A, ctx=c)
    await bus.idle(gap_ab, ctx=c)
    if write_b:
        await bus.write(REG_B, (hi_b << 32) | B, ctx=c)
    await bus.idle(gap_start, ctx=c)
    await bus.write(REG_CTRL, ctrl, ctx=c)
    e0 = bus.edge
    statuses = []
    while True:
        v = await bus.read(REG_STATUS, ctx=c)
        statuses.append(v)
        er = bus.edge
        if strict_status:
            if er == e0 + 1:
                assert v == ST_BUSY, (f"沿 {er}（E0+1，启动在沿 E0={e0} 被接受后的第一个读）：STATUS = {v:#x}，"
                                      f"spec 5.3 要求 busy=1 done=0（0x1） {c}")
            else:
                assert v in (ST_BUSY, ST_DONE), (f"沿 {er}（E0+{er - e0}）：STATUS = {v:#x}，"
                                                 f"spec 第 3 节只允许 0x1（busy）或 0x2（done），busy 与 done 不同时为 1、其余位为 0 {c}")
        if (v & 0x3) == ST_DONE:
            break
        assert er - e0 < POLL_LIMIT, (f"沿 {er}：启动（沿 {e0}）后 {POLL_LIMIT} 拍内 STATUS 没有读到 done=1 busy=0"
                                      f"（最后读到 {v:#x}） {c}")
    r = OpResult()
    r.A, r.B, r.e0 = A, B, e0
    r.n_bus = er - 1 - e0
    r.statuses = statuses
    r.result = await bus.read(REG_RESULT, ctx=c)
    r.cycles = await bus.read(REG_CYCLES, ctx=c)
    return r
