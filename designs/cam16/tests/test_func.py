"""FUNC：经寄存器总线跑随机的写入、失效和查找（≥ 30,000 次，其中查找 ≥ 15,000 次），每次读回都与参考模型比较。

每次写入和失效之后写 SEL 并读回该项（ENTRY_KM、ENTRY_V）和 VALID；每次查找之后下一拍读 RESULT，再读 LOOKUP 回显；
每个操作之后读三个计数器。所有读数由 cam_bench.Bus 逐拍与 cam_model.CamRegs 比较。
METRICS：ops、lookups、ops_balanced = min(ops, 2 × lookups)。
"""
import random

import cocotb

import cam_model as cm
from cam_bench import Bus

TOP = "cam16"
METRICS = {}

N_OPS = 42000


@cocotb.test()
async def test_func(dut):
    rng = random.Random(0xF00C)
    bus = Bus(dut)
    await bus.start()
    st = cm.OpStream(rng, p_lookup=0.55, p_inv=0.4, w_multi=0.15, w_miss=0.15, w_hit=0.35)
    ops = lookups = writes = invs = multi = miss = nops = 0
    for n in range(N_OPS):
        op = st.next()
        if op["kind"] == "lk":
            lookups += 1
            multi += op["hits"] >= 2
            miss += op["hits"] == 0
            bus.ctx = f"op {n} lookup key {op['key']:#010x} (expected {op['hits']} hits)"
        elif op["kind"] == "wr":
            writes += 1
            bus.ctx = f"op {n} write entry {op['entry']} km {op['writes'][0][1]:#018x} value {op['writes'][1][1] & cm.M32:#010x}"
        else:
            invs += 1
            bus.ctx = f"op {n} invalidate entry {op['entry']}"
        ops += 1
        await bus.run_op(op, rng)
        if rng.random() < 0.02:
            # 空操作码的 CMD 写：不改表、不计数（不算操作）；之后读计数器和 VALID 确认
            code = rng.choice([cm.OP_NOP0, cm.OP_NOP3])
            i = rng.randrange(16)
            bus.ctx = f"after op {n}: CMD nop opcode {code} entry {i}"
            await bus.write(cm.CMD, cm.cmd_word(i, code, rng.getrandbits(64)))
            st.m.write(cm.CMD, cm.cmd_word(i, code))
            nops += 1
            await bus.read(cm.VALID)
            await bus.read_counters()
    await bus.drain()
    # 模型与生成器的表一致（台架模型和生成器各自独立更新）
    assert bus.m.entries == st.m.entries, "bench self-check: OpStream table and bench model diverged"
    assert (bus.m.wr, bus.m.inv, bus.m.lk) == (writes, invs, lookups), (
        f"bench self-check: model counters {(bus.m.wr, bus.m.inv, bus.m.lk)} vs ops {(writes, invs, lookups)}")
    assert bus.reads_checked == bus.reads_issued, (
        f"{bus.reads_issued} reads issued but only {bus.reads_checked} answered and checked")
    dut._log.info(f"ops {ops}: writes {writes}, invalidates {invs}, lookups {lookups} "
                  f"(multi-hit {multi}, all-miss {miss}), nop CMDs {nops}; reads checked {bus.reads_checked}; "
                  f"read latencies seen {sorted(bus.lats)}; cycles {bus.cyc}")
    METRICS["ops"] = ops
    METRICS["lookups"] = lookups
    METRICS["ops_balanced"] = min(ops, 2 * lookups)
