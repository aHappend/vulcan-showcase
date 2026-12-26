"""mul16s 的端口级测试台（Verifier 编写；只驱动顶层输入、只读顶层输出）。

端口声明不带 signed（spec §1，OpenSTA 限制 STA-0164）：a、b 按 16 位补码位模式写（& 0xFFFF），
p 按 32 位位模式读（& 0xFFFFFFFF）并与参考模型的 32 位补码逐位比较，不依赖端口的 signed 属性。

时序做法（spec §3）：
- 时钟从低电平开始（start_high=False），周期 PERIOD_NS。
- 每个下降沿：先读 out_valid / p（这是上一个上升沿之后的输出，寄存器输出在下降沿稳定），
  再驱动下一个上升沿要采样的 rst / in_valid / a / b。每拍只有一个 trigger，速度快。
- 编号：inputs[e] 是上升沿 e 采样的输入，obs[e] 是上升沿 e 之后读到的输出。

检查（Checker）：
- 沿 e 上 rst=1：在途的输入全部作废，沿 e 之后 out_valid 必须为 0。
- 沿 e 上 rst=0 且 in_valid=1：输入被接收，进入待出队列（按序）。
- 沿 e 之后 out_valid=1：与最早一个尚未给出结果的被接收输入配对，p 必须逐位等于 (a*b) 的 32 位补码；
  没有待出的输入时出现 out_valid=1 为多余脉冲；延迟 = e - 接收沿。
- fixed_lat 给定时，每个结果的延迟都必须等于它，且最早的待出输入在第 fixed_lat 个沿之后还没出来就立即失败；
  否则延迟只记录，等待上界为 max_wait 个沿。
"""

from collections import deque

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge
from cocotb.utils import get_sim_time

PERIOD_NS = 5          # 交付的约束周期（spec §2）；Lead 若改周期，只改这里
L_SPEC = 3             # spec §3 写定的延迟 L（Lead 选定 LAT=3）；Lead 若改 spec，只改这里
MAX_WAIT = 16          # 不固定延迟时，一个被接收的输入最多等多少个沿（> 4 拍的合同上限，留足余量）

M16 = 0xFFFF
M32 = 0xFFFFFFFF


def ref_mul(a: int, b: int) -> int:
    """Python 参考模型：整数乘法，再取 32 位二进制补码（返回 0..2^32-1 的位样）。"""
    return (a * b) & M32


def s32(x: int) -> int:
    x &= M32
    return x - (1 << 32) if x & 0x80000000 else x


class Checker:
    def __init__(self, fixed_lat=None, max_wait=MAX_WAIT, name=""):
        self.fixed_lat = fixed_lat
        self.max_wait = max_wait
        self.name = name
        self.pending = deque()      # (接收沿, a, b)
        self.accepted = 0
        self.results = 0            # out_valid=1 且乘积正确的次数
        self.dropped = 0            # 因复位作废的在途输入
        self.latencies = []
        self.first_accept_edge_out = None   # 第一个结果所属输入的接收沿

    def edge(self, e, rst, valid, a, b, ov, p, t_ns):
        """上升沿 e：输入 (rst, valid, a, b)，沿后输出 (ov, p)。"""
        tag = f"[{self.name}] 上升沿 #{e}（t={t_ns:.1f} ns）"
        if rst:
            self.dropped += len(self.pending)
            self.pending.clear()
            assert ov == 0, (
                f"{tag}: 该沿 rst=1，沿后 out_valid 应为 0，实际为 1（p={p:#010x}）"
            )
            return
        if valid:
            self.pending.append((e, a, b))
            self.accepted += 1
        if ov:
            assert self.pending, (
                f"{tag}: out_valid=1 但没有尚未给出结果的被接收输入（多余脉冲；p={p:#010x}；"
                f"已接收 {self.accepted}，已出 {self.results}，复位作废 {self.dropped}）"
            )
            k, ia, ib = self.pending.popleft()
            lat = e - k
            want = ref_mul(ia, ib)
            assert p == want, (
                f"{tag}: 乘积错误：a={ia} ({ia & M16:#06x}) b={ib} ({ib & M16:#06x}) 于沿 #{k} 接收，"
                f"p={p:#010x} ({s32(p)})，应为 {want:#010x} ({s32(want)})，延迟 {lat} 拍"
            )
            if self.fixed_lat is not None:
                assert lat == self.fixed_lat, (
                    f"{tag}: 沿 #{k} 接收的输入 a={ia} b={ib} 在 {lat} 拍后出现，应为固定的 {self.fixed_lat} 拍"
                    f"（out_valid 图样不是接收图样整体延后 {self.fixed_lat} 拍）"
                )
            if self.first_accept_edge_out is None:
                self.first_accept_edge_out = k
            self.latencies.append(lat)
            self.results += 1
        if self.pending:
            k = self.pending[0][0]
            bound = self.fixed_lat if self.fixed_lat is not None else self.max_wait
            assert e - k < bound, (
                f"{tag}: 沿 #{k} 接收的输入 a={self.pending[0][1]} b={self.pending[0][2]} "
                f"在 {e - k} 拍后仍未给出结果（上界 {bound} 拍）"
            )

    def assert_drained(self, what=""):
        assert not self.pending, (
            f"[{self.name}] {what}: 排空后仍有 {len(self.pending)} 个被接收的输入没有结果，"
            f"最早的于沿 #{self.pending[0][0]} 接收（a={self.pending[0][1]} b={self.pending[0][2]}）"
        )


class Bench:
    def __init__(self, dut, checker: Checker):
        self.dut = dut
        self.chk = checker
        self.inputs = []            # inputs[e] = (rst, valid, a, b)
        self.e = 0                  # 下一个要读输出的沿号
        self.clock = None

    def _drive(self, rst, valid, a, b):
        d = self.dut
        d.rst.value = rst
        d.in_valid.value = valid
        d.a.value = a & M16
        d.b.value = b & M16
        self.inputs.append((rst, valid, a, b))

    async def start(self):
        """时间上先给 rst=1、in_valid=0，再起时钟；等到沿 #0（复位沿）。"""
        self._drive(1, 0, 0, 0)
        self.clock = Clock(self.dut.clk, PERIOD_NS, unit="ns")
        self.clock.start(start_high=False)
        await RisingEdge(self.dut.clk)

    def _read(self):
        d = self.dut
        ovv = d.out_valid.value
        pv = d.p.value
        assert ovv.is_resolvable, f"沿 #{self.e} 后 out_valid 不是 0/1：{ovv}"
        ov = int(ovv)
        if ov:
            assert pv.is_resolvable, f"沿 #{self.e} 后 out_valid=1 但 p 含 X/Z：{pv}"
            p = int(pv) & M32
        else:
            p = int(pv) & M32 if pv.is_resolvable else 0
        return ov, p

    async def cycle(self, rst=0, valid=0, a=0, b=0):
        """等到下一个下降沿：检查沿 #e 后的输出，再驱动沿 #(e+1) 的输入。"""
        await FallingEdge(self.dut.clk)
        ov, p = self._read()
        r, v, ia, ib = self.inputs[self.e]
        t_ns = get_sim_time("ns") - PERIOD_NS / 2
        self.chk.edge(self.e, r, v, ia, ib, ov, p, t_ns)
        self.e += 1
        self._drive(rst, valid, a, b)

    async def finish_edge(self):
        """只检查最后一个已驱动沿的输出，不再驱动新输入（测试的最后一步）。"""
        await FallingEdge(self.dut.clk)
        ov, p = self._read()
        r, v, ia, ib = self.inputs[self.e]
        t_ns = get_sim_time("ns") - PERIOD_NS / 2
        self.chk.edge(self.e, r, v, ia, ib, ov, p, t_ns)
        self.e += 1

    async def reset(self, n=5, valid_pattern=None, rng=None):
        """rst=1 共 n 个沿（含已驱动的那个由调用者决定）；valid_pattern 给出每个复位沿上的 in_valid。"""
        for i in range(n):
            v = valid_pattern[i] if valid_pattern else 0
            a = rng.randrange(-32768, 32768) if rng else 0
            b = rng.randrange(-32768, 32768) if rng else 0
            await self.cycle(1, v, a, b)

    async def drain(self, n):
        for _ in range(n):
            await self.cycle(0, 0, 0, 0)

    def stop(self):
        if self.clock is not None:
            self.clock.stop()
            self.clock = None
