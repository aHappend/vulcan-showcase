# Builder 台架：直接驱动 shifter32_core，每拍一组新输入，按 spec §6 时序核对。不证明任何要求。
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, FallingEdge
from test_bench_top import ref

TOP = "shifter32_core"


@cocotb.test()
async def bench_core_exhaustive_ops(dut):
    random.seed(2)
    cocotb.start_soon(Clock(dut.clk, 4, unit="ns").start())
    E = [0, 0xFFFFFFFF, 0x80000000, 0x7FFFFFFF, 1, 0x55555555, 0x11223344, 0xAABBCCDD]
    stim = []
    for op in range(8):
        for s in range(32):
            for a in E:
                for b in (E[:2] + [random.getrandbits(32)]):
                    stim.append((op, a, b, s))
    for _ in range(20000):
        stim.append((random.randrange(8), random.getrandbits(32), random.getrandbits(32), random.randrange(32)))
    random.shuffle(stim)
    hist = []
    errors = 0
    for i, (op, a, b, s) in enumerate(stim + [(0, 0, 0, 0)] * 3):
        await FallingEdge(dut.clk)
        dut.a.value = a
        dut.b.value = b
        dut.shamt.value = s
        dut.op.value = op
        await RisingEdge(dut.clk)   # 沿 k 采样这一组
        hist.append(ref(op, a, b, s))
        await ReadOnly()
        if i >= 1:
            exp = hist[i - 1]       # 沿 k-1 采样的那一组，在沿 k 后出现
            got = int(dut.result.value)
            if got != exp:
                errors += 1
                if errors < 10:
                    dut._log.error(f"i={i} {stim[i-1]} got {got:#x} exp {exp:#x}")
    assert errors == 0
    assert ref(5, 0x11223344, 0xAABBCCDD, 8) == 0x44AABBCC
