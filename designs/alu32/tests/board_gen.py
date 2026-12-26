"""板测向量生成器（spec/architecture.md §8）：确定性地生成 tests/board_vectors.json。

一次运算一个 group：writes [[0, A], [1, B], [2, OP]]（写数据约一半带随机高位，应被忽略），reads [[3, 期望 RESULT]]；
第 1 组另读 [4, ID]。运算 = 全部边界运算（edge_ops()，一个不删、不改操作数）+ 随机运算，共 N_OPS 次。

可失败性：每组至少有一个读，期望不为 0、不为全 1、且不等于上一次读同一索引时的期望（第 1 组同时对复位状态和
上一遍结束时的状态成立）。RESULT 不满足时回读本组写入的 OP_A、OP_B 或 OPCODE 之一；都不满足就与后面的运算换序。
render() 生成后按 RUNS 遍循环重新核对（含用寄存器模型重放写序列核对每个期望值），不满足就抛异常。

用法：python3 tests/board_gen.py tests/board_vectors.json
"""
import json
import random
import sys
from collections import deque

from alu_ref import (DEFINED_OPS, ID, ID_VALUE, M64, OP_A, OP_B, OPCODE, RESET_RESULT, RESULT, RegFile,
                     edge_ops, rand_operands, result_word)

N_OPS = 100000
RUNS = 3
SEED = 0xB0A2D2026
RESET_STATE = {OP_A: 0, OP_B: 0, OPCODE: 0, RESULT: RESET_RESULT, ID: ID_VALUE}


def _bad(v):
    return v == 0 or v == M64


def _distinguishing(i, v, lasts):
    return not _bad(v) and all(last.get(i) != v for last in lasts)


def _reads_for(a, b, op, lasts):
    res = result_word(a, b, op)
    reads = [(RESULT, res)]
    if _distinguishing(RESULT, res, lasts):
        return reads
    for j, v in ((OP_A, a), (OP_B, b), (OPCODE, op)):
        if _distinguishing(j, v, lasts):
            return reads + [(j, v)]
    return None


def build_ops():
    edges = [(a, b, op) for a, b, op, _ in edge_ops()]
    rng = random.Random(SEED)
    rand = []
    while len(edges) + len(rand) < N_OPS:
        a, b = rand_operands(rng)
        rand.append((a, b, DEFINED_OPS[rng.randrange(10)]))
    ops = edges + rand
    rng.shuffle(ops)
    return ops, len(edges), len(rand), rng


def build_groups():
    ops, n_edge, n_rand, rng = build_ops()
    queue = deque(ops)
    last = dict(RESET_STATE)
    groups = []
    n_extra = 0
    while queue:
        tries = 0
        while True:
            a, b, op = queue[0]
            reads = _reads_for(a, b, op, [last])
            if reads is not None:
                queue.popleft()
                break
            queue.rotate(-1)
            tries += 1
            if tries > len(queue):
                raise RuntimeError("无法排出可失败的顺序")
        if not groups:
            reads = reads + [(ID, ID_VALUE)]
        n_extra += len(reads) - 1
        wa = a | (rng.getrandbits(32) << 32) if rng.random() < 0.5 else a
        wb = b | (rng.getrandbits(32) << 32) if rng.random() < 0.5 else b
        wo = op | (rng.getrandbits(60) << 4) if rng.random() < 0.5 else op
        groups.append({"writes": [(OP_A, wa), (OP_B, wb), (OPCODE, wo)], "reads": reads, "op": (a, b, op)})
        for i, v in reads:
            last[i] = v
    # 第 1 组也要对上一遍结束时的状态可失败
    g1 = groups[0]
    a, b, op = g1["op"]
    if not any(_distinguishing(i, v, [RESET_STATE, last]) for i, v in g1["reads"]):
        idx = {i for i, _ in g1["reads"]}
        for j, v in ((OP_A, a), (OP_B, b), (OPCODE, op)):
            if j not in idx and _distinguishing(j, v, [RESET_STATE, last]):
                g1["reads"].append((j, v))
                n_extra += 1
                break
        else:
            raise RuntimeError("第 1 组对回绕不可失败")
    return groups, n_edge, n_rand, n_extra


def verify(groups):
    """按 RUNS 遍循环核对：每组每个索引最多读一次；每组可失败；期望值与寄存器模型重放一致。"""
    last = dict(RESET_STATE)
    rf = RegFile()
    for run in range(RUNS):
        for gi, g in enumerate(groups):
            for addr, data in g["writes"]:
                rf.write(addr, data)
            idx = [i for i, _ in g["reads"]]
            assert len(idx) == len(set(idx)), f"组 {gi + 1} 重复读同一索引"
            assert any(_distinguishing(i, v, [last]) for i, v in g["reads"]), \
                f"第 {run + 1} 遍组 {gi + 1} 在 do-nothing 板上不会失败"
            for i, v in g["reads"]:
                assert rf.read(i) == v, f"组 {gi + 1} 读 {i} 的期望 {v:#x} 与模型重放 {rf.read(i):#x} 不符"
                last[i] = v


def render():
    groups, n_edge, n_rand, n_extra = build_groups()
    verify(groups)
    lines = []
    for gi, g in enumerate(groups):
        doc = {"id": f"op{gi + 1:06d}",
               "writes": [[i, f"0x{v:016x}"] for i, v in g["writes"]],
               "reads": [[i, f"0x{v:016x}"] for i, v in g["reads"]]}
        lines.append(json.dumps(doc, separators=(",", ":")))
    text = '{"runs":%d,"groups":[\n' % RUNS + ",\n".join(lines) + "\n]}\n"
    stats = {"ops": len(groups), "edge_ops": n_edge, "random_ops": n_rand, "groups": len(groups),
             "extra_reads": n_extra,
             "accesses_per_run": sum(len(g["writes"]) + len(g["reads"]) for g in groups)}
    assert stats["ops"] == n_edge + n_rand == N_OPS
    return text.encode(), stats


if __name__ == "__main__":
    data, stats = render()
    with open(sys.argv[1], "wb") as f:
        f.write(data)
    print(json.dumps(stats))
