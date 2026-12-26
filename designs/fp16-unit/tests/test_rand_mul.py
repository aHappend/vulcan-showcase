"""RAND_MUL：1,000,000 次乘法，spec §7 的分布，种子 0x647EC203，经寄存器总线在顶层逐位比对。"""

import cocotb

from fp16_ref import MUL
from fp16_rand import run_random

TOP = "fp16_unit"
METRICS = {}


@cocotb.test()
async def test_rand_mul(dut):
    await run_random(dut, MUL, 0x647EC203, METRICS)
