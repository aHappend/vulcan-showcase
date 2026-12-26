"""Builder's bench helpers: clock, reset, edge counting and the softreg bus (drive on the falling edge, sample after
the rising edge with ReadOnly, as spec/architecture.md section 4.2 counts edges)."""

from __future__ import annotations

import math

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time


def ref(p: int) -> tuple[int, int]:
    t = 2.0 * math.pi * p / 65536.0
    return math.floor(32767.0 * math.sin(t) + 0.5), math.floor(32767.0 * math.cos(t) + 0.5)


def s16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


class Edges:
    """The number of the last rising edge (10 ns clock): from the simulation time, no coroutine race."""

    def __init__(self, clk):
        self.clk = clk

    @property
    def n(self) -> int:
        return int(get_sim_time(unit="ns")) // 10


async def start_clock(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())


class Bus:
    def __init__(self, dut, edges: Edges):
        self.dut = dut
        self.e = edges
        dut.reg_read.value = 0
        dut.reg_write.value = 0
        dut.reg_addr.value = 0
        dut.reg_wdata.value = 0

    async def reset(self, cycles: int = 5) -> int:
        """Hold rst_n low, release; return R (first edge sampling rst_n = 1); return after edge R+3."""
        d = self.dut
        await FallingEdge(d.clk)
        d.rst_n.value = 0
        for _ in range(cycles):
            await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.rst_n.value = 1
        await RisingEdge(d.clk)
        r = self.e.n
        for _ in range(3):
            await RisingEdge(d.clk)
        return r

    async def idle(self, n: int):
        for _ in range(n):
            await RisingEdge(self.dut.clk)

    async def write(self, addr: int, data: int, now: bool = False) -> int:
        """Return the edge the write was sampled at; returns at the falling edge after it (now=True on the next
        call drives at that falling edge: sampled at the next edge)."""
        d = self.dut
        if not now:
            await FallingEdge(d.clk)
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        await RisingEdge(d.clk)
        e = self.e.n
        await FallingEdge(d.clk)
        d.reg_write.value = 0
        return e

    async def read(self, addr: int, max_k: int = 40, now: bool = False) -> tuple[int, int, int]:
        """Return (data, k, E): sampled at E, rvalid seen after E+k. Checks rvalid is one clock wide."""
        d = self.dut
        if not now:
            await FallingEdge(d.clk)
        d.reg_read.value = 1
        d.reg_addr.value = addr
        await RisingEdge(d.clk)
        e = self.e.n
        k = 0
        while True:
            await ReadOnly()
            if int(d.reg_rvalid.value):
                data = int(d.reg_rdata.value)
                break
            await FallingEdge(d.clk)
            d.reg_read.value = 0
            k += 1
            assert k <= max_k, f"read of {addr} at edge {e}: no rvalid within {max_k}"
            await RisingEdge(d.clk)
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        await RisingEdge(d.clk)
        await ReadOnly()
        assert not int(d.reg_rvalid.value), f"read of {addr}: rvalid longer than one clock"
        return data, k, e
