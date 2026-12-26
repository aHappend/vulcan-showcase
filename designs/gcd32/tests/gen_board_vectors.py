"""生成 tests/board_vectors.json（spec 7.3）。用法：python3 tests/gen_board_vectors.py tests/board_vectors.json

每组恰好一次运算：写 A、写 B、写 CTRL=1，poll STATUS 到 (STATUS & 0x3) == 0x2（most_reads 200），
读 RESULT（期望 math.gcd）和 CYCLES（期望 spec 4.4 的 n，n <= 70）。
结果为 0 的组同时回读刚写入的 A 和 B（合同假设）。
每组都必须在三种空板上能失败，生成器逐组断言（spec 7.3）：
  1. 至少一个读的期望不为 0；2. 至少一个读的期望不为全 1；
  3. 至少一个读的期望与此前最后一次读同一索引的期望不同（第 1 遍第 1 组对复位值，每遍第 1 组对上一遍最后一组）。
RESULT、CYCLES 不满足第 3 条时加读满足它的 A 或 B；仍不满足就把这一组往后挪。
"""
import hashlib
import json
import math
import random
import sys
from collections import Counter

sys.path.insert(0, __file__.rsplit("/", 1)[0] if "/" in __file__ else ".")
from gcd_ref import (MASK32, MASK64, REG_ID, REG_A, REG_B, REG_CTRL, REG_STATUS, REG_RESULT, REG_CYCLES,
                     ID_VALUE, BOUND_CYCLES, expect, boundary_pairs, random_pair)

TOTAL = 50_000
RUNS = 3
MOST_READS = 200
RESET = {REG_ID: ID_VALUE, REG_A: 0, REG_B: 0, REG_CTRL: 0, REG_STATUS: 0, REG_RESULT: 0, REG_CYCLES: 0}


def h(v):
    return f"0x{v:x}"


def make_reads(A, B, g, n, last, first_group=False):
    """返回本组的读 [(索引, 期望)]，满足第 3 条；做不到时返回 None。"""
    reads = []
    if first_group:
        reads.append((REG_ID, ID_VALUE))
    reads += [(REG_RESULT, g), (REG_CYCLES, n)]
    if g == 0:
        reads += [(REG_A, A), (REG_B, B)]
    if not any(last.get(i) != v for i, v in reads):
        for i, v in ((REG_A, A), (REG_B, B)):
            if last.get(i) != v and (i, v) not in reads:
                reads.append((i, v))
                break
    return reads if rule_ok(reads, last) else None


def rule_ok(reads, last):
    return (any(v != 0 for _, v in reads) and any(v != MASK64 for _, v in reads)
            and any(last.get(i) != v for i, v in reads))


def main(path):
    rng = random.Random(20261226)
    bp = boundary_pairs()
    items = [("edge_" + cls, a, b) for cls, a, b in bp]
    # 第一组固定为 (0xFFFFFFFF, 0xFFFFFFFF)：RESULT、CYCLES 都与复位值不同
    items.insert(0, ("edge_max", MASK32, MASK32))
    n_rand = TOTAL - len(items)
    rand_items = [("rand", *random_pair(rng)) for _ in range(n_rand)]
    # 边界组和随机组交错，避免相邻边界组都是结果 0 或相同结果
    body = items[1:] + rand_items
    rng.shuffle(body)
    order = [items[0]] + body

    groups = []
    last = dict(RESET)
    pending = []
    counts = Counter()
    seq = 0

    def emit(cls, A, B, reads):
        nonlocal seq
        g, n = expect(A, B)
        grp = {
            "id": f"{cls}_{seq:05d}",
            "writes": [[REG_A, h(A)], [REG_B, h(B)], [REG_CTRL, "0x1"]],
            "poll": [{"register": REG_STATUS, "expect": "0x2", "mask": "0x3", "most_reads": MOST_READS}],
            "reads": [[i, h(v)] for i, v in reads],
        }
        groups.append(grp)
        for i, v in reads:
            last[i] = v
        counts[cls] += 1
        seq += 1

    def try_emit(cls, A, B):
        g, n = expect(A, B)
        assert n <= BOUND_CYCLES, f"spec 4.4 模型给出 n={n} > 70：A={A:#x} B={B:#x}"
        reads = make_reads(A, B, g, n, last, first_group=not groups)
        if reads is None:
            return False
        emit(cls, A, B, reads)
        return True

    for cls, A, B in order:
        if not try_emit(cls, A, B):
            pending.append((cls, A, B))
        still = []
        for p in pending:
            if not try_emit(*p):
                still.append(p)
        pending = still
    for cls, A, B in pending:
        assert try_emit(cls, A, B) or try_emit(cls, B, A), f"无法放置 {cls} A={A:#x} B={B:#x}"

    # 逐遍重放核对：三条规则在每一遍的每一组都成立（含第 1 组对复位值、每遍第 1 组对上一遍最后一组）
    state = dict(RESET)
    regs = dict(RESET)
    for run in range(RUNS):
        for k, grp in enumerate(groups):
            # 寄存器模型：写 A、B，启动，算出 RESULT、CYCLES
            A = int(grp["writes"][0][1], 16)
            B = int(grp["writes"][1][1], 16)
            g, n = expect(A, B)
            assert g == math.gcd(A, B) and n <= BOUND_CYCLES
            regs.update({REG_A: A, REG_B: B, REG_STATUS: 0x2, REG_RESULT: g, REG_CYCLES: n})
            reads = [(i, int(v, 16)) for i, v in grp["reads"]]
            for i, v in reads:
                assert regs[i] == v, f"第 {run + 1} 遍 {grp['id']}：索引 {i} 期望 {v:#x}，寄存器模型为 {regs[i]:#x}"
            assert rule_ok(reads, state), f"第 {run + 1} 遍 {grp['id']}：有空板读得到全部期望"
            for i, v in reads:
                state[i] = v

    assert len(groups) >= TOTAL, len(groups)
    doc = {"runs": RUNS, "groups": groups, "status": {"STATUS": REG_STATUS, "CYCLES": REG_CYCLES}}
    text = json.dumps(doc, separators=(",", ":"))
    with open(path, "w") as f:
        f.write(text)
    extra = sum(1 for g in groups if any(r[0] in (REG_A, REG_B) for r in g["reads"]))
    cyc = [int(v, 16) for g in groups for i, v in g["reads"] if i == REG_CYCLES]
    summary = {
        "groups": len(groups),
        "per_class": dict(sorted(counts.items())),
        "random_groups": counts["rand"],
        "boundary_groups": len(groups) - counts["rand"],
        "groups_with_operand_readback": extra,
        "max_expected_cycles": max(cyc),
        "bytes": len(text),
        "sha256": hashlib.sha256(text.encode()).hexdigest(),
    }
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "tests/board_vectors.json")
