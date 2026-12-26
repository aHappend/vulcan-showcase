"""BCD_ERR：BCD 转二进制时某位 0xA..0xF 或数值 > 4294967295，ERR=1 且 RESULT=0。

- 每一位（10 位）的每个非法值（0xA..0xF），其余位取 0 和取 9 各一次：120 个（spec 第 8 节）；
- 上溢附近的值（两侧：合法一侧 ERR=0，上溢一侧 ERR=1），以及 9999999999；
- 2,400 个随机非法输入，第 7 节三类各 800：a 只有非法位、b 纯上溢、c 两者都有；
- 每个出错的转换后面紧跟一次 BIN2BCD，检查 ERR 在下一次启动时清 0（合同检查注记）；
  ERR_COUNT 每 64 个用例核对一次。
只有 test_bcd_err 写 METRICS["random_cases"]（只计随机非法输入）。
"""

import random

import cocotb

from bcd_ref import R_BCD_IN, R_BIN_IN, bcd_to_bin, encode_bcd, bin_to_bcd
from bcd_cases import (digit_illegal_cases, overflow_values, legal_near_overflow,
                       rand_illegal_bcd, rand_bin, high_junk)
from bcd_bus import Bus, convert, check_counters

TOP = "bcd_conv"
METRICS = {}

N_PER_CLASS = 800
SEED = 0xB2B0_0003


async def err_then_clear(bus, rng, d, desc):
    """一次 BCD 转二进制（期望 ERR=1、RESULT=0），紧跟一次 BIN2BCD（期望 ERR=0）。"""
    v, e = bcd_to_bin(d)
    assert e == 1 and v == 0, f"reference: {desc} should be an error"
    hi = high_junk(rng, 1) if rng.random() < 0.5 else 0
    await convert(bus, R_BCD_IN, d | hi,
                  lambda: f"BCD_ERR {desc}: BCD {d:#012x} (write {d | hi:#018x}), want ERR=1 RESULT=0")
    assert bus.m.err == 1
    x = rand_bin(rng)
    await convert(bus, R_BIN_IN, x,
                  lambda: f"BCD_ERR {desc}: BIN2BCD x={x} right after the error, want ERR=0 BCD {bin_to_bcd(x):#012x}")


@cocotb.test()
async def test_bcd_err(dut):
    bus = Bus(dut)
    await bus.start()
    rng = random.Random(SEED)

    n_case = 0
    # 1) 每一位的每个非法值
    for pos, val, rest, d in digit_illegal_cases():
        await err_then_clear(bus, rng, d, f"digit {pos} = {val:#x}, other digits {rest}")
        n_case += 1
        if n_case % 64 == 0:
            await check_counters(bus, f"BCD_ERR after {n_case} cases: counters")
    await check_counters(bus, "BCD_ERR after digit cases: counters")

    # 2) 上溢附近：合法一侧（ERR=0）和上溢一侧（ERR=1）交替
    for v in legal_near_overflow():
        d = encode_bcd(v)
        await convert(bus, R_BCD_IN, d, lambda v=v, d=d: f"BCD_ERR near-overflow legal {v} (BCD {d:#012x}), "
                                                         f"want ERR=0 binary {v:#x}")
    for v in overflow_values():
        await err_then_clear(bus, rng, encode_bcd(v), f"overflow value {v}")
        n_case += 1
    await check_counters(bus, "BCD_ERR after overflow cases: counters")

    # 3) 随机非法输入，三类交错
    n_rand = 0
    classes = ['a', 'b', 'c'] * N_PER_CLASS
    rng.shuffle(classes)
    counts = {'a': 0, 'b': 0, 'c': 0}
    for i, cls in enumerate(classes):
        d = rand_illegal_bcd(rng, cls)
        await err_then_clear(bus, rng, d, f"random #{i} class {cls}")
        counts[cls] += 1
        n_rand += 1
        if i % 64 == 63:
            await check_counters(bus, f"BCD_ERR after random #{i}: counters")
    await check_counters(bus, "BCD_ERR end: counters")

    assert bus.m.err_count == n_case + n_rand
    dut._log.info(f"BCD_ERR: {n_case} directed + {n_rand} random illegal {counts}, "
                  f"{bus.reads_checked} reads checked")
    METRICS["random_cases"] = n_rand
