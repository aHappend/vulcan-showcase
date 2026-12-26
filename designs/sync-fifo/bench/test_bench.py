"""Builder's bench for sync_fifo (proves nothing; the Verifier's tests in tests/ do).

A per-edge cycle model of spec/architecture.md R-1..R-10: at every rising edge k the bench
drives (rst_n, reg_read, reg_write, reg_addr, reg_wdata) for k, and checks reg_rvalid /
reg_rdata as edge k samples them (set up just before the edge) against the model:
  - a read sampled at edge t is answered at edge t+3 (L = 3), in order;
  - an edge with rst_n = 0 resets the model, answers nothing and drops every pending read;
  - a read and a write at one edge = the read only.
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, Timer

TOP = "sync_fifo"

M64 = (1 << 64) - 1
DEPTH = 512


class Model:
    def __init__(self):
        self.reset()

    def reset(self):
        self.q = []
        self.ae = 0
        self.af = 512
        self.uf = 0
        self.of = 0

    def status(self):
        lv = len(self.q)
        return ((lv == 0) | ((lv == DEPTH) << 1) | ((lv <= self.ae) << 2) |
                ((lv >= self.af) << 3) | (self.uf << 4) | (self.of << 5))

    def read(self, a):
        if a == 1:
            if self.q:
                return self.q.pop(0)
            self.uf = 1
            return 0
        if a == 2:
            return len(self.q)
        if a == 3:
            return self.status()
        if a == 4:
            return self.ae
        if a == 5:
            return self.af
        return 0

    def write(self, a, d):
        if a == 0:
            if len(self.q) == DEPTH:
                self.of = 1
            else:
                self.q.append(d)
        elif a == 4:
            self.ae = d & 0x3FF
        elif a == 5:
            self.af = d & 0x3FF
        elif a == 6:
            self.q = []
            self.uf = 0
            self.of = 0


class Bench:
    def __init__(self, dut):
        self.dut = dut
        self.m = Model()
        self.pending = []   # (due_edge, value)
        self.edge = 0
        self.answers = 0
        self.reads = 0

    async def step(self, rst_n=1, rd=0, wr=0, addr=0, data=0):
        dut = self.dut
        await FallingEdge(dut.clk)
        dut.rst_n.value = rst_n
        dut.reg_read.value = rd
        dut.reg_write.value = wr
        dut.reg_addr.value = addr
        dut.reg_wdata.value = data
        await Timer(1, unit="ns")
        got_v = int(dut.reg_rvalid.value)
        got_d = int(dut.reg_rdata.value)
        k = self.edge
        # model of edge k
        if not rst_n:
            exp_v = 0
            self.pending.clear()
            self.m.reset()
        else:
            exp_v = 0
            if self.pending and self.pending[0][0] == k:
                exp_v = 1
                _, exp_d = self.pending.pop(0)
            if rd:
                self.reads += 1
                self.pending.append((k + 3, self.m.read(addr if addr < 7 else 99)))
            elif wr:
                if addr < 7:
                    self.m.write(addr, data)
        assert got_v == exp_v, f"edge {k}: reg_rvalid {got_v}, expected {exp_v}"
        if exp_v:
            self.answers += 1
            assert got_d == exp_d, f"edge {k}: reg_rdata {got_d:#x}, expected {exp_d:#x}"
        await RisingEdge(dut.clk)
        self.edge += 1

    async def drain(self, n=4):
        for _ in range(n):
            await self.step()


async def start(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    b = Bench(dut)
    for _ in range(3):
        await b.step(rst_n=0, rd=1, wr=1, addr=1, data=M64)
    return b


def rand_word(r):
    c = r.random()
    if c < 0.05:
        return 0
    if c < 0.1:
        return M64
    return r.getrandbits(64)


@cocotb.test()
async def test_reset_values_and_map(dut):
    b = await start(dut)
    for a in [2, 3, 4, 5, 1, 3, 0, 6, 7, 8, 0x3FFFF, 0x10000, 0x20001, 0x40, 0x10002]:
        await b.step(rd=1, addr=a)
    # writes to read-only / unmapped change nothing
    for a in [1, 2, 3, 7, 0x3FFFF, 0x10000, 0x10004, 0x20006]:
        await b.step(wr=1, addr=a, data=M64)
    for a in [2, 3, 4, 5]:
        await b.step(rd=1, addr=a)
    await b.drain()
    assert b.answers == b.reads


@cocotb.test()
async def test_fill_overflow_drain(dut):
    r = random.Random(1)
    b = await start(dut)
    await b.step(wr=1, addr=4, data=100)
    await b.step(wr=1, addr=5, data=0)
    await b.step(rd=1, addr=3)
    for _ in range(DEPTH + 3):
        await b.step(wr=1, addr=0, data=rand_word(r))
        await b.step(rd=1, addr=2)
        await b.step(rd=1, addr=3)
    await b.step(rd=1, addr=1)                 # pop from full ...
    await b.step(wr=1, addr=0, data=0x1234)    # ... push at once: accepted
    await b.step(wr=1, addr=0, data=0x5678)    # dropped
    await b.step(rd=1, addr=1)                 # pops the head
    for _ in range(DEPTH + 3):
        await b.step(rd=1, addr=1)
        await b.step(rd=1, addr=3)
    await b.step(wr=1, addr=0, data=0xABCD)    # push into empty
    await b.step(rd=1, addr=1)                 # pop at once returns it
    await b.step(rd=1, addr=1)                 # underflow
    await b.step(wr=1, addr=6, data=0)
    await b.step(rd=1, addr=3)
    await b.drain()
    assert b.answers == b.reads


@cocotb.test()
async def test_random_with_resets(dut):
    r = random.Random(7)
    b = await start(dut)
    addrs = [0, 0, 0, 1, 1, 1, 2, 3, 4, 5, 6]
    for n in range(60000):
        if r.random() < 0.0015:
            for _ in range(r.randint(1, 4)):
                await b.step(rst_n=0, rd=r.getrandbits(1), wr=r.getrandbits(1),
                             addr=r.getrandbits(18), data=r.getrandbits(64))
            continue
        bias = (n // 3000) % 3        # phases: push-heavy, pop-heavy, mixed
        c = r.random()
        if c < 0.15:
            await b.step()
            continue
        if c < 0.17:
            a = r.getrandbits(18)
        elif bias == 0 and c < 0.6:
            a = 0
        elif bias == 1 and c < 0.6:
            a = 1
        else:
            a = r.choice(addrs)
            if a == 6 and r.random() < 0.9:
                a = 2
        d = rand_word(r)
        if a in (4, 5) and r.random() < 0.5:
            d = r.choice([0, 1, 2, 510, 511, 512, 513, 1023, 1024, M64, 0x100000005])
        if r.random() < 0.02:
            await b.step(rd=1, wr=1, addr=a, data=d)       # R-4
        elif a == 1 or (a not in (0, 4, 5, 6) and r.random() < 0.7) or r.random() < 0.3:
            await b.step(rd=1, addr=a)
        else:
            await b.step(wr=1, addr=a, data=d)
    await b.drain()
    dut._log.info(f"reads {b.reads}, answered {b.answers}")
