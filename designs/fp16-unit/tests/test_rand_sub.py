"""RAND_SUB：1,000,000 次减法，spec §7 的分布，种子 0x647EC202，经寄存器总线在顶层逐位比对。"""

import cocotb

from fp16_ref import SUB
from fp16_rand import run_random

TOP = "fp16_unit"
METRICS = {}


@cocotb.test()
async def test_rand_sub(dut):
    await run_random(dut, SUB, 0x647EC202, METRICS)
