"""门级功耗的工作负载（ASIC_POWER 的报告项；测试名不对应任何需求）。

复位后约 1 万次随机运算，每次写 OP_A、OP_B、OPCODE 后读 RESULT 并与参考模型比对。只经端口，
所以既能在 RTL 上跑，也能在 asic_flow 的门级网表（顶层同为 alu32）上跑。时钟周期读自
spec/workload_clock.json（{"period_ns": <交付周期>}），用 ps 为单位以支持小数周期。
"""
import json
import os
import random

import cocotb

from alu_bus import Bus
from alu_ref import DEFINED_OPS, OP_A, OP_B, OPCODE, RESULT, rand_operands

TOP = "alu32"
READS = ["spec/workload_clock.json"]
METRICS = {}
WORKLOAD_OPS = 10000


def clock_period_ps():
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(here, "..", "spec", "workload_clock.json"), "../spec/workload_clock.json"):
        if os.path.exists(path):
            with open(path) as f:
                period_ns = float(json.load(f)["period_ns"])
            break
    else:
        raise AssertionError("找不到 spec/workload_clock.json")
    ps = int(round(period_ns * 1000))
    ps += ps % 2                       # 偶数 ps：高低各半
    assert ps >= 1000, f"workload_clock.json 的周期 {period_ns} ns 不合理"
    return ps


@cocotb.test()
async def test_workload_power(dut):
    period_ps = clock_period_ps()
    bus = Bus(dut, period_ps=period_ps)
    bus.phase = "WORKLOAD"
    await bus.begin(pre_cycles=2, reset_edges=4)
    rng = random.Random(0x90E4)
    for _ in range(WORKLOAD_OPS):
        a, b = rand_operands(rng)
        await bus.write(OP_A, a)
        await bus.write(OP_B, b)
        await bus.write(OPCODE, DEFINED_OPS[rng.randrange(10)])
        await bus.read(RESULT)
    await bus.drain()
    METRICS["ops"] = bus.compared_result
    assert bus.compared_result == WORKLOAD_OPS, f"比对 {bus.compared_result} 次，应为 {WORKLOAD_OPS}"
    dut._log.info(f"WORKLOAD：时钟 {period_ps} ps，比对 {bus.compared_result} 次运算，{bus.edge} 个时钟沿")
