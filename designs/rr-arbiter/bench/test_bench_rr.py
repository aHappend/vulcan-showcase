# Builder's bench for rr_arbiter (proves nothing; the Verifier's tests do). Own small model of spec sections 2..6.
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, Timer

TOP = "rr_arbiter"


class Model:
    def __init__(self):
        self.reset()

    def reset(self):
        self.req = 0
        self.ptr = 0
        self.grant = 0
        self.last = 0
        self.cnt = [0] * 8

    def write(self, a, d):
        if a == 0:
            self.req = d & 0xFF
        elif a == 1:
            if self.req == 0:
                self.grant = 0
            else:
                for k in range(8):
                    g = (self.ptr + k) % 8
                    if (self.req >> g) & 1:
                        break
                self.grant = 0x100 | (1 << g)
                self.last = g
                self.ptr = (g + 1) % 8
                self.cnt[g] = (self.cnt[g] + 1) & 0xFFFFFFFF
        elif a == 2:
            self.ptr = 0
            self.grant = 0
            self.last = 0
            self.cnt = [0] * 8

    def read(self, a):
        if a == 0:
            return self.req
        if a == 3:
            return self.grant
        if a == 4:
            return self.last
        if 8 <= a <= 15:
            return self.cnt[a - 8]
        return 0


@cocotb.test()
async def bench_random(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    m = Model()
    rng = random.Random(1)
    pending = []  # expected values for reads issued last edge
    addrs_r = [0, 1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 0x10000, 0x20003, 0x3FFFF]
    errors = 0
    for cyc in range(20000):
        op = rng.random()
        rd = wr = False
        if op < 0.45:
            wr = True
            a = rng.choice([0, 0, 1, 1, 1, 2, 3, 4, 8, 0x10000, 0x10001])
            d = rng.getrandbits(64)
            if a == 0 and rng.random() < 0.3:
                d = rng.choice([0, 0xFF, 1 << rng.randrange(8)])
            dut.reg_write.value = 1
            dut.reg_read.value = 0
            dut.reg_addr.value = a
            dut.reg_wdata.value = d
        elif op < 0.9:
            rd = True
            a = rng.choice(addrs_r)
            dut.reg_write.value = 0
            dut.reg_read.value = 1
            dut.reg_addr.value = a
        else:
            dut.reg_write.value = 0
            dut.reg_read.value = 0
        await RisingEdge(dut.clk)
        exp = m.read(a) if rd else None
        if wr:
            m.write(a, d)
        # The read sampled at this edge is answered in the cycle right after it (latency 1).
        await ReadOnly()
        if rd:
            if int(dut.reg_rvalid.value) != 1 or int(dut.reg_rdata.value) != exp:
                errors += 1
                if errors < 10:
                    dut._log.error(f"cyc {cyc} addr {a:#x}: rvalid {dut.reg_rvalid.value} "
                                   f"rdata {int(dut.reg_rdata.value):#x} exp {exp:#x}")
        elif int(dut.reg_rvalid.value) != 0:
            errors += 1
            dut._log.error(f"cyc {cyc}: stray rvalid")
        await Timer(1, unit="ns")
    assert errors == 0, f"{errors} mismatches"
