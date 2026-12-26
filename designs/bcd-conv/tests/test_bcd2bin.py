"""BCD2BIN：经 softreg 寄存器写 BCD_IN 启动 BCD 转二进制；合法输入时 RESULT 与参考模型逐位相同，ERR=0。

边界（spec 第 8 节，两个方向共用的值 + 上溢附近合法一侧）+ 20,000 个随机合法 BCD
（[0, 4294967295] 均匀取值再编码，第 7 节），约一半在 [63:40] 放非零值（应被忽略）。
只有 test_bcd2bin 写 METRICS["random_cases"]（spec 第 9 节）。
"""

import random

import cocotb

from bcd_ref import R_BCD_IN, bcd_to_bin, encode_bcd, MAX_BIN
from bcd_cases import boundary_values, legal_near_overflow, rand_legal_bcd, high_junk
from bcd_bus import Bus, convert, check_counters

TOP = "bcd_conv"
METRICS = {}

N_RANDOM = 20000
SEED = 0xB2B0_0002


@cocotb.test()
async def test_bcd2bin(dut):
    bus = Bus(dut)
    await bus.start()
    rng = random.Random(SEED)

    assert bcd_to_bin(0x4294967295) == (MAX_BIN, 0) and bcd_to_bin(0x10) == (10, 0)
    assert bcd_to_bin(0x4294967296) == (0, 1) and bcd_to_bin(0xA) == (0, 1)

    vals = sorted(set(boundary_values()) | set(legal_near_overflow()))
    n_dir = 0
    for v in vals:
        d = encode_bcd(v)
        assert bcd_to_bin(d) == (v, 0)
        for hi in (0, high_junk(rng, 1)):
            await convert(bus, R_BCD_IN, d | hi,
                          lambda v=v, d=d, hi=hi: f"BCD2BIN boundary {v} (write {d | hi:#018x}), want binary {v:#x}")
            n_dir += 1
    await check_counters(bus, "BCD2BIN after boundaries: counters")

    n_rand = 0
    for i in range(N_RANDOM):
        d = rand_legal_bcd(rng)
        v, e = bcd_to_bin(d)
        assert e == 0
        hi = high_junk(rng, 1) if rng.random() < 0.5 else 0
        await convert(bus, R_BCD_IN, d | hi,
                      lambda v=v, d=d, hi=hi, i=i: f"BCD2BIN random #{i} BCD {d:#012x} (write {d | hi:#018x}), "
                                                   f"want binary {v} = {v:#x}")
        n_rand += 1
        if i % 256 == 255:
            await check_counters(bus, f"BCD2BIN after random #{i}: counters")
    await check_counters(bus, "BCD2BIN end: counters (ERR_COUNT must stay 0)")
    assert bus.m.err_count == 0

    dut._log.info(f"BCD2BIN: {n_dir} boundary + {n_rand} random conversions, {bus.reads_checked} reads checked")
    METRICS["random_cases"] = n_rand
