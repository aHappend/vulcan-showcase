"""regfile32 负载功耗测试：门级网表上用 waves=saif 单独运行，给 mcp__vulcan__asic_power 的活动。

不对应任何需求 ID（spec/architecture.md 第 5 节：test_workload_power，不叫 test_power）。
复位后 3,000 拍随机读写（we 约 50%，地址、数据均匀随机），每拍与参考模型比较，
所以空设计会失败。时钟周期取 spec/workload_clock.json 的 period_ns（可为小数），以 ps 建 Clock。
只通过端口访问设计，RTL 与门级网表（同一顶层 regfile32）都能跑。
"""

import json
import random

import cocotb

from rf_model import Driver

TOP = "regfile32"
READS = ["spec/workload_clock.json"]
METRICS = {}

N_CYCLES = 3000


def period_ps():
    with open("../spec/workload_clock.json") as f:
        cfg = json.load(f)
    p_ns = float(cfg["period_ns"])
    ps = int(round(p_ns * 1000))
    assert ps > 0 and abs(ps - p_ns * 1000) < 1e-6, f"period_ns={p_ns} 不能用整数 ps 表示"
    assert ps % 2 == 0, f"period {ps} ps 不能被 2 整除（半周期要整数 ps）"
    return ps


@cocotb.test()
async def test_workload_power(dut):
    p = period_ps()
    dut._log.info(f"workload: 时钟周期 {p} ps（{1e6 / p:.3f} MHz），{N_CYCLES} 拍随机读写")
    rng = random.Random(0x90E7)
    d = Driver(dut, period_ps=p, name="workload_power")
    await d.initial_reset()
    writes = 0
    for c in range(N_CYCLES):
        we = 1 if rng.random() < 0.5 else 0
        waddr = rng.randrange(32)
        if we and waddr != 0:
            writes += 1
        await d.step(we=we, waddr=waddr, wdata=rng.getrandbits(32),
                     raddr1=rng.randrange(32), raddr2=rng.randrange(32), tag=f" 负载第 {c} 拍")
    assert d.nonzero_checks >= N_CYCLES, f"非 0 比较只有 {d.nonzero_checks} 次"
    METRICS["cycles"] = d.cycle
    METRICS["writes"] = writes
    dut._log.info(f"workload: 共 {d.cycle} 拍（含复位前后），有效写 {writes} 次，比较 {d.compares} 次")
