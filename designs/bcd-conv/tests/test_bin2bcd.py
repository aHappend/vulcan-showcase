"""BIN2BCD：经 softreg 寄存器写 BIN_IN 启动二进制转 BCD，读回 RESULT 与参考模型逐位相同，ERR=0。

边界（spec 第 8 节）+ 20,000 个 [0, 4294967295] 均匀随机数（第 7 节），约一半在 [63:32] 放非零值（应被忽略）。
只有 test_bin2bcd 写 METRICS["random_cases"]（spec 第 9 节）。
"""

import random

import cocotb

from bcd_ref import R_BIN_IN, bin_to_bcd, MAX_BIN
from bcd_cases import boundary_values, rand_bin, high_junk
from bcd_bus import Bus, convert, check_counters

TOP = "bcd_conv"
METRICS = {}

N_RANDOM = 20000
SEED = 0xB2B0_0001


@cocotb.test()
async def test_bin2bcd(dut):
    bus = Bus(dut)
    await bus.start()
    rng = random.Random(SEED)

    # 参考模型自检：已知值
    assert bin_to_bcd(0) == 0 and bin_to_bcd(9) == 0x9 and bin_to_bcd(10) == 0x10
    assert bin_to_bcd(99999) == 0x99999 and bin_to_bcd(MAX_BIN) == 0x4294967295

    n_dir = 0
    for i, x in enumerate(boundary_values()):
        for hi in (0, high_junk(rng, 0)):
            await convert(bus, R_BIN_IN, x | hi,
                          lambda x=x, hi=hi: f"BIN2BCD boundary x={x} (write {x | hi:#018x}), "
                                             f"want BCD {bin_to_bcd(x):#012x}")
            n_dir += 1
    await check_counters(bus, "BIN2BCD after boundaries: counters")

    n_rand = 0
    for i in range(N_RANDOM):
        x = rand_bin(rng)
        hi = high_junk(rng, 0) if rng.random() < 0.5 else 0
        await convert(bus, R_BIN_IN, x | hi,
                      lambda x=x, hi=hi, i=i: f"BIN2BCD random #{i} x={x} (write {x | hi:#018x}), "
                                              f"want BCD {bin_to_bcd(x):#012x}")
        n_rand += 1
        if i % 256 == 255:
            await check_counters(bus, f"BIN2BCD after random #{i}: counters")
    await check_counters(bus, "BIN2BCD end: counters")

    assert bus.m.start_count == n_dir + n_rand
    dut._log.info(f"BIN2BCD: {n_dir} boundary + {n_rand} random conversions, {bus.reads_checked} reads checked, "
                  f"read latencies seen {sorted(bus.latencies)}")
    METRICS["random_cases"] = n_rand
