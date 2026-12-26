"""mul16s 功耗负载 test_power（POWER；spec/architecture.md §8）。

只通过顶层端口驱动和读取，可在门级网表（Verilator 两态）和 RTL 上运行。窗口就是本测试全程：
  1. 复位：rst=1、in_valid=0，共 5 个上升沿（沿 #0..#4）；
  2. 负载：rst=0，连续 2,000 个上升沿每拍 in_valid=1，a、b 全范围均匀随机（固定种子）（沿 #5..#2004）；
  3. 排空：in_valid=0，再走 L+3 = 6 个上升沿（L=3：沿 #2005..#2010）。
合计 2,011 个上升沿，时钟周期 PERIOD_NS（交付周期 5 ns）；测试一开始就起时钟，最后一个上升沿之后半个周期
（读完它之后的输出）即结束：窗口 2.5 + 2010*5 + 2.5 = 10,055 ns，2,011 个上升沿，正好 200 MHz。
每个结果与 Python 参考模型逐个比较，任何不一致都使测试失败；
METRICS["mults"] 是窗口内按 out_valid=1 实际数出且乘积正确的次数（预期 2,000）。
"""

import random

import cocotb

from mul16s_bench import L_SPEC, Bench, Checker

TOP = "mul16s"
METRICS = {}

SEED_POWER = 0x5EED_00F0
N_RESET = 5
N_LOAD = 2000
N_DRAIN = L_SPEC + 3


@cocotb.test()
async def test_power(dut):
    rng = random.Random(SEED_POWER)
    # 窗口里的结果最多等 N_DRAIN 拍；超过即失败（排空段要收齐全部结果）
    chk = Checker(name="power", max_wait=N_DRAIN + 1)
    bench = Bench(dut, chk)
    await bench.start()                       # 沿 #0：rst=1、in_valid=0
    for _ in range(N_RESET - 1):              # 沿 #1..#4
        await bench.cycle(1, 0, 0, 0)
    for _ in range(N_LOAD):                   # 沿 #5..#2004
        await bench.cycle(0, 1, rng.randrange(-32768, 32768), rng.randrange(-32768, 32768))
    for _ in range(N_DRAIN):                  # 沿 #2005..#2010（L=3）
        await bench.cycle(0, 0, 0, 0)
    await bench.finish_edge()                 # 读最后一个沿之后的输出，测试结束
    bench.stop()
    METRICS["mults"] = chk.results
    edges = bench.e
    dut._log.info(
        "power: %d 个上升沿，接收 %d，按 out_valid 数出且正确 %d，延迟 %s",
        edges, chk.accepted, chk.results, sorted(set(chk.latencies)),
    )
    assert edges == N_RESET + N_LOAD + N_DRAIN, f"[power] 窗口 {edges} 个上升沿，应为 {N_RESET + N_LOAD + N_DRAIN}"
    chk.assert_drained(f"排空 {N_DRAIN} 拍")
    assert chk.accepted == N_LOAD, f"[power] 接收 {chk.accepted}，应为 {N_LOAD}"
    assert chk.results == N_LOAD, (
        f"[power] 窗口内按 out_valid 数出且正确的乘法 {chk.results} 次，应为 {N_LOAD}"
    )
