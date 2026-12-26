"""MULTI_HIT：随机写表，故意构造多项命中（命中数 ≥ 2）的查找 ≥ 2,000 次，每次 RESULT 与参考模型一致。

表项的键取自少数几个“族”的基键，掩码多为前缀掩码，所以各项互相重叠；查找键由若干相容项拼出（cam_model.OpStream.key_multi），
命中数从 2 到 16 都有。每项的值独立随机，取错项号时值也会不同。METRICS：multi_hit_lookups（命中数 ≥ 2、RESULT 已核对的查找次数）。
"""
import random
from collections import Counter

import cocotb

import cam_model as cm
from cam_bench import Bus

TOP = "cam16"
METRICS = {}

TARGET = 2600


@cocotb.test()
async def test_multi_hit(dut):
    rng = random.Random(0x3A17)
    bus = Bus(dut)
    await bus.start()
    st = cm.OpStream(rng, p_lookup=0.6, p_inv=0.3, w_multi=0.85, w_miss=0.05, w_hit=0.05, p_wild=0.02, nbases=3)
    multi = 0
    counts = Counter()
    first_idx = Counter()
    n = 0
    while multi < TARGET:
        assert n < 40000, f"stimulus made only {multi} multi-hit lookups in {n} ops"
        op = st.next()
        if op["kind"] == "lk":
            bus.ctx = f"op {n} lookup key {op['key']:#010x} (expected {op['hits']} hits, class {op['cls']})"
            if op["hits"] >= 2:
                multi += 1
                counts[op["hits"]] += 1
                first_idx[(st.m.result >> 32) & 0xF] += 1
        else:
            bus.ctx = f"op {n} {op['kind']} entry {op['entry']}"
        await bus.run_op(op, rng, counters=(n % 4 == 0))
        n += 1
    await bus.read_counters()
    await bus.drain()
    assert bus.reads_checked == bus.reads_issued
    dut._log.info(f"{n} ops, multi-hit lookups {multi}; hit-count histogram {dict(sorted(counts.items()))}; "
                  f"lowest hit index histogram {dict(sorted(first_idx.items()))}; cycles {bus.cyc}")
    # 覆盖自查：不同的命中数和最小项号都出现过
    assert len(counts) >= 5, f"multi-hit lookups covered only hit counts {sorted(counts)}"
    assert len(first_idx) >= 12, f"multi-hit lookups covered only lowest indexes {sorted(first_idx)}"
    METRICS["multi_hit_lookups"] = multi
