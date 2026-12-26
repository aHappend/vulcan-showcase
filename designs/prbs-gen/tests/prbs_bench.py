"""prbs_gen 的 cocotb 台架：只经 softreg 端口驱动（spec/architecture.md 第 2 节）。

时序约定（knowledge:orders/20261225-9b103e/verifier.md）：输入在下降沿驱动，输出在下降沿采样，一拍只回调一次。
self.e 是刚过去的那个上升沿的编号：在下降沿驱动的输入被沿 self.e+1 采到；此刻读到的输出是 S(self.e)。
一次读在沿 se 被采到，返回 S(se)。总线监视在每个下降沿检查 reg_rvalid：没有未应答的读时出现 rvalid 即失败，
一个读 1023 拍内没有应答即失败（合同 REGS）；strict=True 时还要求延迟恰好 2 拍（spec 第 2 节）。
"""
import collections

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer

from prbs_model import *  # noqa: F401,F403
from prbs_model import Mirror, reg_name, M64, M32, STATUS, WALK_N, ST_BUSY, ST_DONE, CAP, CAPX


class Bus:
    def __init__(self, dut, strict=False):
        self.dut = dut
        self.e = 0
        self.pending = collections.deque()
        self.strict = strict
        self.check = False
        self.max_lat = 0
        self.min_lat = 1 << 30

    async def start(self):
        d = self.dut
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        d.rst_n.value = 1
        Clock(d.clk, 10, unit="ns").start()
        await FallingEdge(d.clk)

    def _sample(self):
        if not self.check:
            return
        d = self.dut
        if int(d.reg_rvalid.value):
            if not self.pending:
                raise AssertionError(f"沿 {self.e}: reg_rvalid=1，但没有未应答的读（多出的应答，spec 第 2 节：每个读恰好应答一次）")
            se, addr, sink = self.pending.popleft()
            lat = self.e - se
            if self.strict and lat != 2:
                raise AssertionError(f"读 {reg_name(addr)}（沿 {se} 采到）在沿 {self.e} 应答，延迟 {lat} 拍，spec 第 2 节要求恰好 2 拍")
            self.max_lat = max(self.max_lat, lat)
            self.min_lat = min(self.min_lat, lat)
            sink.append((se, addr, int(d.reg_rdata.value)))
        elif self.pending and self.e - self.pending[0][0] >= 1023:
            se, addr, _ = self.pending[0]
            raise AssertionError(f"读 {reg_name(addr)}（沿 {se} 采到）到沿 {self.e} 仍未应答：合同 REGS 要求 1023 拍内应答")

    async def tick(self):
        await FallingEdge(self.dut.clk)
        self.e += 1
        self._sample()

    async def skip(self, m):
        """空闲地走过 m 个上升沿（长等待用一个 Timer，期间不采样）。"""
        if m <= 0:
            return
        if m < 8 or self.pending:
            for _ in range(m):
                await self.tick()
            return
        await Timer(10 * m - 3, unit="ns")
        await FallingEdge(self.dut.clk)
        self.e += m
        self._sample()

    async def goto(self, edge):
        """前进到下一次驱动的输入恰好被沿 edge 采到。"""
        m = edge - 1 - self.e
        if m < 0:
            raise AssertionError(f"台架内部错误：要求在沿 {edge} 驱动，但已经到了沿 {self.e}")
        await self.skip(m)

    async def reset(self, low=4, pre=2):
        """rst_n 先高 pre 拍，再低 low 拍，在下降沿放开；放开后 2 ns（上升沿之前）查 reg_rvalid=0。"""
        d = self.dut
        d.reg_write.value = 0
        d.rst_n.value = 1
        if pre:
            d.reg_read.value = 0
        for _ in range(pre):
            await self.tick()
        # reg_read 保持调用者给的值：复位沿和复位期间采到的读都不应答
        d.rst_n.value = 0
        await FallingEdge(d.clk)
        self.e += 1
        self.reset_edge = self.e
        self.pending.clear()  # 复位沿之前或之时采到的读都不应答
        self.check = True
        self._sample()
        for _ in range(low - 1):
            await self.tick()
        d.reg_read.value = 0
        d.rst_n.value = 1
        await Timer(2, unit="ns")
        if int(d.reg_rvalid.value):
            raise AssertionError(f"rst_n 在沿 {self.e} 之后的下降沿变高，2 ns 后（下一个上升沿之前）reg_rvalid=1："
                                 "spec 第 2 节要求复位后第一个读应答之前 rvalid 一直为 0，不能被 rst_n 组合地拉高")
        await FallingEdge(d.clk)
        self.e += 1
        self.first_edge = self.e  # 第一个采到 rst_n=1 的沿
        self._sample()

    async def write(self, addr, data):
        d = self.dut
        d.reg_addr.value = addr
        d.reg_wdata.value = data & M64
        d.reg_write.value = 1
        t = self.e + 1
        await self.tick()
        d.reg_write.value = 0
        return t

    async def read_many_se(self, addrs):
        d = self.dut
        sink = []
        for a in addrs:
            d.reg_addr.value = a
            d.reg_read.value = 1
            self.pending.append((self.e + 1, a, sink))
            await self.tick()
        d.reg_read.value = 0
        n = len(addrs)
        while len(sink) < n:
            await self.tick()
        return [(se, v) for (se, _, v) in sink]

    async def read_many(self, addrs):
        return [v for _, v in await self.read_many_se(addrs)]

    async def read(self, addr):
        return (await self.read_many_se([addr]))[0][1]

    async def stream_until(self, addr, cond, limit):
        """每拍读一次 addr，直到某次读的值满足 cond；返回 (那次读的采样沿, 值) 和所有 (沿, 值)。"""
        d = self.dut
        sink = []
        start = self.e
        found = None
        checked = 0
        while True:
            if found is None:
                d.reg_addr.value = addr
                d.reg_read.value = 1
                self.pending.append((self.e + 1, addr, sink))
            else:
                d.reg_read.value = 0
            await self.tick()
            while checked < len(sink):
                se, _, v = sink[checked]
                checked += 1
                if found is None and cond(v):
                    found = (se, v)
            if found is not None and not self.pending:
                break
            if found is None and self.e - start > limit:
                last = sink[-1][2] if sink else None
                d.reg_read.value = 0
                raise AssertionError(f"从沿 {start} 起每拍读 {reg_name(addr)}，{limit} 拍内条件没有成立"
                                     f"（最后读到 {last if last is None else hex(last)}）")
        d.reg_read.value = 0
        return found, [(se, v) for (se, _, v) in sink]


def done_cond(v):
    return (v & (ST_BUSY | ST_DONE)) == ST_DONE


class Dut:
    """Bus + Mirror：被接受的写同时更新镜像；走字在镜像里同样走一遍。"""

    def __init__(self, dut, strict=False):
        self.bus = Bus(dut, strict)
        self.m = Mirror()
        self.dut = dut

    async def start(self):
        await self.bus.start()
        await self.bus.reset()
        self.m.reset()

    async def reset(self, **kw):
        await self.bus.reset(**kw)
        self.m.reset()

    async def write(self, addr, v):
        """busy=0 时的写（镜像同步）。"""
        self.m.write(addr, v)
        return await self.bus.write(addr, v)

    async def walk(self, n, limit=3000):
        """走 n 个字（1 ≤ n），等到 done；返回 (t, f)：WALK_N 被采到的沿和第一次读到 done=1、busy=0 的沿。"""
        b = self.bus
        t = await b.write(WALK_N, n)
        if n > 64:
            await b.skip(n - 40)
        found, _ = await b.stream_until(STATUS, done_cond, limit)
        self.m.walk(n)
        return t, found[0]

    async def expect(self, addr, want, what=""):
        got = await self.bus.read(addr)
        assert got == want, f"{what}{reg_name(addr)} 读到 {got:#x}，应为 {want:#x}（沿 {self.bus.e}）"
        return got

    async def expect_regs(self, addrs, what=""):
        vals = await self.bus.read_many_se(addrs)
        for a, (se, got) in zip(addrs, vals):
            want = self.m.reg(a)
            assert got == want, f"{what}{reg_name(a)} 读到 {got:#x}，应为 {want:#x}（读在沿 {se} 采到）"

    async def check_state(self, what=""):
        """走字结束后：发生器、检查器和标志都等于镜像。"""
        await self.expect_regs([GEN_STATE, GEN_WORDS, CAP_COUNT, STATUS, ERR_CNT, CHK_WORDS, WALK_N], what)

    async def check_cap(self, what="", capx=True, count=None):
        n = len(self.m.cap) if count is None else count
        got = await self.bus.read_many([CAP + i for i in range(n)])
        for i in range(n):
            want = self.m.cap[i] if i < len(self.m.cap) else 0
            if got[i] != want:
                raise AssertionError(f"{what}CAP[{i}] 读到 {got[i]:#018x}，参考模型为 {want:#018x}"
                                     f"（{NAMES[self.m.gen_p]}，本次走字第 {i} 个字）")
        if capx:
            got = await self.bus.read_many([CAPX + i for i in range(n)])
            for i in range(n):
                want = self.m.capx[i] if i < len(self.m.capx) else 0
                if got[i] != want:
                    raise AssertionError(f"{what}CAPX[{i}] 读到 {got[i]:#018x}，应为 {want:#018x}"
                                         f"（发生器字 {self.m.cap[i] if i < len(self.m.cap) else 0:#018x} xor 合并掩码"
                                         f" {self.m.merged(self.m.gen_words).get(i, 0):#018x}）")


def rand_mask(rng, bits):
    """恰好 bits 位为 1 的 64 位掩码。"""
    m = 0
    for b in rng.sample(range(64), bits):
        m |= 1 << b
    return m


def rand_seed(rng, p):
    while True:
        s = rng.getrandbits(31)
        if s & smask(p):
            return s
