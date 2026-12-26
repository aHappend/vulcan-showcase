"""movavg 的 softreg 总线台架（cocotb）。

拍的约定：下降沿之后驱动下一个上升沿要采样的输入，ReadOnly 采样 reg_rvalid / reg_rdata（也就是 shell 在
这个上升沿采到的值）。第 k 个上升沿记作 edge k（从调度表的第 0 项起数）。
- 读在 edge e 被采样，应答必须在 edge e+1 .. e+3，每个读恰好一个，按顺序，同一测试里拍数固定。
- rst_n 为低的沿上 reg_rvalid 必须为 0，之前在途的读丢弃、不再应答。
- 检查器（movavg_ref.BusChecker）按沿的顺序处理访问：读要等它的应答到了才处理，之后的访问排在它后面。
"""
from collections import deque
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly

from movavg_ref import (BusChecker, CheckError, REG_CTRL, REG_N, REG_SAMPLE, REG_OUT, REG_STATUS,
                        CTRL_CLEAR_HIST, CTRL_CLEAR_FLAGS, VIS_MAX, M64)

PRE = "P"     # 复位前的拍：不检查
RST = "X"     # rst_n 为低的拍（可以带一个访问，设计必须忽略）
WR = "W"
RD = "R"


class Sched:
    """逐沿的访问表。每项是 None（空闲）或 (kind, addr, data)。"""

    def __init__(self, rng, gaps=(0,)):
        self.rng = rng
        self.gaps = gaps
        self.ops = []
        self.last_sample_edge = -10**9
        self.samples = 0

    @property
    def edge(self):
        return len(self.ops)

    def _gap(self):
        g = self.rng.choice(self.gaps) if len(self.gaps) > 1 else self.gaps[0]
        if g:
            self.ops.extend([None] * g)

    def start(self, rst_cycles=5):
        """复位前 2 拍不复位（不检查），再拉低 rst_n。"""
        self.ops += [(PRE, 0, 0)] * 2 + [(RST, 0, 0)] * rst_cycles

    def reset(self, cycles=5, with_access=None):
        for i in range(cycles):
            if with_access and i < len(with_access):
                k, a, d = with_access[i]
                self.ops.append((RST, a, d, k))
            else:
                self.ops.append((RST, 0, 0))

    def w(self, addr, data, gap=True):
        self.ops.append((WR, addr, data & M64))
        if gap:
            self._gap()

    def r(self, addr, gap=True):
        self.ops.append((RD, addr, 0))
        if gap:
            self._gap()

    def idle(self, n):
        self.ops.extend([None] * n)

    def sample(self, x, junk=False, gap=True):
        d = x & 0xFFFF
        if junk:
            d |= self.rng.getrandbits(48) << 16
        self.last_sample_edge = self.edge
        self.samples += 1
        self.w(REG_SAMPLE, d, gap)

    def samples_(self, xs, junk_rate=0.25):
        for x in xs:
            self.sample(x, junk=self.rng.random() < junk_rate)

    def setn(self, n, gap=True):
        self.w(REG_N, n, gap)

    def clear(self, bits=CTRL_CLEAR_HIST, gap=True):
        self.w(REG_CTRL, bits, gap)

    def clear_flags(self, gap=True):
        self.w(REG_CTRL, CTRL_CLEAR_FLAGS, gap)

    def pop(self, gap=True):
        self.r(REG_OUT, gap)

    def status(self, gap=True):
        self.r(REG_STATUS, gap)

    def wait_done(self):
        """空闲到最后一个样本一定可见（接受沿 + 65）之后。"""
        need = self.last_sample_edge + VIS_MAX - self.edge
        if need > 0:
            self.idle(need)

    def drain(self, count):
        """等全部算完，弹出 count 个（都必须有效），再读一次 STATUS。"""
        self.wait_done()
        for _ in range(count):
            self.pop()
        self.status()


class Runner:
    def __init__(self, dut, checker=None):
        self.dut = dut
        self.chk = checker or BusChecker()
        self.queue = deque()     # 待检查的访问：[edge, kind, addr, data, resp]
        self.unanswered = deque()
        self.lat = None
        self.lat_seen = set()
        self.edges = 0

    def _drain(self):
        q = self.queue
        chk = self.chk
        while q:
            ent = q[0]
            kind = ent[1]
            if kind == RD:
                if ent[4] is None:
                    return
                q.popleft()
                if ent[4] == "dropped":
                    continue
                chk.read(ent[0], ent[2], ent[4])
            else:
                q.popleft()
                if kind == WR:
                    chk.write(ent[0], ent[2], ent[3])
                elif kind == RST:
                    chk.do_reset(ent[0])

    async def run(self, sched):
        dut = self.dut
        fe = FallingEdge(dut.clk)
        ro = ReadOnly()
        cur = {"rst_n": 1, "reg_read": 0, "reg_write": 0, "reg_addr": 0, "reg_wdata": 0}
        sigs = {k: getattr(dut, k) for k in cur}
        for k, v in cur.items():
            sigs[k].value = v
        unanswered = self.unanswered
        checking = False
        for e, op in enumerate(sched.ops):
            await fe
            if op is None:
                want = {"rst_n": 1, "reg_read": 0, "reg_write": 0}
            else:
                kind = op[0]
                if kind in (PRE, RST):
                    acc = op[3] if len(op) > 3 else None
                    want = {"rst_n": 0 if kind == RST else 1,
                            "reg_read": 1 if acc == RD else 0, "reg_write": 1 if acc == WR else 0,
                            "reg_addr": op[1], "reg_wdata": op[2]}
                else:
                    want = {"rst_n": 1, "reg_read": 1 if kind == RD else 0,
                            "reg_write": 1 if kind == WR else 0, "reg_addr": op[1], "reg_wdata": op[2]}
            for k, v in want.items():
                if cur[k] != v:
                    sigs[k].value = v
                    cur[k] = v
            await ro
            if op is not None and op[0] == PRE:
                continue
            rvalid = dut.reg_rvalid.value
            if not rvalid.is_resolvable:
                raise CheckError("edge %d: reg_rvalid is %s (not 0/1)" % (e, rvalid))
            rv = int(rvalid)
            if op is not None and op[0] == RST:
                checking = True
                if rv:
                    raise CheckError("edge %d: reg_rvalid=1 while rst_n is low (want 0 in every reset cycle)" % e)
                for ent in unanswered:
                    ent[4] = "dropped"
                unanswered.clear()
                self.queue.append([e, RST, 0, 0, None])
                self._drain()
                continue
            if not checking:
                continue
            if rv:
                if not unanswered:
                    raise CheckError("edge %d: reg_rvalid=1 with no read waiting for an answer (stray answer)" % e)
                ent = unanswered.popleft()
                lat = e - ent[0]
                if not 1 <= lat <= 3:
                    raise CheckError("edge %d: answer to the read of index %#x at edge %d came after %d cycles, "
                                     "want 1..3" % (e, ent[2], ent[0], lat))
                if self.lat is None:
                    self.lat = lat
                elif lat != self.lat:
                    raise CheckError("edge %d: answer to the read of index %#x at edge %d came after %d cycles, "
                                     "but earlier reads were answered after %d: the latency must be one fixed "
                                     "value" % (e, ent[2], ent[0], lat, self.lat))
                d = dut.reg_rdata.value
                if not d.is_resolvable:
                    raise CheckError("edge %d: reg_rdata is %s while reg_rvalid=1" % (e, d))
                ent[4] = int(d)
            elif unanswered and e - unanswered[0][0] >= 3:
                ent = unanswered[0]
                raise CheckError("edge %d: no answer to the read of index %#x at edge %d within 3 cycles"
                                 % (e, ent[2], ent[0]))
            if op is not None:
                ent = [e, op[0], op[1], op[2], None]
                self.queue.append(ent)
                if op[0] == RD:
                    unanswered.append(ent)
            self._drain()
        if unanswered:
            ent = unanswered[0]
            raise CheckError("end of test: the read of index %#x at edge %d was never answered" % (ent[2], ent[0]))
        self._drain()
        assert not self.queue
        self.edges = len(sched.ops)


async def start(dut):
    Clock(dut.clk, 10, unit="ns").start()
    dut.rst_n.value = 1
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0


async def run_sched(dut, sched, checker=None):
    await start(dut)
    r = Runner(dut, checker)
    if sched.ops and sched.ops[-1] is not None:
        sched.idle(6)
    else:
        sched.idle(6)
    await r.run(sched)
    dut._log.info("edges %d, reads %d (OUT valid %d, OUT empty %d), read latency %s",
                  r.edges, r.chk.n_reads, r.chk.n_out_valid, r.chk.n_out_invalid, r.lat)
    return r
