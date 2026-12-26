"""CORNER：合同列出的定向情况（wrr_model.corner_cases()）的授权与参考模型逐拍相同，
用户确认的例子另外和逐字写下的授权序列比对。"""
import cocotb

import wrr_bench as B
import wrr_model as M

METRICS = {}

REQUIRED_KINDS = {"user", "allreq", "single", "zero", "w1", "w15", "mixed", "holder_stop", "idle",
                  "len1", "len1024", "len4096"}


@cocotb.test()
async def test_corner(dut):
    cases = M.corner_cases()
    kinds = {c.kind for c in cases}
    assert REQUIRED_KINDS <= kinds, f"bench: corner kinds missing {REQUIRED_KINDS - kinds}"
    assert {f"single_{i}" for i in range(8)} <= {c.name for c in cases}, "bench: a single-path case is missing"
    dut._log.info(f"CORNER stimulus: {M.describe(cases)}")
    bus = await B.start(dut)
    beats = 0
    for c in cases:
        want = M.arbitrate(c.weights, c.reqs)
        if c.literal is not None:
            assert want == c.literal, f"bench: model gives {want} for {c.name}, user confirmed {c.literal}"
        r = await B.run_case(bus, c)
        if c.literal is not None:
            assert r.grants == c.literal, (
                f"case {c.name} (user's example, weights {c.weights}, req {[hex(x) for x in c.reqs]}): "
                f"grants {[hex(x) for x in r.grants]}, user confirmed {[hex(x) for x in c.literal]}")
        if c.kind == "zero":
            assert all(g == 0 for g in r.grants), f"case {c.name}: all weights 0 but a grant was read: {[hex(g) for g in r.grants if g][:8]}"
        beats += B.check_run(c, r, want)
        dut._log.info(f"CORNER {c.name} ({c.kind}, LEN={len(c.reqs)}, weights={c.weights}): pass")
    METRICS["corner_beats_checked"] = beats
    dut._log.info(f"CORNER: {len(cases)} cases, {beats} beats matched the model")
