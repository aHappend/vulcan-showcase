"""ENERGY 的负载（spec §6）：复位，写一次密钥，然后同一密钥连续加密 N 块随机明文，访问按“总线允许的最快节奏”：
沿 a 写 PT0，沿 a+1 写 PT1，从沿 a+2 起每拍读 STATUS 直到某次读的应答显示 DONE=1，下一拍起连读 CT0、CT1，
再下一拍就是下一块的 PT0 写（不插空闲拍；多发出的 STATUS 读的应答丢弃不用）。每块密文都与 cryptography
逐位比对，METRICS["blocks"] 只记比对通过的块数。

只通过端口驱动和观察：Lead 会用 simulate 的 netlist 参数在布线后的门级网表上单独跑这个测试（waves="saif"），
再用 mcp__vulcan__asic_power(test="test_energy") 得到 energy_per_blocks_j。时钟周期是下面的常量，
须等于那次 asic_flow 的约束周期（第 1 版 10 ns）。
"""
import random

import cocotb

from aes_bench import Bus, Stream, write_key

TOP = "aes128_enc"
CLOCK_PERIOD_NS = 10      # = sky130 能耗运行（asic_flow）的约束周期；改周期时只改这里
N_BLOCKS = 500            # spec §6：N ≥ 200
METRICS = {}


@cocotb.test()
async def test_energy(dut):
    bus = Bus(dut, CLOCK_PERIOD_NS)
    await bus.start()
    e0 = bus.e
    key = random.getrandbits(128)
    await write_key(bus, key)
    s = Stream(bus, "ENERGY")
    for _ in range(N_BLOCKS):
        await s.block(random.getrandbits(128), key_eff=key)
    checked = await s.finish()
    assert checked == N_BLOCKS, f"ENERGY：只比对了 {checked} 块，应为 {N_BLOCKS}"
    METRICS["blocks"] = checked
    cycles = bus.e
    print(f"ENERGY：时钟 {CLOCK_PERIOD_NS} ns，{checked} 块逐位相同；测试共 {cycles} 拍（复位起 {cycles - e0} 拍），"
          f"约 {(cycles - e0) / checked:.2f} 拍/块；第一次读到 DONE 的读相对 PT1 写的沿：{sorted(set(s.lat))}")
