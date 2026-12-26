"""softreg 总线驱动和 packbits 操作流程（cocotb 2）。按 spec §2 的拍级规则逐拍检查读应答。

拍的编号：时钟 10 ns，0 ns 起为高，上升沿在 10(c+1) ns，下降沿在 10c+5 ns。
驱动在下降沿 c 设置输入，它们在上升沿 E_c 被采样（“在沿 c 采样到的读/写”）。
输出在下降沿采样，下降沿 c 看到的是沿 E_{c-1} 之后的值。
R1：沿 r 采样到的读，沿 r+2 置 reg_rvalid、沿 r+3 清 0，所以在下降沿 r+3 看到 rvalid=1，其余下降沿为 0。
"""
from collections import deque

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer
from cocotb.simtime import get_sim_time

import pb_ref as ref


class BusError(AssertionError):
    pass


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.clk = dut.clk
        self._rd = dut.reg_read
        self._wr = dut.reg_write
        self._addr = dut.reg_addr
        self._wdata = dut.reg_wdata
        self._rvalid = dut.reg_rvalid
        self._rdata = dut.reg_rdata
        self.pending = deque()   # 在途的读：[issue_cycle, addr, slot]
        self.results = {}
        self.max_latency_seen = 0

    def cycle(self):
        t = get_sim_time("ns")
        return int(round((t - 5) / 10))

    async def start(self):
        Clock(self.clk, 10, unit="ns").start(start_high=True)
        d = self.dut
        d.rst_n.value = 0
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        await FallingEdge(self.clk)
        for _ in range(6):
            await FallingEdge(self.clk)
        d.rst_n.value = 1
        await FallingEdge(self.clk)
        await FallingEdge(self.clk)

    def _sample(self):
        """在下降沿检查 rvalid/rdata（R1、R2：每个读恰好在沿 r+3 应答，其余时刻 rvalid=0）。"""
        c = self.cycle()
        v = self._rvalid.value
        if not v.is_resolvable:
            raise BusError(f"cycle {c}: reg_rvalid is X/Z")
        rv = int(v)
        due = bool(self.pending) and self.pending[0][0] == c - 3
        if due:
            issue, addr, slot = self.pending.popleft()
            if rv != 1:
                raise BusError(f"cycle {c}: read of index {addr:#x} sampled at edge {issue} was not answered "
                               f"at edge {issue + 2} (spec R1: read latency 2, reg_rvalid seen at edge {issue + 3}); "
                               f"reg_rvalid={rv}")
            dv = self._rdata.value
            if not dv.is_resolvable:
                raise BusError(f"cycle {c}: read of index {addr:#x} (edge {issue}) returned X/Z: {dv}")
            self.results[slot] = (issue, int(dv))
        else:
            if self.pending and self.pending[0][0] < c - 3:
                raise BusError("internal: read schedule lost")
            if rv != 0:
                raise BusError(f"cycle {c}: reg_rvalid=1 with no read due at this cycle "
                               f"(spec R1/R2: rvalid only at edge r+2..r+3 of a read sampled at edge r); "
                               f"reads in flight: {[(i, hex(a)) for i, a, _ in self.pending]}")

    async def xfer(self, ops):
        """ops：("w", addr, data) / ("r", addr) / ("i",)；每个占一拍，背靠背。
        返回 [(issue_edge, value)]（按读的顺序）和每个写的采样沿。读应答逐拍检查。"""
        d = self.dut
        reads = []
        wedges = []
        slot_base = len(self.results)
        nslot = 0
        rd_on = wr_on = False
        for op in ops:
            self._sample()
            c = self.cycle()
            k = op[0]
            if k == "w":
                if rd_on:
                    self._rd.value = 0
                    rd_on = False
                self._addr.value = op[1]
                self._wdata.value = op[2] & ref.MASK64
                if not wr_on:
                    self._wr.value = 1
                    wr_on = True
                wedges.append(c)
            elif k == "r":
                if wr_on:
                    self._wr.value = 0
                    wr_on = False
                self._addr.value = op[1]
                if not rd_on:
                    self._rd.value = 1
                    rd_on = True
                slot = slot_base + nslot
                nslot += 1
                self.pending.append([c, op[1], slot])
                reads.append(slot)
            else:
                if rd_on:
                    self._rd.value = 0
                    rd_on = False
                if wr_on:
                    self._wr.value = 0
                    wr_on = False
            await FallingEdge(self.clk)
        if rd_on:
            self._rd.value = 0
        if wr_on:
            self._wr.value = 0
        # 排空：直到最后一个读应答，再多看一拍 rvalid 是 0
        guard = 0
        while self.pending:
            self._sample()
            await FallingEdge(self.clk)
            guard += 1
            if guard > 8:
                raise BusError("internal: drain")
        self._sample()
        await FallingEdge(self.clk)
        self._sample()
        out = [self.results.pop(s) for s in reads]
        return out, wedges

    async def idle(self, n):
        """空闲 n 拍（不在途读时用 Timer 一次跳过）。"""
        assert not self.pending
        if n <= 0:
            return
        if n <= 2:
            for _ in range(n):
                await FallingEdge(self.clk)
            return
        await Timer(10 * n - 3, unit="ns")
        await FallingEdge(self.clk)

    async def read(self, addr):
        (r,), _ = await self.xfer([("r", addr)])
        return r[1]

    async def write(self, addr, data):
        _, w = await self.xfer([("w", addr, data)])
        return w[0]


def fmt(v):
    return f"{v:#018x}"


class Unit:
    """packbits 的主机侧操作：写缓冲、启动、轮询、读结果，全部和 RegModel 比对。"""

    def __init__(self, dut, log=None):
        self.bus = Bus(dut)
        self.m = ref.RegModel()
        self.log = log or dut._log
        self.stats = {"ops": 0, "max_ratio": 0.0, "max_cycles": 0, "min_d": None}

    async def start(self):
        await self.bus.start()
        self.m.reset()

    async def check_reads(self, addrs, ctx, at_reset=False):
        vals, _ = await self.bus.xfer([("r", a) for a in addrs])
        for a, (e, v) in zip(addrs, vals):
            want = self.m.read(a)
            assert v == want, f"{ctx}: read index {a:#x} at edge {e} = {fmt(v)}, want {fmt(want)}"
        return [v for _, v in vals]

    async def load(self, data, junk_rng=None, nwords=None):
        """把字节写进 IN_BUF（最后一个字超出部分填随机垃圾：IN_LEN 之外的字节不参与处理）。"""
        b = bytearray(data)
        if junk_rng is not None and len(b) % 8:
            b += bytes(junk_rng.randrange(256) for _ in range(8 - len(b) % 8))
        ws = ref.words_of(bytes(b), nwords)
        ops = [("w", ref.IN_BUF0 + j, w) for j, w in enumerate(ws)]
        if ops:
            await self.bus.xfer(ops)
        for j, w in enumerate(ws):
            self.m.write(ref.IN_BUF0 + j, w)

    async def set_regs(self, in_len=None, out_max=None):
        ops = []
        if in_len is not None:
            ops.append(("w", ref.R_IN_LEN, in_len))
            self.m.write(ref.R_IN_LEN, in_len)
        if out_max is not None:
            ops.append(("w", ref.R_OUT_MAX, out_max))
            self.m.write(ref.R_OUT_MAX, out_max)
        if ops:
            await self.bus.xfer(ops)

    async def run(self, ctrl, ctx, busy_extra=(), read_all=True, tail_words=1):
        """写 CTRL，在沿 s+1 起读忙态窗口，轮询到完成（检查 d ≥ s+2 和 §4 上限），再读并比对全部结果。
        busy_extra：沿 s+1 那一拍之后紧跟的额外操作（例如忙时的写，按 R4 必被忽略）。返回模型的结果 ("accept"/"reject"/None)。"""
        m = self.m
        dec = (ctrl & 3) == 2
        cnt0 = m.op_count
        snap = {a: m.read(a) for a in (ref.R_STATUS, ref.R_OUT_LEN, ref.R_OP_COUNT, ref.OUT_BUF0)}
        in_len0 = m.in_len
        res = m.start(ctrl)
        # 沿 s：CTRL 写；沿 s+1：STATUS；之后：OUT_LEN、OP_COUNT、OUT_BUF[0]、STATUS
        win = [ref.R_STATUS] + [None] * 0
        ops = [("w", ref.R_CTRL, ctrl), ("r", ref.R_STATUS)]
        ops += list(busy_extra)
        tail = [ref.R_OUT_LEN, ref.R_OP_COUNT, ref.OUT_BUF0, ref.R_STATUS]
        ops += [("r", a) for a in tail]
        vals, wedges = await self.bus.xfer(ops)
        s = wedges[0]
        raddrs = [ref.R_STATUS] + [op[1] for op in busy_extra if op[0] == "r"] + tail
        if res is None:
            # 被忽略：什么都不变
            for a, (e, v) in zip(raddrs, vals):
                want = snap.get(a, m.read(a))
                assert v == want, (f"{ctx}: CTRL={ctrl:#x} (ignored command, spec §4) changed index {a:#x}: "
                                   f"read {fmt(v)} at edge {e} (CTRL at edge {s}), want unchanged {fmt(want)}")
            return None
        if res == "reject":
            for a, (e, v) in zip(raddrs, vals):
                want = m.read(a)
                assert v == want, (f"{ctx}: rejected start (CTRL={ctrl:#x} at edge {s}, IN_LEN={in_len0:#x}, "
                                   f"OUT_MAX={m.out_max:#x}): read index {a:#x} at edge {e} = {fmt(v)}, "
                                   f"want {fmt(want)} (spec §4: reject completes at edge s)")
            await self.check_final(ctx + " (rejected)", read_all, tail_words)
            self.stats["ops"] += 1
            return res
        # 被接受：窗口里的读要么忙态、要么完成态，并且存在一个 d ≥ s+2 把它们分开
        bound = ref.bound_cycles("dec" if dec else "enc", m.last_op[2], m.out_len)
        lo = s + 1        # d > lo
        hi = None         # d ≤ hi
        obs = []
        for a, (e, v) in zip(raddrs, vals):
            obs.append((a, e, v))
        e0, v0 = vals[0]
        bz = m.busy_value(ref.R_STATUS, dec, cnt0)
        assert e0 == s + 1 and v0 == bz, (f"{ctx}: STATUS read at edge {e0} (CTRL at edge {s}) = {fmt(v0)}, "
                                          f"want busy {fmt(bz)} (spec §4: d ≥ s+2, BUSY seen at s+1)")
        lo, hi = self._window(obs, dec, cnt0, s, lo, hi, ctx)
        # 轮询 STATUS，间隔逐渐加大，最晚在沿 s+bound 读一次
        gap = 8
        while hi is None:
            cur = self.bus.cycle()
            nxt = min(cur + gap, s + bound)
            if nxt > cur:
                await self.bus.idle(nxt - cur)
            gap = min(gap * 2, 256)
            vals, _ = await self.bus.xfer([("r", ref.R_STATUS)])
            e, v = vals[0]
            lo, hi = self._window([(ref.R_STATUS, e, v)], dec, cnt0, s, lo, hi, ctx)
            if hi is None:
                assert e < s + bound, (f"{ctx}: still busy (STATUS {fmt(v)}) at edge {e}, {e - s} cycles after "
                                       f"the start at edge {s}; spec §4 bound is {bound} cycles "
                                       f"(IN_LEN {m.last_op[2]}, OUT_LEN {m.out_len})")
        dmax = hi - s
        self.last = {"s": s, "lo": lo, "hi": hi, "wedges": wedges}
        self.stats["ops"] += 1
        self.stats["max_cycles"] = max(self.stats["max_cycles"], dmax)
        if self.stats["min_d"] is None or lo + 1 - s < self.stats["min_d"]:
            self.stats["min_d"] = lo + 1 - s
        n = m.last_op[2] + (m.out_len if dec else 0)
        if n:
            self.stats["max_ratio"] = max(self.stats["max_ratio"], (lo + 1 - s) / n)
        await self.check_final(ctx, read_all, tail_words)
        return res

    def _window(self, obs, dec, cnt0, s, lo, hi, ctx):
        m = self.m
        for a, e, v in obs:
            bv = m.busy_value(a, dec, cnt0)
            dv = m.read(a)
            if v == bv and v == dv:
                continue
            if v == bv:
                lo = max(lo, e)
            elif v == dv:
                hi = e if hi is None else min(hi, e)
            else:
                raise AssertionError(
                    f"{ctx}: read index {a:#x} at edge {e} (start at edge {s}) = {fmt(v)}: neither the busy value "
                    f"{fmt(bv)} nor the final value {fmt(dv)} (spec §4: s+1..d-1 busy, from d final)")
            if hi is not None and lo >= hi:
                raise AssertionError(
                    f"{ctx}: reads after the start at edge {s} not monotone: busy seen at edge {lo}, final seen at "
                    f"edge {hi} (spec §4: every value changes together at edge d); last read index {a:#x} = {fmt(v)}")
        return lo, hi

    async def check_final(self, ctx, read_all=True, tail_words=1):
        m = self.m
        nw = (m.out_len + 7) // 8
        addrs = [ref.R_STATUS, ref.R_OUT_LEN, ref.R_OP_COUNT]
        if read_all:
            addrs += [ref.OUT_BUF0 + w for w in range(min(ref.OUT_WORDS, nw + tail_words))]
        vals, _ = await self.bus.xfer([("r", a) for a in addrs])
        for a, (e, v) in zip(addrs, vals):
            want = m.read(a)
            if v != want:
                kind = m.last_op[0] if m.last_op else "?"
                if a >= ref.OUT_BUF0:
                    w = a - ref.OUT_BUF0
                    gb = v.to_bytes(8, "little")
                    wb = want.to_bytes(8, "little")
                    i = next(i for i in range(8) if gb[i] != wb[i])
                    raise AssertionError(
                        f"{ctx}: OUT_BUF[{w}] at edge {e} = {fmt(v)}, want {fmt(want)}: first differing byte "
                        f"k={8 * w + i} is {gb[i]:#04x}, want {wb[i]:#04x} ({kind}, OUT_LEN {m.out_len}, "
                        f"bytes ≥ OUT_LEN read 0)")
                names = {ref.R_STATUS: "STATUS", ref.R_OUT_LEN: "OUT_LEN", ref.R_OP_COUNT: "OP_COUNT"}
                raise AssertionError(f"{ctx}: {names.get(a, hex(a))} at edge {e} = {fmt(v)}, want {fmt(want)} "
                                     f"({kind}, IN_LEN {m.last_op[2] if m.last_op else '?'})")

    async def encode(self, data, ctx, rng=None, **kw):
        await self.load(data, rng)
        await self.set_regs(in_len=len(data))
        return await self.run(1, ctx, **kw)

    async def decode(self, stream, out_max, ctx, rng=None, **kw):
        await self.load(stream, rng)
        await self.set_regs(in_len=len(stream), out_max=out_max)
        return await self.run(2, ctx, **kw)
