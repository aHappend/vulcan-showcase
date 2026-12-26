"""wrr_arb 的 cocotb 总线台架（softreg 寄存器总线，spec/architecture.md §2）。

时钟 10 ns，start_high=False：上升沿在 5+10k ns，下降沿在 10k ns。
每个时钟周期台架只等一个下降沿：下降沿时驱动下一个上升沿要采样的输入，等到下一个下降沿时，
刚过去的上升沿（沿号 bus.edge）已经采样了这些输入，此刻读到的 reg_rvalid / reg_rdata 就是该沿之后的输出。
读应答按顺序配给最早发出、还没应答的读；记下每个读的延迟（应答所在沿 − 采样读的沿，spec 的 L=2 即 2），
只有 test_regs 断言 L=2。没有未应答的读时出现 reg_rvalid=1 算多余脉冲（一拍以上的 rvalid 也由此抓到）；
一个读 1023 拍没有应答算超时。
"""
import collections

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

import wrr_model as M

READ_TIMEOUT = 1023


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.clk = dut.clk
        self.rvalid = dut.reg_rvalid
        self.rdata = dut.reg_rdata
        self.edge = 0
        self.pending = collections.deque()
        self.lat_min = None
        self.lat_max = None
        self.lat_bad = None       # 第一个延迟不是 2 的读：(索引, 采样沿, 延迟)
        self.nreads = 0
        self.nwrites = 0
        self._rd = 0
        self._wr = 0
        self._rst = 0

    def _set(self, rd, wr, addr, data, rst):
        d = self.dut
        if rd != self._rd:
            d.reg_read.value = rd
            self._rd = rd
        if wr != self._wr:
            d.reg_write.value = wr
            self._wr = wr
        if addr is not None:
            d.reg_addr.value = addr
        if data is not None:
            d.reg_wdata.value = data
        if rst != self._rst:
            d.rst_n.value = rst
            self._rst = rst

    def _sample(self, E):
        if int(self.rvalid.value):
            if not self.pending:
                raise AssertionError(
                    f"edge {E}: reg_rvalid=1 with no read outstanding (a stray pulse, or reg_rvalid high "
                    f"for more than one cycle per read; spec §2: exactly one cycle per read)")
            T, a, sink, i = self.pending.popleft()
            lat = E - T
            self.nreads += 1
            if self.lat_min is None or lat < self.lat_min:
                self.lat_min = lat
            if self.lat_max is None or lat > self.lat_max:
                self.lat_max = lat
            if lat != 2 and self.lat_bad is None:
                self.lat_bad = (a, T, lat)
            sink[i] = int(self.rdata.value)
        if self.pending and E - self.pending[0][0] >= READ_TIMEOUT:
            T, a, _, _ = self.pending[0]
            raise AssertionError(
                f"read of index {a:#x} sampled at edge {T} not answered within {READ_TIMEOUT} cycles "
                f"(now edge {E}; spec §2: answered at edge T+2)")

    async def cycle(self, op=None, rst=1):
        """一个时钟周期。op: None | ('w', addr, data) | ('r', addr, sink, idx)。"""
        if op is None:
            self._set(0, 0, None, None, rst)
        elif op[0] == 'r':
            self._set(1, 0, op[1], None, rst)
        else:
            self._set(0, 1, op[1], op[2], rst)
            self.nwrites += 1
        await FallingEdge(self.clk)
        self.edge += 1
        E = self.edge
        if rst == 0:
            self.pending.clear()
            if int(self.rvalid.value):
                raise AssertionError(
                    f"edge {E}: reg_rvalid=1 after an edge that sampled rst_n=0 "
                    f"(spec §1: reads outstanding at reset are not answered, nothing answers during reset)")
            return
        if op is not None and op[0] == 'r':
            self.pending.append((E, op[1], op[2], op[3]))
        self._sample(E)

    async def drain(self):
        while self.pending:
            await self.cycle(None)

    async def seq(self, ops, drain=True):
        """每个 op 一拍，背靠背：第 i 个 op 由沿 bus.edge(调用前) + 1 + i 采样。返回各读的值（按顺序）。"""
        nr = sum(1 for o in ops if o is not None and o[0] == 'r')
        out = [None] * nr
        i = 0
        for o in ops:
            if o is not None and o[0] == 'r':
                await self.cycle(('r', o[1], out, i))
                i += 1
            else:
                await self.cycle(o)
        if drain:
            await self.drain()
        return out

    async def write(self, a, d):
        await self.cycle(('w', a, d))

    async def writes(self, pairs):
        for a, d in pairs:
            await self.cycle(('w', a, d))

    async def read(self, a):
        out = [None]
        await self.cycle(('r', a, out, 0))
        await self.drain()
        return out[0]

    async def reads(self, addrs):
        return await self.seq([('r', a) for a in addrs])

    async def idle(self, n):
        for _ in range(n):
            await self.cycle(None)

    async def skip(self, n):
        """n 个上升沿什么都不发（一个 Timer），只用在没有未应答读的时候。"""
        assert not self.pending, "bench: skip with reads outstanding"
        if n <= 0:
            return
        self._set(0, 0, None, None, 1)
        await Timer(10 * n - 2, unit="ns")
        await FallingEdge(self.clk)
        self.edge += n
        if int(self.rvalid.value):
            raise AssertionError(f"edge {self.edge}: reg_rvalid=1 with no read outstanding (after {n} idle cycles)")

    async def reset(self, n=4):
        for _ in range(n):
            await self.cycle(None, rst=0)
        self._set(0, 0, None, None, 1)
        await Timer(2, unit="ns")   # rst_n 已放开、下一个上升沿之前：组合门控的 rvalid 也要是 0
        if int(self.rvalid.value):
            raise AssertionError(f"after edge {self.edge}: reg_rvalid=1 just after rst_n was released, with no read")
        await self.cycle(None)


async def start(dut):
    """起时钟、复位，返回 Bus。"""
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    Clock(dut.clk, 10, unit="ns").start(start_high=False)
    bus = Bus(dut)
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    bus.edge = 1
    await bus.reset(4)
    return bus


# ---------------------------------------------------------------- 一次完整运行
def load_ops(case):
    L = len(case.reqs)
    ops = [('w', M.REG_WEIGHTS, M.weights_word(case.weights)), ('w', M.REG_LEN, L)]
    for k, w in enumerate(M.req_words(case.reqs, case.tail)):
        ops.append(('w', M.REQ_BASE + k, w))
    return ops


async def load(bus, case):
    for o in load_ops(case):
        await bus.cycle(o)


async def wait_done(bus, what, max_reads=1500):
    """逐个读 STATUS（每个 3 拍）直到 BUSY=0。返回 (STATUS, 读的次数)。"""
    for n in range(max_reads):
        st = await bus.read(M.REG_STATUS)
        if not st & M.ST_BUSY:
            return st, n + 1
    raise AssertionError(f"{what}: STATUS still BUSY after {max_reads} reads ({3 * max_reads} cycles) past the expected end")


class Result:
    __slots__ = ("grants", "words", "last_grants", "run_count", "rc0", "status", "S")


async def run_case(bus, case):
    """写入、START、跳过 LEN 拍、轮询 STATUS，再读回 GRANT 的前 ⌈LEN/8⌉ 字、LAST_GRANTS、RUN_COUNT、STATUS。"""
    L = len(case.reqs)
    await load(bus, case)
    rc0 = await bus.read(M.REG_RUN_COUNT)
    await bus.write(M.REG_CTRL, 1)
    S = bus.edge
    await bus.skip(L)
    st, _ = await wait_done(bus, f"case {case.name} (LEN={L})")
    nw = M.nwords(L)
    vals = await bus.reads([M.GRANT_BASE + k for k in range(nw)] + [M.REG_LAST_GRANTS, M.REG_RUN_COUNT, M.REG_STATUS])
    r = Result()
    r.words = vals[:nw]
    r.grants = M.unpack_beats(vals[:nw], L)
    r.last_grants = vals[nw]
    r.run_count = vals[nw + 1]
    r.rc0 = rc0
    r.status = (st, vals[nw + 2])
    r.S = S
    return r


def _ctx(seq, k):
    lo = max(0, k - 4)
    return "[" + ", ".join(f"{x:#04x}" for x in seq[lo:k + 1]) + "]"


def check_grants(case, got, want):
    """逐拍比较；第一处不同时报出拍号、请求、权重和前几拍。返回比对的拍数。"""
    L = len(case.reqs)
    assert len(got) == L and len(want) == L, f"bench: lengths {len(got)} {len(want)} {L}"
    for k in range(L):
        if got[k] != want[k]:
            lo = max(0, k - 4)
            raise AssertionError(
                f"case {case.name} (LEN={L}, weights={case.weights}): beat {k}: grant {got[k]:#04x}, "
                f"want {want[k]:#04x} (req {case.reqs[k]:#04x}); beats {lo}..{k}: req {_ctx(case.reqs, k)}, "
                f"got {_ctx(got, k)}, want {_ctx(want, k)}")
    return L


def check_run(case, r, want):
    """授权逐拍、LAST_GRANTS、RUN_COUNT+1、STATUS=0x2。"""
    L = len(case.reqs)
    n = check_grants(case, r.grants, want)
    wl = sum(1 for g in want if g)
    assert r.status[0] == M.ST_DONE and r.status[1] == M.ST_DONE, (
        f"case {case.name} (LEN={L}): STATUS after the run {r.status[0]:#x} / {r.status[1]:#x}, want 0x2 (DONE, not BUSY, no ERR)")
    assert r.last_grants == wl, f"case {case.name} (LEN={L}): LAST_GRANTS {r.last_grants}, want {wl}"
    assert r.run_count == (r.rc0 + 1) % (1 << 64), (
        f"case {case.name} (LEN={L}): RUN_COUNT {r.run_count} after the run, {r.rc0} before it, want +1")
    return n


def onehot_check(case, got):
    """ONEHOT：每拍最多一位；授权路这拍有请求且权重非 0；有有效请求就有授权。返回检查的拍数。"""
    vm = M.valid_mask(case.weights)
    for k, g in enumerate(got):
        r = case.reqs[k]
        v = r & vm
        if g & (g - 1):
            raise AssertionError(f"case {case.name} beat {k}: grant {g:#04x} has more than one bit set (req {r:#04x}, weights {case.weights})")
        if g and not (g & v):
            raise AssertionError(
                f"case {case.name} beat {k}: grant {g:#04x} to a path without a valid request (req {r:#04x}, weights {case.weights})")
        if v and not g:
            raise AssertionError(
                f"case {case.name} beat {k}: no grant though paths {v:#04x} request with nonzero weight (req {r:#04x}, weights {case.weights})")
    return len(got)


async def run_timed(bus, case, extra=64):
    """写入后 START，从沿 S+1 起每拍一个 STATUS 读（流水），找完成沿 D：读在沿 T 第一次见 DONE=1 则 D=T−1。
    返回 (S, D 或 None, 各读的值)。之后读回结果并返回 Result（S 同上）。"""
    L = len(case.reqs)
    await load(bus, case)
    rc0 = await bus.read(M.REG_RUN_COUNT)
    nr = L + extra
    out = [None] * nr
    await bus.cycle(('w', M.REG_CTRL, 1))
    S = bus.edge
    for i in range(nr):
        await bus.cycle(('r', M.REG_STATUS, out, i))
    await bus.drain()
    first = next((i for i, v in enumerate(out) if v & M.ST_DONE), None)
    D = None if first is None else S + 1 + first - 1
    if first is None:
        st, _ = await wait_done(bus, f"case {case.name} (LEN={L})")
    else:
        st = out[-1]
    nw = M.nwords(L)
    vals = await bus.reads([M.GRANT_BASE + k for k in range(nw)] + [M.REG_LAST_GRANTS, M.REG_RUN_COUNT, M.REG_STATUS])
    r = Result()
    r.words = vals[:nw]
    r.grants = M.unpack_beats(vals[:nw], L)
    r.last_grants = vals[nw]
    r.run_count = vals[nw + 1]
    r.rc0 = rc0
    r.status = (st, vals[nw + 2])
    r.S = S
    return S, D, out, r
