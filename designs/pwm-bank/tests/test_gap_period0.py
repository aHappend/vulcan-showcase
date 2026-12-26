"""合同缺口的补充检查（不对应任何需求，不进 mutate）：PERIOD=0 时计数器跨过 2^31 之后继续往上数。

一次约 2^31 + 30 万拍的仿真（长等待用一个 Timer 跳过，模型闭式推进），只读终值比对。
开头先做一个短运行并读回非零计数，让 null 设计在几千拍内就失败。
"""
import cocotb

from pwm_bench import new_bench
from pwm_model import NCH, ENABLE, ch_reg, OFF_PERIOD, OFF_DUTY, OFF_COUNT, OFF_HIGH, OFF_WRAPS, M32

TOP = "pwm_bank"


@cocotb.test()
async def test_gap_period0_past_2e31(dut):
    b = await new_bench(dut)
    P = [0, 0, 0x80000001, 0, 0xFFFFFFFF, 1, 0, 0]
    D = [0x90000000, 0x80000000, 0xFFFFFFFF, 0, 0x80000005, 1, 0xFFFFFFFF, 5]
    en = 0x7F  # 通道 7 未使能
    b.ctx = "gap: setup"
    await b.config(P, D, en)

    # 短运行：null 设计在这里失败
    b.ctx = "gap: short run N=1000"
    await b.write(ch_reg(0, OFF_PERIOD), 0)
    await b.run(1000)
    await b.wait_done()
    await b.check_counts()

    # 长运行：让通道 0 的 COUNT 停在 0x7FFFFFFE
    n1 = 0x7FFFFFFE - 1000
    b.ctx = f"gap: long run N={n1:#x}"
    await b.run(n1)
    await b.wait_done()
    await b.check_counts()
    b.m.at(b.e)
    assert b.m.C[0] == 0x7FFFFFFE

    # 逐拍跨过 2^31（通道 2 的 PERIOD−1 = 0x80000000，在这里回 0）
    for k in range(4):
        b.ctx = f"gap: N=1 step {k} across 2^31"
        await b.run(1)
        await b.wait_done()
        await b.check_counts()

    b.ctx = "gap: N=300000 past 2^31"
    await b.run(300000)
    await b.wait_done()
    await b.check_counts()
    b.m.at(b.e)
    total = 1000 + n1 + 4 + 300000
    assert b.m.C[0] == total and b.m.C[0] > 0x80000000 and b.m.R[0] == 0
    assert b.m.H[1] == 0x80000000 and b.m.H[5] == total and b.m.R[5] == total
    assert b.m.R[2] == 1 and b.m.C[2] == total - 0x80000001
    assert all(v <= M32 for v in b.m.C + b.m.H + b.m.R)
    assert (b.m.C[7], b.m.H[7], b.m.R[7]) == (0, 0, 0)
    # 0..NCH 全读一遍：PERIOD、DUTY 也不变
    await b.check_all()
