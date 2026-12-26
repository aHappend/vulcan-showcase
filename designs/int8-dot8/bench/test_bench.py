"""Builder's bench for int8_dot8: a cycle-level model of spec/architecture.md R-1..R-13
(written from the rules, not from the RTL's stages), checked at every edge against random
traffic: reads of every index at every gap, writes to A/B/CLEAR/read-only/unmapped indices,
back-to-back launch bursts, A/B alternating, CLEAR behind launches in flight, resets with
launches and a read in flight.  Proves nothing; it is the Builder's own try-out."""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

TOP = "int8_dot8"
L = 6
M64 = (1 << 64) - 1


def lanes(v):
    out = []
    for i in range(8):
        b = (v >> (8 * i)) & 0xFF
        out.append(b - 256 if b & 0x80 else b)
    return out


def dot(a, b):
    return sum(x * y for x, y in zip(lanes(a), lanes(b)))


class Model:
    """R-5..R-9 directly: a launch at t0 lands at the first read edge t >= t0 + 6; it adds to
    ACC/COUNT unless a CLEAR was accepted at an edge tc > t0 (R-9); BUSY iff t0 in [t-5, t-1]."""

    def __init__(self):
        self.reset(0)

    def reset(self, t):
        self.a = 0
        self.b = 0
        self.dot = 0
        self.acc = 0
        self.count = 0
        self.inflight = []  # [t0, dot, killed]

    def land(self, t):
        while self.inflight and self.inflight[0][0] + L <= t:
            t0, d, killed = self.inflight.pop(0)
            self.dot = d & M64
            if not killed:
                self.acc = (self.acc + d) & M64
                self.count = (self.count + 1) & 0xFFFFFFFF

    def read(self, t, idx):
        self.land(t)
        if idx == 0:
            return self.a
        if idx == 1:
            return self.b
        if idx == 2:
            return self.dot
        if idx == 3:
            return self.acc
        if idx == 4:
            return self.count
        if idx == 6:
            return int(any(t - L < e[0] < t for e in self.inflight))
        return 0

    def write(self, t, idx, val):
        self.land(t)
        if idx == 0:
            self.a = val
        elif idx == 1:
            self.b = val
            self.inflight.append([t, dot(self.a, val), False])
        elif idx == 5:
            self.acc = 0
            self.count = 0
            for e in self.inflight:
                e[2] = True


def rand_word(rng):
    r = rng.random()
    if r < 0.15:
        return rng.choice([0x8080808080808080, 0x7F7F7F7F7F7F7F7F, 0, M64])
    if r < 0.45:
        return int.from_bytes(bytes(rng.choice([0x80, 0x7F, 0x81, 0xFF, 0x00, 0x01])
                                    for _ in range(8)), "little")
    return rng.getrandbits(64)


@cocotb.test()
async def test_random_cycle_model(dut):
    rng = random.Random(12345)
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    m = Model()
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0

    # edge numbering: edge t samples what was driven at the falling edge before it
    t = 0
    pending = None  # (expect_rvalid, expect_rdata) for the edge just past
    errors = 0
    launches = reads = clears = resets = 0
    mode = "mix"
    mode_left = 0
    N = 120000
    for cyc in range(N + 20):
        await FallingEdge(dut.clk)
        # check the outputs of the edge just past
        if pending is not None:
            ev, ed = pending
            rv = int(dut.reg_rvalid.value)
            if rv != ev:
                errors += 1
                dut._log.error(f"edge {t-1}: rvalid {rv} want {ev}")
            elif ev and int(dut.reg_rdata.value) != ed:
                errors += 1
                dut._log.error(f"edge {t-1}: rdata {int(dut.reg_rdata.value):#x} want {ed:#x}")
            if errors > 20:
                assert False, "too many errors"
        # choose what edge t samples
        if mode_left == 0:
            mode = rng.choices(["mix", "burst_b", "alt_ab", "spaced"], [5, 2, 2, 2])[0]
            mode_left = rng.randint(5, 1200)
        mode_left -= 1
        rst = 1
        rd = wr = 0
        addr = 0
        wd = rng.getrandbits(64)
        if cyc < 3 or (cyc < N and rng.random() < 0.0008):
            rst = 0
        if cyc >= N:
            rd, addr = 1, rng.choice([2, 3, 4, 6])
        elif mode == "burst_b":
            wr, addr, wd = 1, 1, rand_word(rng)
            if rng.random() < 0.02:
                addr = 5
        elif mode == "alt_ab":
            wr, addr, wd = 1, (cyc & 1), rand_word(rng)
        else:
            r = rng.random()
            p_idle = 0.6 if mode == "spaced" else 0.15
            if r < p_idle:
                pass
            elif r < p_idle + 0.4:
                rd = 1
                addr = rng.choice([0, 1, 2, 3, 4, 5, 6, 2, 3, 4, 6, 7, 262143, rng.getrandbits(18)])
            else:
                wr = 1
                addr = rng.choice([0, 1, 1, 0, 1, 5, 2, 3, 4, 6, 7, 262143, rng.getrandbits(18)])
                wd = rand_word(rng)
                if mode == "spaced" and addr == 5 and rng.random() < 0.7:
                    addr = 1
        dut.rst_n.value = rst
        dut.reg_read.value = rd
        dut.reg_write.value = wr
        dut.reg_addr.value = addr
        dut.reg_wdata.value = wd
        # model edge t
        if not rst:
            m.reset(t)
            pending = (0, 0)
            resets += 1
        else:
            if rd:
                pending = (1, m.read(t, addr))
                reads += 1
            else:
                pending = (0, 0)
            if wr:
                m.write(t, addr, wd)
                launches += addr == 1
                clears += addr == 5
        t += 1
    dut._log.info(f"edges {t} reads {reads} launches {launches} clears {clears} resets {resets}")
    assert errors == 0
