"""FUNC：随机权重、随机请求（多档密度、含权重 0）、LEN=4096 的 256 段（1,048,576 拍），
每拍授权与参考模型（tests/wrr_model.py，spec §6）逐拍相同。激励来自 wrr_model.func_cases()，固定种子，
test_onehot 用的是同一批。"""
import cocotb

import wrr_bench as B
import wrr_model as M

METRICS = {}


@cocotb.test()
async def test_func(dut):
    cases = M.func_cases()
    dut._log.info(f"FUNC stimulus: {M.describe(cases)}")
    bus = await B.start(dut)
    beats = 0
    for i, c in enumerate(cases):
        want = M.arbitrate(c.weights, c.reqs)
        r = await B.run_case(bus, c)
        beats += B.check_run(c, r, want)
        if i % 32 == 31:
            dut._log.info(f"FUNC: {i + 1} segments, {beats} beats matched (edge {bus.edge})")
    assert beats >= 1_000_000, f"bench: only {beats} beats compared"
    METRICS["beats_checked"] = beats
    dut._log.info(f"FUNC: {len(cases)} segments, {beats} beats matched the model; reads {bus.nreads}, "
                  f"read latency {bus.lat_min}..{bus.lat_max}")
