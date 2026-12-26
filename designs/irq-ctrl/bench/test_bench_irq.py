# Builder's bench for irq_ctrl (proves nothing; the Verifier's tests/ do). Cycle-exact checks of spec A-1..A-18.
# Every input is driven and every output sampled at the falling edge of a cycle: the cycle number `cyc` counts falling
# edges, so a strobe driven at step c is strobe cycle T = c, and an output sampled at step c is its value in cycle c.
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

TOP = "irq_ctrl"

ID, BUS_ADDR, BUS_SIZE, BUS_DATA, LINES, STATUS, COUNT = 0, 1, 2, 3, 4, 5, 6
ID_VALUE = 0x4952_5143_0000_0001
CLINT, PLIC = 0x0200_0000, 0x0C00_0000
MSIP, MTIMECMP, MTIME = CLINT, CLINT + 0x4000, CLINT + 0xBFF8
PEND, EN, THR, CLAIM = PLIC + 0x1000, PLIC + 0x2000, PLIC + 0x200000, PLIC + 0x200004
M64 = (1 << 64) - 1


def prio(i):
    return PLIC + 4 * i


class Bus:
    def __init__(self, dut):
        self.dut = dut
        self.cyc = 0
        self.replies = {}      # cycle -> rdata
        self.reads = []        # strobe cycles of reads
        self.last_bus = -100   # strobe cycle of the last executed-or-not BUS_DATA access we issued as "executing"

    async def step(self, op=None):
        d = self.dut
        await FallingEdge(d.clk)
        self.cyc += 1
        if int(d.reg_rvalid.value):
            assert self.cyc not in self.replies
            self.replies[self.cyc] = int(d.reg_rdata.value)
        d.reg_read.value = 0
        d.reg_write.value = 0
        if op is not None:
            kind, idx, val = op
            d.reg_addr.value = idx
            if kind == "r":
                d.reg_read.value = 1
                self.reads.append(self.cyc)
            else:
                d.reg_write.value = 1
                d.reg_wdata.value = val
        return self.cyc

    async def idle(self, n=1):
        for _ in range(n):
            await self.step()

    async def read(self, idx):
        return await self.step(("r", idx, 0))

    async def write(self, idx, v):
        return await self.step(("w", idx, v))

    async def result(self, T):
        while self.cyc < T + 8:
            await self.step()
        assert T + 8 in self.replies, f"no reply at T+8 for strobe {T}"
        for c in range(T + 1, T + 8):
            assert c not in self.replies or (c - 8) in self.reads, f"stray reply at {c}"
        return self.replies[T + 8]

    async def rd(self, idx):
        return await self.result(await self.read(idx))

    async def _bus_gap(self):
        while self.cyc + 1 < self.last_bus + 8:
            await self.step()

    async def dev_write(self, addr, size, v):
        await self.write(BUS_ADDR, addr)
        await self.write(BUS_SIZE, size)
        await self._bus_gap()
        T = await self.write(BUS_DATA, v)
        self.last_bus = T
        return T

    async def dev_read_strobe(self, addr, size):
        await self.write(BUS_ADDR, addr)
        await self.write(BUS_SIZE, size)
        await self._bus_gap()
        T = await self.read(BUS_DATA)
        self.last_bus = T
        return T

    async def dev_read(self, addr, size=4):
        T = await self.dev_read_strobe(addr, size)
        return T, await self.result(T)

    def check_replies(self):
        want = {T + 8 for T in self.reads}
        got = {c for c in self.replies if c <= self.cyc}
        assert got == {c for c in want if c <= self.cyc}, f"reply cycles {sorted(got ^ want)[:8]}"


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    b = Bus(dut)
    await b.idle(4)
    dut.rst_n.value = 1
    await b.idle(2)
    return b


async def status_trace(b, t_from, t_to):
    """read IRQ_STATUS strobed every cycle t_from..t_to; returns {t: status(t)}"""
    while b.cyc + 1 < t_from:
        await b.step()
    strobes = []
    while b.cyc + 1 <= t_to:
        strobes.append(await b.read(STATUS))
    out = {}
    for T in strobes:
        out[T] = await b.result(T)
    return out


def bit(v, n):
    return (v >> n) & 1


@cocotb.test()
async def test_a1_reply_latency(dut):
    b = await setup(dut)
    assert await b.rd(ID) == ID_VALUE
    assert await b.rd(BUS_SIZE) == 4
    # back-to-back reads every cycle
    await b.write(BUS_ADDR, 0xFFFF_FFFF_1234_5678)
    await b.write(BUS_SIZE, 0xFFFF_FFFF_FFFF_FFF9)
    await b.write(LINES, 0xFFFF_FFFF_FFFF_FFFF)
    idxs = [ID, BUS_ADDR, BUS_SIZE, LINES, 7, 262143, COUNT, 3 + 65536]
    strobes = [await b.read(i) for i in idxs]
    want = [ID_VALUE, 0x1234_5678, 9, 0x1FFFE, 0, 0, 0, 0]
    for T, w in zip(strobes, want):
        assert await b.result(T) == w, (T, w)
    # write then read in the next cycle sees it; read in the same... (no same-cycle access)
    await b.write(BUS_ADDR, 0xAB)
    T = await b.read(BUS_ADDR)
    assert await b.result(T) == 0xAB
    # writes to read-only / undefined indexes do nothing
    await b.write(ID, 0)
    await b.write(COUNT, 55)
    await b.write(STATUS, M64)
    await b.write(100, 5)
    assert await b.rd(ID) == ID_VALUE
    assert await b.rd(COUNT) == 0
    assert await b.rd(100) == 0
    await b.idle(10)
    b.check_replies()


@cocotb.test()
async def test_mtime_exact(dut):
    b = await setup(dut)
    # A-11: after reset mtime(R+k) = k; a read strobed at T returns mtime(T+2)
    T, v = await b.dev_read(MTIME, 8)
    T0, v0 = T, v
    T, v = await b.dev_read(MTIME, 8)
    assert v - v0 == T - T0
    V = 0x0000_0001_FFFF_FF00
    Tw = await b.dev_write(MTIME, 8, V)
    for _ in range(3):
        T, v = await b.dev_read(MTIME, 8)
        assert v == V + T - Tw - 1, (hex(v), hex(V + T - Tw - 1))
    await b.idle(13)
    T, v = await b.dev_read(MTIME, 8)
    assert v == V + T - Tw - 1
    # half reads
    T, lo = await b.dev_read(MTIME, 4)
    assert lo == (V + T - Tw - 1) & 0xFFFF_FFFF
    T, hi = await b.dev_read(MTIME + 4, 4)
    assert hi == (V + T - Tw - 1) >> 32
    # low-half write: low continues from the written value and carries
    def mt(t):  # mtime(t) model after the last write
        return (base + t - (Tb + 3)) & M64
    base, Tb = V, Tw
    Tl = await b.dev_write(MTIME, 4, 0xFFFF_FFF0 | (0xDEAD << 32))
    hi_before = mt(Tl + 2) >> 32
    base, Tb = (hi_before << 32) | 0xFFFF_FFF0, Tl
    T, v = await b.dev_read(MTIME, 8)
    assert v == mt(T + 2), (hex(v), hex(mt(T + 2)))
    await b.idle(20)
    T, v = await b.dev_read(MTIME, 8)
    assert v == mt(T + 2) and (v >> 32) == hi_before + 1
    # high-half write
    Th = await b.dev_write(MTIME + 4, 4, 0x7777_7777)
    lo_at = mt(Th + 2) & 0xFFFF_FFFF
    base, Tb = (0x7777_7777 << 32) | lo_at, Th
    T, v = await b.dev_read(MTIME, 8)
    assert v == mt(T + 2), (hex(v), hex(mt(T + 2)))
    # wrap
    Tw = await b.dev_write(MTIME, 8, M64 - 3)
    base, Tb = M64 - 3, Tw
    T, v = await b.dev_read(MTIME, 8)
    assert v == mt(T + 2)
    b.check_replies()


@cocotb.test()
async def test_mtip_msip_timing(dut):
    b = await setup(dut)
    V, C = 1000, 1040
    await b.dev_write(MTIMECMP, 8, C)
    Tm = await b.dev_write(MTIME, 8, V)
    tr = await status_trace(b, Tm + 4, Tm + 60)
    for t, s in tr.items():
        mt_prev = V + (t - 1) - (Tm + 3)
        assert bit(s, 7) == int(mt_prev >= C), (t, mt_prev, s)
    assert any(bit(s, 7) for s in tr.values()) and not all(bit(s, 7) for s in tr.values())
    # mtimecmp rewrite: MTIP follows from T+4
    Tc = await b.dev_write(MTIMECMP + 4, 4, 0xFFFF_FFFF)
    tr = await status_trace(b, Tc + 1, Tc + 6)
    assert [bit(tr[t], 7) for t in range(Tc + 1, Tc + 7)] == [1, 1, 1, 0, 0, 0], tr
    Tc = await b.dev_write(MTIMECMP, 8, 0)
    tr = await status_trace(b, Tc + 1, Tc + 6)
    assert [bit(tr[t], 7) for t in range(Tc + 1, Tc + 7)] == [0, 0, 0, 1, 1, 1], tr
    T, v = await b.dev_read(MTIMECMP, 8)
    assert v == 0
    # mtime write below mtimecmp clears MTIP from T+4
    await b.dev_write(MTIMECMP, 8, 1 << 40)
    Tm = await b.dev_write(MTIME, 8, (1 << 40) + 100)
    await b.idle(10)
    Tm = await b.dev_write(MTIME, 8, 5)
    tr = await status_trace(b, Tm + 1, Tm + 6)
    assert [bit(tr[t], 7) for t in range(Tm + 1, Tm + 7)] == [1, 1, 1, 0, 0, 0], tr
    # MSIP: from T+3
    Ts = await b.dev_write(MSIP, 4, 0xFFFF_FFFF)
    tr = await status_trace(b, Ts + 1, Ts + 5)
    assert [bit(tr[t], 3) for t in range(Ts + 1, Ts + 6)] == [0, 0, 1, 1, 1], tr
    T, v = await b.dev_read(MSIP, 4)
    assert v == 1
    T, v = await b.dev_read(MSIP, 8)
    assert v == 1
    Ts = await b.dev_write(MSIP, 4, 0xFFFF_FFFE)
    tr = await status_trace(b, Ts + 1, Ts + 5)
    assert [bit(tr[t], 3) for t in range(Ts + 1, Ts + 6)] == [1, 1, 0, 0, 0], tr
    # 8-byte write to msip word: bit 0 from wdata[0]
    await b.dev_write(MSIP, 8, 0xFFFF_FFFF_0000_0001)
    T, v = await b.dev_read(MSIP, 8)
    assert v == 1
    T, v = await b.dev_read(MSIP + 4, 4)
    assert v == 0
    b.check_replies()


@cocotb.test()
async def test_plic_timing(dut):
    b = await setup(dut)
    await b.dev_write(prio(5), 4, 0xFFFF_FFFA)          # WARL -> 2
    T, v = await b.dev_read(prio(5), 4)
    assert v == 2
    await b.dev_write(EN, 4, 0xFFFF_FFFF)
    T, v = await b.dev_read(EN, 4)
    assert v == 0x1FFFE
    await b.dev_write(THR, 4, 0)
    await b.idle(10)
    # A-14/A-18: IRQ_LINES write at T -> MEIP from T+5
    Tl = await b.write(LINES, 1 << 5)
    tr = await status_trace(b, Tl + 1, Tl + 7)
    assert [bit(tr[t], 11) for t in range(Tl + 1, Tl + 8)] == [0, 0, 0, 0, 1, 1, 1], tr
    T, v = await b.dev_read(PEND, 4)
    assert v == 1 << 5
    # threshold-free claim: threshold 7 > priority 2, MEIP drops, claim still returns 5
    Tt = await b.dev_write(THR, 4, 0xFFFF_FFFF)
    tr = await status_trace(b, Tt + 7, Tt + 10)
    assert [bit(tr[t], 11) for t in range(Tt + 7, Tt + 11)] == [1, 1, 0, 0], tr   # from T+9
    T, v = await b.dev_read(THR, 4)
    assert v == 7
    Tc, v = await b.dev_read(CLAIM, 4)
    assert v == 5
    T, v = await b.dev_read(PEND, 4)
    assert v == 0                                      # claimed; line high but in service
    T, v = await b.dev_read(CLAIM, 4)
    assert v == 0
    # claim -> MEIP from T+9 (threshold 0 again, re-pend via complete)
    await b.dev_write(THR, 4, 0)
    Tp = await b.dev_write(PLIC + 0x200004, 4, 5)        # complete 5, line still high
    tr = await status_trace(b, Tp + 8, Tp + 11)
    assert [bit(tr[t], 11) for t in range(Tp + 8, Tp + 12)] == [0, 0, 1, 1], tr   # from T+10
    Tc = await b.dev_read_strobe(CLAIM, 4)
    tr = await status_trace(b, Tc + 7, Tc + 10)
    assert await b.result(Tc) == 5
    assert [bit(tr[t], 11) for t in range(Tc + 7, Tc + 11)] == [1, 1, 0, 0], tr   # from T+9
    # line low, complete: no re-pend
    await b.write(LINES, 0)
    await b.dev_write(CLAIM, 4, 5)
    await b.idle(10)
    T, v = await b.dev_read(PEND, 4)
    assert v == 0
    await b.idle(10)
    b.check_replies()


@cocotb.test()
async def test_pending_eval_cycle(dut):
    b = await setup(dut)
    for gap, want in ((1, 0), (2, 1)):
        await b.write(BUS_ADDR, PEND)
        await b.write(BUS_SIZE, 4)
        await b.write(LINES, 0)
        # clear pending of 9 (claim needs enable + prio): enable all, prio 1
        await b.dev_write(prio(9), 4, 1)
        await b.dev_write(EN, 4, 1 << 9)
        await b.dev_read(CLAIM, 4)
        await b.dev_write(CLAIM, 4, 9)
        await b.idle(10)
        T, v = await b.dev_read(PEND, 4)
        assert v == 0
        await b.write(BUS_ADDR, PEND)
        await b.idle(10)
        Tl = await b.write(LINES, 1 << 9)
        await b.idle(gap - 1)
        T = await b.read(BUS_DATA)
        assert T == Tl + gap
        b.last_bus = T
        assert await b.result(T) == (want << 9), (gap, want)
    b.check_replies()


@cocotb.test()
async def test_claim_order_and_drop(dut):
    b = await setup(dut)
    for i in (3, 9, 12):
        await b.dev_write(prio(i), 4, 4)
    await b.dev_write(prio(7), 4, 0)
    await b.dev_write(EN, 4, (1 << 3) | (1 << 9) | (1 << 7))   # 12 not enabled
    await b.write(LINES, (1 << 3) | (1 << 9) | (1 << 7) | (1 << 12))
    await b.idle(10)
    T, v = await b.dev_read(PEND, 4)
    assert v == (1 << 3) | (1 << 9) | (1 << 7) | (1 << 12)
    # A-6: claim at T, a BUS_DATA read at T+3 and T+7 dropped (reads 0, no claim, not counted), T+8 executes
    c0 = await b.rd(COUNT)
    await b.write(BUS_ADDR, CLAIM)
    await b.write(BUS_SIZE, 4)
    await b.idle(8)
    T = await b.read(BUS_DATA)
    await b.idle(2)
    Td = await b.read(BUS_DATA)
    await b.idle(3)
    Td2 = await b.read(BUS_DATA)
    T8 = await b.read(BUS_DATA)
    assert (Td, Td2, T8) == (T + 3, T + 7, T + 8)
    b.last_bus = T8
    assert await b.result(T) == 3
    assert await b.result(Td) == 0
    assert await b.result(Td2) == 0
    assert await b.result(T8) == 9
    assert await b.rd(COUNT) == c0 + 2
    T, v = await b.dev_read(CLAIM, 4)
    assert v == 0                     # 7 has priority 0, 12 not enabled
    # dropped write: complete 3 at T+1 of a busy access is ignored
    await b.write(BUS_ADDR, CLAIM)
    await b.write(BUS_SIZE, 4)
    await b.idle(8)
    T = await b.write(BUS_DATA, 9)    # complete 9 (executes)
    Td = await b.write(BUS_DATA, 3)   # dropped
    assert Td == T + 1
    b.last_bus = T
    await b.idle(12)
    T, v = await b.dev_read(PEND, 4)
    assert v == (1 << 9) | (1 << 7) | (1 << 12)   # 9 re-pended (line high), 3 still in service
    # complete of a not-enabled ID (12) is ignored; ID 0 / 17 ignored
    await b.dev_write(CLAIM, 4, 0)
    await b.dev_write(CLAIM, 4, 17)
    T, v = await b.dev_read(CLAIM, 4)
    assert v == 9
    # 8-byte access to PLIC: no claim, reads 0; misaligned / bad size / outside: read 0
    await b.dev_write(CLAIM, 4, 9)
    await b.idle(10)
    T, v = await b.dev_read(THR, 8)
    assert v == 0
    T, v = await b.dev_read(CLAIM, 8)
    assert v == 0
    T, v = await b.dev_read(PLIC + 0x200006, 4)
    assert v == 0
    T, v = await b.dev_read(CLAIM, 5)
    assert v == 0
    T, v = await b.dev_read(0x1000_0000, 4)
    assert v == 0
    T, v = await b.dev_read(MTIME + 4, 8)
    assert v == 0
    await b.dev_write(prio(9), 8, 0)       # ignored
    T, v = await b.dev_read(CLAIM, 4)
    assert v == 9                          # still claimable: no 8-byte claim happened, no prio write
    T, v = await b.dev_read(prio(9), 4)
    assert v == 4
    # priority 0 / tie / other regs read 0
    T, v = await b.dev_read(PLIC + 0x0, 4)
    assert v == 0
    T, v = await b.dev_read(PLIC + 0x44, 4)
    assert v == 0
    b.check_replies()


@cocotb.test()
async def test_reset(dut):
    b = await setup(dut)
    await b.dev_write(MSIP, 4, 1)
    await b.dev_write(MTIMECMP, 8, 0)
    await b.write(LINES, 0x1FFFE)
    await b.write(BUS_ADDR, 0x1234)
    await b.write(BUS_SIZE, 8)
    await b.idle(10)
    s = await b.rd(STATUS)
    assert bit(s, 3) == 1 and bit(s, 7) == 1
    # a read in flight across a reset is never answered. Setting rst_n right after the step of cycle c sets rst_n(c).
    T = await b.read(ID)
    await b.idle(2)
    dut.rst_n.value = 0                      # rst_n(T+2) = 0
    await b.idle(3)
    dut.rst_n.value = 1                      # rst_n(T+5) = 1: R = T+5
    R = b.cyc
    assert R == T + 5
    T1 = await b.read(BUS_SIZE)              # strobe R+1 runs normally
    assert await b.result(T1) == 4
    for c in range(T + 1, T1 + 9):
        assert c not in b.replies or c == T1 + 8, c
    b.reads.remove(T)
    assert await b.rd(BUS_ADDR) == 0
    assert await b.rd(LINES) == 0
    assert await b.rd(STATUS) == 0
    assert await b.rd(COUNT) == 0
    T, v = await b.dev_read(MTIMECMP, 8)
    assert v == M64
    await b.idle(3)
    b.check_replies()


@cocotb.test()
async def test_mtime_after_reset(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    b = Bus(dut)
    await b.idle(3)
    await b.write(BUS_SIZE, 8)       # strobed while rst_n is low: ignored
    await b.idle(1)
    dut.rst_n.value = 1              # rst_n high from this cycle: R
    R = b.cyc
    T = await b.read(BUS_SIZE)
    assert await b.result(T) == 4
    await b.write(BUS_ADDR, MTIME)
    await b.write(BUS_SIZE, 8)
    T = await b.read(BUS_DATA)
    v = await b.result(T)
    assert v == T + 2 - R, (v, T, R)    # mtime(R) = 0, read returns mtime(T+2)
    # strobe in cycle R itself executes: write BUS_ADDR at R after a fresh reset
    dut.rst_n.value = 0
    await b.idle(2)
    dut.rst_n.value = 1
    R = b.cyc
    # the step at R has already been taken (its strobe was idle); next is R+1
    T = await b.read(BUS_DATA)          # BUS_ADDR reset to 0: illegal, reads 0
    assert await b.result(T) == 0
    assert await b.rd(COUNT) == 1
