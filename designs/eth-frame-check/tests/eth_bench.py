"""eth_frame_check 的逐沿总线测试台（只经端口驱动和观察，不读内部信号）。

记法同 spec 第 2 节：沿 e 是 clk 的第 e 个上升沿（时刻 5 + 10e ns）。每一步：在沿 e-1 之后的下降沿驱动沿 e 的输入，
ReadOnly 采样（得到沿 e 将采到的 reg_rvalid/reg_rdata，组合输出也对），再让参考模型作用沿 e。

读的规则（spec R-1..R-6，合同：4 个周期内恰好一拍）：
- 读在沿 t 发出时就从模型取期望值（R-5：反映沿 t-8 及更早的写；寄存器在 t-7..t-1 变过时这次读不比较，
  测试自己声明必须比较的读（must）落在这个窗口里时报测试自身错误）。
- 每个 reg_rvalid=1 配最早的未应答读，延迟须在 1..4；没有未应答的读时出现 rvalid 是多余的一拍（R-3）；
  一次读到沿 t+4 还没有应答就失败（超时）。
- rst_n 在沿 t 采样为低：模型回到复位值，未应答的读全部丢弃（R-4），之后的 rvalid 只能对应新的读。
"""
from collections import deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly

from eth_ref import (RegModel, reg_name, fmt_last, REG_LAST, REG_STATUS, REG_GOOD, REG_FCS_ERR,
                     REG_RUNT, REG_OVERSIZE, CLS_NAMES)

R5_WINDOW = 8
MAX_LAT = 4
FRAME_READS = (REG_GOOD, REG_FCS_ERR, REG_RUNT, REG_OVERSIZE, REG_LAST, REG_STATUS)


class TestError(Exception):
    """测试自身的错误（刺激不符合 spec 的前提），不是设计的错误。"""


class Rd:
    __slots__ = ("addr", "edge", "want", "literal", "got", "done", "ctx")

    def __init__(self, addr, edge, want, literal, ctx):
        self.addr, self.edge, self.want, self.literal, self.ctx = addr, edge, want, literal, ctx
        self.got = None
        self.done = False


def _fmt(addr, v):
    if v is None:
        return "None"
    return fmt_last(v) if addr == REG_LAST else f"{v:#x}"


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.m = RegModel()
        self.e = 0
        self.open = deque()
        self.armed = False
        self.chg = {}            # 只读寄存器 -> 它的值最近一次变化的沿
        self.last_end = -10**9   # 最近一次 END 的沿
        self.last_wr = -10**9    # 最近一次写的沿
        self.ctx = ""
        self.lat_min, self.lat_max = 99, 0
        self.n_reads = self.n_answered = self.n_dropped = self.n_unchecked = self.n_rst_reads = 0
        self.frames_checked = 0
        self._pend_frames = []
        self._drv = {}
        self.idle_rng = None     # 给定时空闲拍在 reg_addr/reg_wdata 上放垃圾

    async def start(self):
        d = self.dut
        self.h_rvalid = d.reg_rvalid
        self.h_rdata = d.reg_rdata
        for name, v in (("rst_n", 0), ("reg_read", 0), ("reg_write", 0), ("reg_addr", 0), ("reg_wdata", 0)):
            getattr(d, name).value = v
            self._drv[name] = v
        Clock(d.clk, 10, unit="ns").start(start_high=False)   # 上升沿在 5 + 10e ns
        self._fe = FallingEdge(d.clk)
        self._ro = ReadOnly()
        self._first = True

    def _set(self, name, v):
        if self._drv.get(name) != v:
            getattr(self.dut, name).value = v
            self._drv[name] = v

    def fail(self, msg):
        raise AssertionError(f"沿 {self.e}（{5 + 10 * self.e} ns）: {msg}" + (f" [{self.ctx}]" if self.ctx else ""))

    # ------------------------------------------------------------ 一拍
    async def step(self, rst_n=1, rd=None, wr=None, wdata=0, literal=None, must=False):
        """沿 self.e 的输入：rd=读的编号，或 wr=写的编号（同一沿不同时读写）。返回读的句柄（Rd）或 None。"""
        e = self.e
        if not self._first:
            await self._fe
        self._first = False
        # 驱动沿 e 的输入
        self._set("rst_n", rst_n)
        if rd is not None:
            self._set("reg_read", 1)
            self._set("reg_write", 0)
            self._set("reg_addr", rd)
        elif wr is not None:
            self._set("reg_read", 0)
            self._set("reg_write", 1)
            self._set("reg_addr", wr)
            self._set("reg_wdata", wdata)
        else:
            self._set("reg_read", 0)
            self._set("reg_write", 0)
            if self.idle_rng is not None:
                self._set("reg_addr", self.idle_rng.getrandbits(18))
                self._set("reg_wdata", self.idle_rng.getrandbits(64))
        await self._ro
        if self.armed:
            self._observe(e)
        # 模型作用沿 e
        h = None
        if not rst_n:
            if rd is not None:
                self.n_rst_reads += 1
            self.n_dropped += len(self.open)
            self.open.clear()
            self.m.reset()
            self.chg.clear()
            self.last_end = self.last_wr = -10**9
            self.armed = True
        else:
            if rd is not None:
                h = self._issue(rd, e, literal, must)
            elif wr is not None:
                for r in self.m.write(wr, wdata):
                    self.chg[r] = e
                self.last_wr = e
                if wr == 2:
                    self.last_end = e
        self.e = e + 1
        return h

    def _issue(self, a, e, literal, must):
        want = self.m.read(a)
        if self.chg.get(a, -10**9) > e - R5_WINDOW:
            want = None
        if want is None and (must or literal is not None):
            raise TestError(f"测试自身错误：沿 {e} 读 {reg_name(a)}，它在沿 {self.chg.get(a)} 变过，"
                            f"落在 R-5 的 8 拍窗口里 [{self.ctx}]")
        if literal is not None and literal != want:
            raise TestError(f"测试自身错误：沿 {e} 读 {reg_name(a)} 的字面期望 {_fmt(a, literal)} "
                            f"与参考模型 {_fmt(a, want)} 不一致 [{self.ctx}]")
        if want is None:
            self.n_unchecked += 1
        h = Rd(a, e, want, literal, self.ctx)
        self.open.append(h)
        self.n_reads += 1
        return h

    def _observe(self, e):
        if int(self.h_rvalid.value) & 1:
            if not self.open:
                self.fail("reg_rvalid=1，但没有未应答的读（R-3：每一拍 rvalid 都要对应一次读；"
                          "复位沿之后的那一拍也必须是 0）")
            r = self.open.popleft()
            lat = e - r.edge
            got = int(self.h_rdata.value)
            r.got, r.done = got, True
            self.n_answered += 1
            self.lat_min = min(self.lat_min, lat)
            self.lat_max = max(self.lat_max, lat)
            if r.want is not None and got != r.want:
                self.fail(f"读 {reg_name(r.addr)}（地址 {r.addr:#x}，沿 {r.edge} 发出，延迟 {lat}）读到 "
                          f"{_fmt(r.addr, got)}，参考模型期望 {_fmt(r.addr, r.want)}"
                          + (f" [发出时：{r.ctx}]" if r.ctx and r.ctx != self.ctx else ""))
        if self.open and e - self.open[0].edge >= MAX_LAT:
            r = self.open[0]
            self.fail(f"读 {reg_name(r.addr)}（地址 {r.addr:#x}）在沿 {r.edge} 发出，到沿 {e}（{MAX_LAT} 拍）"
                      f"还没有 reg_rvalid（合同：4 个周期内恰好一拍）")

    # ------------------------------------------------------------ 组合动作
    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def wr(self, a, d):
        await self.step(wr=a, wdata=d)

    async def rd(self, a, literal=None, must=False):
        return await self.step(rd=a, literal=literal, must=must)

    async def reset(self, n=4, rng=None):
        """rst_n 低 n 拍；rng 给定时复位期间总线上放随机读写（含 DATA/END/CTRL 和 1..7 的小值），都必须被忽略。"""
        for _ in range(n):
            if rng is None:
                await self.step(rst_n=0)
                continue
            k = rng.random()
            a = rng.choice([1, 2, 3, 1, 2, 4, 8, 9, 0, rng.getrandbits(18)])
            d = rng.choice([rng.getrandbits(64), rng.randint(1, 7), 1, (rng.randint(1, 7) << 56) | 0xFF])
            if k < 0.4:
                await self.step(rst_n=0, wr=a, wdata=d)
            elif k < 0.7:
                await self.step(rst_n=0, rd=a)
            else:
                await self.step(rst_n=0)
        await self.step()   # 释放沿：rst_n=1、无访问

    async def flush(self):
        """空闲到所有读都应答（超时检查保证有界）。"""
        n = 0
        while self.open:
            await self.step()
            n += 1
            if n > MAX_LAT + 2:
                self.fail("flush：读一直没有应答")

    async def send(self, writes, gap_rng=None, gap_p=0.0, mid=None):
        """连续写一帧（默认每拍一次）；gap_rng/gap_p：写之间随机插空闲拍；mid=(k, fn)：第 k 次写之前调用 await fn()。"""
        for i, (a, d) in enumerate(writes):
            if mid is not None and i == mid[0]:
                await mid[1]()
            if gap_rng is not None and gap_p and gap_rng.random() < gap_p:
                await self.idle(gap_rng.randint(1, 3))
            await self.step(wr=a, wdata=d)

    async def check_frame(self, extra=0):
        """END 之后（至少 8 拍）读四个计数、LAST、STATUS，每个都必须比较（must）。"""
        wait = self.last_end + R5_WINDOW - self.e
        wait = max(wait, 0) + extra
        if wait:
            await self.idle(wait)
        hs = []
        for a in FRAME_READS:
            hs.append(await self.step(rd=a, must=True))
        self._pend_frames.append(hs)

    def count_frames(self):
        """已经应答并且逐位比较过的帧（不一致的在应答那一拍就失败了）。"""
        keep = []
        for hs in self._pend_frames:
            if all(h.done and h.want is not None for h in hs):
                self.frames_checked += 1
            else:
                keep.append(hs)
        self._pend_frames = keep
        return self.frames_checked

    async def wait_reads(self, hs):
        await self.flush()
        for h in hs:
            if not h.done:
                self.fail(f"读 {reg_name(h.addr)}（沿 {h.edge}）没有得到应答")
        return [h.got for h in hs]
