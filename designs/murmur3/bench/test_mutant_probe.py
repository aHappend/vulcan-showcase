"""Builder's probe of [engine job]'s survivors (an experiment, proves nothing).

Each test drives one sequence that, by the Builder's analysis, tells a survivor from the design.
Run on rtl/ (all must pass) and on bench/mut/m<id>.sv (the named one must fail).
"""
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

TOP = "murmur3"


async def edge(dut, n=1):
    for _ in range(n):
        await RisingEdge(dut.clk)


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    await edge(dut, 8)
    dut.rst_n.value = 1


async def write(dut, a, d):
    dut.reg_write.value = 1
    dut.reg_addr.value = a
    dut.reg_wdata.value = d
    await RisingEdge(dut.clk)
    dut.reg_write.value = 0


async def read(dut, a):
    dut.reg_read.value = 1
    dut.reg_addr.value = a
    await RisingEdge(dut.clk)
    dut.reg_read.value = 0
    await ReadOnly()
    assert int(dut.reg_rvalid.value) == 1
    v = int(dut.reg_rdata.value)
    await RisingEdge(dut.clk)
    return v


async def wait_done(dut):
    for _ in range(200):
        if (await read(dut, 2)) & 2:
            return
    assert False, "no DONE"


async def check_idle_after_reset(dut, what):
    await edge(dut, 30)
    cnt = await read(dut, 6)
    st = await read(dut, 2)
    assert cnt == 0 and st == 0, f"{what}: after reset COUNT={cnt} STATUS={st:#x}, want 0/0"


@cocotb.test()
async def probe_m8_second_reset_after_short_segment(dut):
    """mutant 8: a second reset after a segment of LEN 1..4 makes a completion out of nothing."""
    await setup(dut)
    await write(dut, 4, 3)
    await write(dut, 0x200, 0x112233)
    await write(dut, 1, 1)
    await wait_done(dut)
    dut.rst_n.value = 0
    await edge(dut, 8)
    dut.rst_n.value = 1
    await check_idle_after_reset(dut, "m8")


@cocotb.test()
async def probe_m105_short_reset_in_block_pipeline(dut):
    """mutant 105: a 1-cycle reset while the block is in the k pipeline; the block completes anyway."""
    await setup(dut)
    await write(dut, 4, 4)
    await write(dut, 0x200, 0x11223344)
    await write(dut, 1, 1)          # accepted at this edge (E0)
    await edge(dut, 2)              # E2
    dut.rst_n.value = 0             # sampled at E3
    await edge(dut, 1)
    dut.rst_n.value = 1
    await check_idle_after_reset(dut, "m105")


@cocotb.test()
async def probe_m123_short_reset_in_fmix(dut):
    """mutant 123: a 1-cycle reset while LEN=0's fmix is in flight; it completes anyway."""
    await setup(dut)
    await write(dut, 4, 0)
    await write(dut, 1, 1)          # E0: go_fmix
    await edge(dut, 2)
    dut.rst_n.value = 0             # sampled at E3
    await edge(dut, 1)
    dut.rst_n.value = 1
    await check_idle_after_reset(dut, "m123")


@cocotb.test()
async def probe_m33_no_rvalid_without_read(dut):
    """mutant 33: reg_rvalid high during reset and in the first cycle after release, with no read."""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    seen = []
    for i in range(12):
        await RisingEdge(dut.clk)
        if i == 7:
            dut.rst_n.value = 1
        await ReadOnly()
        seen.append(int(dut.reg_rvalid.value))
    assert not any(seen), f"rvalid without a read: {seen}"


@cocotb.test()
async def probe_m66_read_during_reset(dut):
    """mutant 66 (outside the bus protocol): a read issued while rst_n is low gets an rvalid."""
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    dut.reg_read.value = 1
    seen = []
    for _ in range(6):
        await RisingEdge(dut.clk)
        await ReadOnly()
        seen.append(int(dut.reg_rvalid.value))
    assert not any(seen), f"rvalid during reset: {seen}"
