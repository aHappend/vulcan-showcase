"""RAND_ADD：1,000,000 次加法，spec §7 的分布，种子 0x647EC201，经寄存器总线在顶层逐位比对。"""

import cocotb

from fp16_ref import ADD
from fp16_rand import run_random

TOP = "fp16_unit"
METRICS = {}


@cocotb.test()
async def test_rand_add(dut):
    await run_random(dut, ADD, 0x647EC201, METRICS)
