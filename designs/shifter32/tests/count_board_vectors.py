"""compute 程序：复算并计数 tests/board_vectors.json（spec §8，合同 BOARD_RANDOM、BOARD_EDGE）。

用法（compute 的 argv）：python3 tests/count_board_vectors.py tests/board_vectors.json {results}
不写 {job}/vectors.json：向量就是 tests/ 里的静态文件。

做的事：
1. 用 gen_board_vectors.build() 重生成，与给定文件逐字节对照（regenerated_identical）。
2. 逐组按实际写入的值（寄存器模型：OP_A/OP_B 取低 32 位，SHAMT 低 5 位，OPCODE 低 3 位）用参考模型复算
   每个读的期望，与文件里的期望对照（expectation_mismatches，必须为 0）。
3. 每组按实际写入的值分类：A ∈ E（FSR 还要 B ∈ E）为边界组，其余为随机组；按 (OPCODE, s) 统计各组合
   不同数据的组数（非 FSR 按不同的 A，FSR 按不同的 (A, B)），报最小值。
4. 按 runs 遍循环核对每组至少有一个读能在“什么都不做”的板子上失败（期望不为 0 且不等于上一次读同一索引的期望）。
"""

import json
import sys

from gen_board_vectors import build
from shifter_ref import EDGE, MASK32, OPS, shift

A, B, SHAMT, OPC, RESULT, ID = 0, 1, 2, 3, 4, 7


def num(x):
    return int(x, 0) if isinstance(x, str) else int(x)


def main():
    vec_path, results_path = sys.argv[1], sys.argv[2]
    with open(vec_path, "rb") as f:
        raw = f.read()
    regenerated_identical = 1 if build() == raw else 0
    doc = json.loads(raw)
    runs = doc.get("runs", 3)
    groups = doc["groups"]

    edge = set(EDGE)
    rnd = {(op, s): set() for op in range(6) for s in range(32)}
    bnd = {(op, s): set() for op in range(6) for s in range(32)}
    fsr_pairs = {s: set() for s in range(32)}
    mismatches = 0
    tag_mismatches = 0
    other_ops = 0
    extra_reads = 0
    reads_total = 0
    writes_total = 0
    regs = {A: 0, B: 0, SHAMT: 0, OPC: 0}
    snap = []  # 每组的读期望，供循环核对
    first_bad = None
    for g in groups:
        for idx, v in g["writes"]:
            idx, v = num(idx), num(v)
            writes_total += 1
            if idx == A:
                regs[A] = v & MASK32
            elif idx == B:
                regs[B] = v & MASK32
            elif idx == SHAMT:
                regs[SHAMT] = v & 0x1F
            elif idx == OPC:
                regs[OPC] = v & 0x7
        op, s, a, b = regs[OPC], regs[SHAMT], regs[A], regs[B]
        model = {A: a, B: b, SHAMT: s, OPC: op, RESULT: shift(op, a, b, s), ID: 0x53483332}
        reads = []
        for r in g["reads"]:
            idx, v = num(r[0]), num(r[1])
            reads_total += 1
            want = model.get(idx, 0)
            if want != v:
                mismatches += 1
                if first_bad is None:
                    first_bad = f"{g['id']}: read {idx} expects 0x{v:x}, the reference model gives 0x{want:x}"
            reads.append((idx, v))
        if len(g["reads"]) > 1:
            extra_reads += 1
        snap.append((g["id"], reads))
        if op > 5:
            other_ops += 1
            continue
        is_b = a in edge and (op != 5 or b in edge)
        tag = "e" if "_e" in g["id"] else "r"
        if (tag == "e") != is_b or not g["id"].startswith(f"BOARD_{OPS[op]}_s{s:02d}_"):
            tag_mismatches += 1
        key = (a, b) if op == 5 else a
        (bnd if is_b else rnd)[(op, s)].add(key)
        if op == 5 and is_b:
            fsr_pairs[s].add((a, b))

    # 循环核对可失败
    last = {}
    cannot_fail = 0
    for run in range(runs):
        for gid, reads in snap:
            ok = False
            for idx, v in reads:
                if v != 0 and v != last.get(idx, 0 if idx != ID else 0x53483332):
                    ok = True
                last[idx] = v
            if not ok and run == runs - 1:
                cannot_fail += 1

    required = [(0xFFFFFFFF, 0x00000000), (0x00000000, 0xFFFFFFFF)]
    metrics = {
        "groups": len(groups),
        "writes": writes_total,
        "reads": reads_total,
        "groups_with_extra_read": extra_reads,
        "combos_with_groups": sum(1 for k in rnd if rnd[k] or bnd[k]),
        "min_random_per_combo": min(len(v) for v in rnd.values()),
        "max_random_per_combo": max(len(v) for v in rnd.values()),
        "min_boundary_per_combo": min(len(v) for v in bnd.values()),
        "min_fsr_boundary_per_shamt": min(len(bnd[(5, s)]) for s in range(32)),
        "min_boundary_non_fsr_per_combo": min(len(bnd[(op, s)]) for op in range(5) for s in range(32)),
        "fsr_required_pairs_min": min(sum(1 for p in required if p in fsr_pairs[s]) for s in range(32)),
        "expectation_mismatches": mismatches,
        "id_mismatches": tag_mismatches,
        "groups_other_opcode": other_ops,
        "groups_cannot_fail": cannot_fail,
        "regenerated_identical": regenerated_identical,
    }
    results = {
        "metrics": metrics,
        "units": {k: "groups" for k in metrics},
        "design": {
            "what": "recomputes every read expectation of the board vectors with the contract's reference model "
                    "(tests/shifter_ref.py) from the values each group actually writes, and counts per "
                    "(OPCODE, shamt) combo the distinct random and boundary data (boundary: A in E, and for FSR "
                    "also B in E; E = 0, 0xFFFFFFFF, 0x80000000, 0x7FFFFFFF, 1, 0x55555555)",
            "generator": "tests/gen_board_vectors.py, seed 20261226, regenerated and compared byte for byte",
            "first_mismatch": first_bad,
            "no_timing": "nothing is timed",
        },
    }
    for k in list(metrics):
        results["units"][k] = "count"
    with open(results_path, "w") as f:
        json.dump(results, f, indent=1)
    print(json.dumps(metrics, indent=1))
    bad = (mismatches or tag_mismatches or other_ops or cannot_fail or not regenerated_identical
           or metrics["combos_with_groups"] != 192)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
