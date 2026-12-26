"""ALL_MISS：随机写表，故意构造全不命中的查找 ≥ 2,000 次，每次 RESULT（整个为 0）与参考模型一致。

查找键有三类（cam_model.OpStream.key_miss）：某个有效项的匹配键在其掩码内翻转一位（逐位检验比较器）；
会命中某个已失效项旧内容的键（失效项不得参与）；随机键。表里有掩码全 0 的项时先让它失效。
每次全不命中的查找之前，前一次 RESULT 多半是命中结果，所以 RESULT 清 0 是能看出来的。
METRICS：miss_lookups（命中数为 0、RESULT 已核对的查找次数）。
"""
import random

import cocotb

import cam_model as cm
from cam_bench import Bus

TOP = "cam16"
METRICS = {}

TARGET = 2600


@cocotb.test()
async def test_all_miss(dut):
    rng = random.Random(0x1155)
    bus = Bus(dut)
    await bus.start()
    st = cm.OpStream(rng, p_lookup=0.6, p_inv=0.35, w_multi=0.1, w_miss=0.6, w_hit=0.3, p_wild=0.03)
    miss = 0
    miss_after_hit = 0
    n = 0
    while miss < TARGET:
        assert n < 40000, f"stimulus made only {miss} all-miss lookups in {n} ops"
        prev = st.m.result
        op = st.next()
        if op["kind"] == "lk":
            bus.ctx = f"op {n} lookup key {op['key']:#010x} (expected {op['hits']} hits, class {op['cls']})"
            if op["hits"] == 0:
                miss += 1
                miss_after_hit += prev != 0
        else:
            bus.ctx = f"op {n} {op['kind']} entry {op['entry']}"
        await bus.run_op(op, rng, counters=(n % 4 == 0))
        n += 1
    await bus.read_counters()
    await bus.drain()
    assert bus.reads_checked == bus.reads_issued
    dut._log.info(f"{n} ops, all-miss lookups {miss} ({miss_after_hit} right after a hit; "
                  f"{st.stale_misses} whose key matches an invalidated entry's contents); cycles {bus.cyc}")
    assert miss_after_hit >= 500, f"only {miss_after_hit} misses followed a hit result"
    assert st.stale_misses >= 100, f"only {st.stale_misses} misses had a key matching an invalidated entry"
    METRICS["miss_lookups"] = miss
