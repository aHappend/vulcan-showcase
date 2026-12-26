"""Builder bench：pwm3_dt 经寄存器总线逐拍对比 pwm_model.Top（不证明需求）。"""

from __future__ import annotations

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

from pwm_model import Top, self_check

TOP = "pwm3_dt"

READ_ADDRS = [0x00, 0x20, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x30, 0x31, 0x32, 0x33, 0x34, 0x35,
              0x38, 0x39, 0x3A, 0x3C, 0x3D, 0x3E, 0x40, 0x41, 0x42, 0x43]


class Bench:
    def __init__(self, dut):
        self.d = dut
        self.m = Top()
        self.n = 0
        self.rst = 0
        self.seen = dict(rv=0, wait=0, mg=set(), snap=set())

    async def clock(self, read=0, write=0, addr=0, wdata=0):
        d = self.d
        await FallingEdge(d.clk)
        d.rst_n.value = 0 if self.rst else 1
        d.reg_read.value = read
        d.reg_write.value = write
        d.reg_addr.value = addr
        d.reg_wdata.value = wdata
        await RisingEdge(d.clk)
        await ReadOnly()
        if self.rst:
            self.m.reset()
            want = (0, None)
        else:
            want = self.m.step(read, write, addr, wdata)
        rv = int(d.reg_rvalid.value)
        assert rv == want[0], f"cycle {self.n}: rvalid {rv}, want {want[0]} (addr {addr:#x} read {read})"
        if rv:
            got = int(d.reg_rdata.value)
            assert got == want[1], f"cycle {self.n}: rdata {got:#x}, want {want[1]:#x}"
            self.seen["rv"] += 1
            if 0x2000 <= got <= 0x21FF:
                self.seen["wait"] += 1
        self.seen["mg"].update(self.m.mingap)
        self.seen["snap"].update(self.m.snap_h)
        self.n += 1


@cocotb.test()
async def test_top_random(dut):
    self_check()
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    b = Bench(dut)
    rng = random.Random(7)
    b.rst = 1
    for _ in range(3):
        await b.clock()
    b.rst = 0
    # 复位值
    for a in READ_ADDRS + [0x01, 0x1FF00, 0x3FFFF, 0x2200, 0x1FFF]:
        await b.clock(read=1, addr=a)
        await b.clock()
    await b.clock(write=1, addr=0x20, wdata=1)
    for _ in range(200000):
        x = rng.random()
        if x < 0.02:
            a = rng.choice([0x21, 0x22, 0x23, 0x24, 0x25])
            if a == 0x21:
                v = rng.choice([0, 1, 2, rng.randint(1, 25), rng.randint(1, 25), rng.getrandbits(64)])
            elif a == 0x25:
                v = rng.choice([0, 1, 2, rng.randint(0, 12), 255, rng.getrandbits(64)])
            else:
                v = rng.choice([0, rng.randint(0, 26), rng.randint(0, 26), 0xFFFF, rng.getrandbits(64)])
            await b.clock(write=1, addr=a, wdata=v, read=int(rng.random() < 0.1), )
        elif x < 0.025:
            await b.clock(write=1, addr=0x26, wdata=rng.randint(0, 3) | (rng.getrandbits(62) << 2))
        elif x < 0.027:
            await b.clock(write=1, addr=0x20, wdata=rng.choice([0, 1, 1, 1, 3, 2]) | (rng.getrandbits(1) << 5))
        elif x < 0.20:
            await b.clock(read=1, addr=rng.choice(READ_ADDRS))
        elif x < 0.2003:
            await b.clock(read=1, addr=0x2000 + rng.randint(0, 0x1FF))
        elif x < 0.201:
            await b.clock(read=1, write=1, addr=rng.choice(READ_ADDRS), wdata=rng.getrandbits(64))
        elif x < 0.202:
            await b.clock(read=1, addr=rng.getrandbits(18))
        elif x < 0.20202:
            b.rst = 1
            await b.clock()
            b.rst = 0
            await b.clock(write=1, addr=0x20, wdata=1)
        else:
            await b.clock()
    dut._log.info(f"cycles {b.n}, reads answered {b.seen['rv']}, wait {b.seen['wait']}, "
                  f"mingap values {sorted(b.seen['mg'])[:20]}, snap values {len(b.seen['snap'])}")
    assert b.seen["wait"] > 5 and len(b.seen["mg"]) > 5 and len(b.seen["snap"]) > 10
