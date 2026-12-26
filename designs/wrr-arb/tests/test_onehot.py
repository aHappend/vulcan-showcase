"""ONEHOT：在 FUNC 和 CORNER 用的同一批激励（wrr_model.func_cases() 与 corner_cases()，固定种子，
与 test_func / test_corner 逐字节相同）的每一拍上，检查读回的授权：最多一位为 1；授权路这拍有请求且权重非 0；
只要有有效请求就有授权。这里不和参考模型比，只查这三条性质。"""
import cocotb

import wrr_bench as B
import wrr_model as M

METRICS = {}


@cocotb.test()
async def test_onehot(dut):
    cases = M.func_cases() + M.corner_cases()
    bus = await B.start(dut)
    beats = 0
    func_beats = 0
    for c in cases:
        r = await B.run_case(bus, c)
        n = B.onehot_check(c, r.grants)
        beats += n
        if c.name.startswith("func_"):
            func_beats += n
    assert func_beats >= 1_000_000, f"bench: only {func_beats} FUNC beats"
    METRICS["onehot_beats_checked"] = beats
    dut._log.info(f"ONEHOT: {len(cases)} runs, {beats} beats checked ({func_beats} of FUNC, {beats - func_beats} of CORNER)")
