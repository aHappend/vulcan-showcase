"""softreg 总线驱动 + 逐沿参考模型比较（只经端口，不读内部信号）。

时间约定：每个 step() 在下降沿之后驱动一个总线操作（读、写或空闲），由接下来的上升沿（总线周期 n）采样，
然后等到下一个下降沿：此时 reg_rvalid / reg_rdata 是沿 n 之后那一拍的值（spec 第 2 节：读在沿 n 被采样，
应答在其后一拍），立即比较。读和 rvalid 按顺序配对，不假设读延迟；1023 拍没有应答算超时，
没有在途读时出现 rvalid 算多余应答。期望值来自 bcd_ref.RegModel（读看到沿前的值）。
"""

from collections import deque

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

from bcd_ref import RegModel, reg_name, R_STATUS

TIMEOUT = 1023
CLK_NS = 10


def fmt_status(v):
    return (f"DONE={v & 1} BUSY={(v >> 1) & 1} ERR={(v >> 2) & 1} DIR={(v >> 3) & 1}"
            f" hi={v >> 4:#x}")


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.m = RegModel()
        self.cycle = 0            # 复位释放后的上升沿编号
        self.pending = deque()    # (issue_cycle, addr, expected, tag)
        self.cur = None
        self.fe = FallingEdge(dut.clk)
        self.latencies = set()
        self.reads_checked = 0
        self.record = None        # list: 记录 (tag, issue_cycle, addr, got)

    def _drive(self, rd, wr, addr, data):
        d = self.dut
        c = self.cur
        if c is None or c[0] != rd:
            d.reg_read.value = rd
        if c is None or c[1] != wr:
            d.reg_write.value = wr
        if c is None or c[2] != addr:
            d.reg_addr.value = addr
        if c is None or c[3] != data:
            d.reg_wdata.value = data
        self.cur = (rd, wr, addr, data)

    async def start(self, reset_cycles=5):
        """起时钟、复位。"""
        d = self.dut
        Clock(d.clk, CLK_NS, unit="ns").start()
        self._drive(0, 0, 0, 0)
        d.rst_n.value = 0
        await self.fe
        await self.reset(reset_cycles)

    async def reset(self, cycles=5):
        """rst_n 低 cycles 个上升沿（复位期间不访问总线，spec 第 1 节），再释放。"""
        assert not self.pending, f"reset with reads in flight: {list(self.pending)[:3]}"
        d = self.dut
        c = self.cur
        self._drive(0, 0, c[2], c[3])
        d.rst_n.value = 0
        for i in range(cycles):
            await self.fe
            if i >= 1:
                rv = int(d.reg_rvalid.value)
                assert rv == 0, (f"reset cycle {i}: reg_rvalid=1 while rst_n=0 with no read issued "
                                 f"(spec section 1: rvalid is 0 during reset)")
        d.rst_n.value = 1
        self.m.reset()
        self.cycle = 0

    def _fail(self, issue, addr, exp, got, tag):
        t = tag() if callable(tag) else tag
        msg = (f"{t}: read {reg_name(addr)} (index {addr:#x}) sampled at bus cycle {issue} "
               f"after reset: got {got:#018x}, want {exp:#018x}")
        if addr == R_STATUS:
            msg += f" [got {fmt_status(got)}; want {fmt_status(exp)}]"
        raise AssertionError(msg)

    async def step(self, op=None, tag=""):
        if op is None:
            c = self.cur
            self._drive(0, 0, c[2], c[3])
        elif op[0] == 'r':
            self._drive(1, 0, op[1], self.cur[3])
        else:
            self._drive(0, 1, op[1], op[2])
        exp = self.m.edge(op)
        self.cycle += 1
        if op is not None and op[0] == 'r':
            self.pending.append((self.cycle, op[1], exp, tag))
        await self.fe
        d = self.dut
        if int(d.reg_rvalid.value):
            if not self.pending:
                t = tag() if callable(tag) else tag
                raise AssertionError(f"{t}: reg_rvalid=1 after bus cycle {self.cycle} with no read in flight "
                                     f"(spec section 2: exactly one rvalid per read)")
            issue, addr, want, rtag = self.pending.popleft()
            got = int(d.reg_rdata.value)
            self.latencies.add(self.cycle - issue + 1)
            self.reads_checked += 1
            if self.record is not None:
                self.record.append((rtag, issue, addr, got))
            if got != want:
                self._fail(issue, addr, want, got, rtag)
        elif self.pending and self.cycle - self.pending[0][0] + 1 >= TIMEOUT:
            issue, addr, want, rtag = self.pending[0]
            t = rtag() if callable(rtag) else rtag
            raise AssertionError(f"{t}: read {reg_name(addr)} sampled at bus cycle {issue} got no reg_rvalid "
                                 f"within {TIMEOUT} cycles (spec section 2: answered 1 cycle later)")

    async def write(self, addr, data, tag=""):
        await self.step(('w', addr, data), tag)

    async def read(self, addr, tag=""):
        await self.step(('r', addr), tag)

    async def idle(self, n, tag=""):
        for _ in range(n):
            await self.step(None, tag)

    async def drain(self, tag=""):
        n = 0
        while self.pending:
            await self.step(None, tag)
            n += 1
            assert n <= TIMEOUT + 2, "drain did not end"


async def convert(bus, addr, wdata, tag, status_k=41):
    """一次完整转换：沿 t 写入（启动），t+1 读回输入寄存器，t+2 读 STATUS（应为 BUSY），
    t+status_k 读 STATUS（应为 DONE），其后读 RESULT 和 LAST_IN。全部按模型比较。"""
    assert status_k >= 41
    await bus.write(addr, wdata, tag)
    await bus.read(addr, lambda: f"{tag() if callable(tag) else tag} [input readback at t+1]")
    await bus.read(R_STATUS, lambda: f"{tag() if callable(tag) else tag} [STATUS at t+2, busy]")
    await bus.idle(status_k - 3)
    await bus.read(R_STATUS, lambda: f"{tag() if callable(tag) else tag} [STATUS at t+{status_k}]")
    await bus.read(4, lambda: f"{tag() if callable(tag) else tag} [RESULT at t+{status_k + 1}]")
    await bus.read(8, lambda: f"{tag() if callable(tag) else tag} [LAST_IN at t+{status_k + 2}]")


async def check_counters(bus, tag):
    for a in (5, 6, 7):
        await bus.read(a, tag)
    await bus.drain(tag)
