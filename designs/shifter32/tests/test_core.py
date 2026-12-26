"""CORE：移位核 shifter32_core（u_core）单独仿真（spec §6）。

每拍一组新输入，从第 3 个沿起核对：沿 k 采样的输入，其结果在沿 k+1 之后出现在 result 上（不早也不晚一拍）。
激励（种子 CORE_SEED）：
- 6 种操作 × 32 个移位量的每个组合：A 取边界值 E 的 6 个（FSR 取 E×E 的 36 对），另加 24 组随机数据；
- op=6、7 × 32 个移位量 × 8 组随机数据（结果 0）；
- 以上打乱，相邻两拍的输入不同；再接 20,000 拍 op 0..7、shamt、a、b 全随机。
"""

import random

import cocotb

from core_bench import run_stream
from shifter_ref import EDGE

TOP = "shifter32_core"
METRICS = {}
CORE_SEED = 0x5EED_C04E


@cocotb.test()
async def test_core(dut):
    rng = random.Random(CORE_SEED)
    vecs = []
    for op in range(6):
        for s in range(32):
            if op == 5:
                vecs += [(a, b, s, op) for a in EDGE for b in EDGE]
            else:
                vecs += [(a, rng.getrandbits(32), s, op) for a in EDGE]
            vecs += [(rng.getrandbits(32), rng.getrandbits(32), s, op) for _ in range(24)]
    for op in (6, 7):
        for s in range(32):
            vecs += [(rng.getrandbits(32), rng.getrandbits(32), s, op) for _ in range(8)]
    rng.shuffle(vecs)
    for i in range(1, len(vecs)):
        if vecs[i] == vecs[i - 1]:
            j = rng.randrange(len(vecs))
            vecs[i], vecs[j] = vecs[j], vecs[i]
    combos = {(v[3], v[2]) for v in vecs}
    assert len(combos) == 8 * 32, f"test bench error: {len(combos)} combos"
    vecs += [(rng.getrandbits(32), rng.getrandbits(32), rng.randrange(32), rng.randrange(8)) for _ in range(20000)]
    checked = await run_stream(dut, vecs, 10, "ns")
    METRICS["core_ops"] = checked
    dut._log.info(f"{checked} results checked, one new input set every cycle")
    assert checked == len(vecs), f"test bench error: checked {checked} of {len(vecs)}"
