"""Builder bench：pwm3_core 逐拍对比 pwm_model.Core（不证明需求）。"""

from __future__ import annotations

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

from pwm_model import Core, self_check

TOP = "pwm3_core"


class Bench:
    def __init__(self, dut):
        self.d = dut
        self.m = Core()
        self.n = 0
        self.inp = dict(en=0, estop=0, period=0, cmp=[0, 0, 0], dead=0)
        self.rst = 0
        self.stats = dict(hon=0, lon=0, bnd=0)

    async def clock(self):
        d, i = self.d, self.inp
        await FallingEdge(d.clk)
        d.rst_n.value = 0 if self.rst else 1
        d.en.value = i["en"]
        d.estop.value = i["estop"]
        d.period.value = i["period"]
        d.cmp0.value, d.cmp1.value, d.cmp2.value = i["cmp"]
        d.dead.value = i["dead"]
        await RisingEdge(d.clk)
        await ReadOnly()
        if self.rst:
            self.m.reset()
            want = self.m.outputs()
        else:
            want = self.m.step(i["en"], i["estop"], i["period"], i["cmp"], i["dead"])
        got = dict(h=int(d.pwm_h.value), l=int(d.pwm_l.value), zero=int(d.zero.value), run=int(d.run.value),
                   active=int(d.active.value), act_period=int(d.act_period.value),
                   act_cmp=int(d.act_cmp.value), act_dead=int(d.act_dead.value))
        assert got["h"] & got["l"] == 0, f"cycle {self.n}: overlap {got}"
        assert got == want, f"cycle {self.n}: got {got}, want {want}, inputs {i}, rst {self.rst}"
        self.stats["hon"] += bin(got["h"]).count("1")
        self.stats["lon"] += bin(got["l"]).count("1")
        self.stats["bnd"] += got["zero"]
        self.n += 1


def rand_cfg(rng, pmax, dmax):
    p = rng.choice([0, 1, 2, 3, rng.randint(1, pmax), rng.randint(1, pmax), pmax])
    pe = max(p, 1)

    def c():
        return rng.choice([0, pe - 1 if pe > 1 else 0, pe, pe + rng.randint(1, 5), rng.randint(0, pe),
                           rng.randint(0, pe), 0xFFFF])

    d = rng.choice([0, 1, dmax, rng.randint(0, dmax), rng.randint(0, dmax), 254, 255])
    return p, [c() & 0xFFFF, c() & 0xFFFF, c() & 0xFFFF], d


async def run_random(dut, seed, cycles, pmax, dmax, wr_rate, ctl_rate):
    self_check()
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    b = Bench(dut)
    rng = random.Random(seed)
    b.rst = 1
    for _ in range(3):
        await b.clock()
    b.rst = 0
    b.inp["en"] = 1
    for _ in range(cycles):
        x = rng.random()
        if x < wr_rate:
            p, cm, dd = rand_cfg(rng, pmax, dmax)
            which = rng.randint(0, 3)
            if which == 0:
                b.inp["period"] = p
            elif which == 1:
                b.inp["cmp"][rng.randint(0, 2)] = cm[0]
            elif which == 2:
                b.inp["dead"] = dd
            else:
                b.inp.update(period=p, cmp=cm, dead=dd)
        elif x < wr_rate + ctl_rate:
            y = rng.random()
            if y < 0.4:
                b.inp["estop"] ^= 1
            elif y < 0.8:
                b.inp["en"] ^= 1
            elif y < 0.85:
                b.rst = 1
            else:
                b.inp["en"] = 1
                b.inp["estop"] = 0
        elif b.rst and rng.random() < 0.5:
            b.rst = 0
        await b.clock()
    dut._log.info(f"cycles {b.n}, stats {b.stats}")
    assert b.stats["hon"] > cycles // 20 and b.stats["lon"] > cycles // 20 and b.stats["bnd"] > 10


@cocotb.test()
async def test_small(dut):
    await run_random(dut, 1, 150000, 12, 10, 0.03, 0.003)


@cocotb.test()
async def test_mid(dut):
    await run_random(dut, 2, 150000, 400, 255, 0.002, 0.0003)


@cocotb.test()
async def test_large(dut):
    """P 接近 65535 的若干拍（不走完周期，只看相位和比较的宽位）。"""
    await run_random(dut, 3, 100000, 65535, 255, 0.00005, 0.00002)
