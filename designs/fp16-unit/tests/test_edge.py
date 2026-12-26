"""EDGE：30 个边界值的 900 个有序对 × ADD/SUB/MUL（2,700 次）+ 16 条定向用例，经寄存器总线在顶层 fp16_unit 上，
RESULT 整字（结果、四个标志、操作码和操作数回显）与参考模型逐位相同。"""

import cocotb

from fp16_ref import (edge_triples, DIRECTED, check_directed, crosscheck, OPNAME)
from fp16_bus import start_and_reset, FastOps, expected_words

TOP = "fp16_unit"
METRICS = {}


@cocotb.test()
async def test_edge(dut):
    # 参考模型自检：16 条定向用例的期望（合同写明的）两条实现都给出；2,700 个边界结果整数实现与有理数实现一致
    # （numpy float16 的结果位核对不在 cocotb 进程里做：tests/check_ref.py 经 compute 对全部激励做）
    nd = check_directed()
    edges = edge_triples()
    _, nf = crosscheck(edges, 1, with_numpy=False)
    _, nf2 = crosscheck([t[:3] for t in DIRECTED], 1, with_numpy=False)
    distinct = len(set(edges))
    assert distinct == 2700, f"边界三元组只有 {distinct} 个不同的，应为 2,700"
    dut._log.info(f"参考模型自检：定向 {nd} 条与合同一致；整数与有理数实现核对 {nf + nf2} 次一致")

    ops = edges + [t[:3] for t in DIRECTED]
    want = expected_words(ops)
    # 定向用例的期望字就是合同写的（结果、标志）
    for k, (op, a, b, r, f) in enumerate(DIRECTED):
        w = want[2700 + k]
        assert (w & 0xFFFF, (w >> 16) & 0xF) == (r, f), f"定向用例 {k + 1} 的期望字与合同不符：{w:#x}"

    await start_and_reset(dut)
    fo = FastOps(dut)
    n_edge = await fo.run(edges, want[:2700], "EDGE 边界")
    n_dir = await fo.run([t[:3] for t in DIRECTED], want[2700:], "EDGE 定向")
    METRICS["ops"] = n_edge + n_dir
    per_op = {OPNAME[o]: sum(1 for t in edges if t[0] == o) for o in (1, 2, 3)}
    dut._log.info(f"EDGE：不同边界三元组 {distinct} 个（{per_op}），比对通过 {n_edge} 次；"
                  f"定向用例 {n_dir} 条全部通过；合计 ops={n_edge + n_dir}；额外轮询 {fo.polls_extra} 次")
