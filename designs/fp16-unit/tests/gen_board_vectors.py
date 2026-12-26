"""生成上板向量 tests/board_vectors.json（spec/architecture.md §8）。

用法：python3 tests/gen_board_vectors.py [输出路径]（默认 tests/board_vectors.json）

组的顺序：1 个 ID 组，2,700 个边界组（op ∈ ADD,SUB,MUL × a ∈ 清单 × b ∈ 清单），16 个定向组，
100,000 个随机组（种子 0x647EC2B0；类别按 §7 的配额分配并打乱，每组操作码在 ADD/SUB/MUL 中均匀抽，
操作数按 §7 对该操作码的分布抽）。每组一次运算：写 OPERANDS、写 CONTROL，poll STATUS（& 0x7 == 0x2，最多 64 次），
读 RESULT 整字（带 op/A/B 回显）。相邻两组（包括 runs 回绕：最后一组与 ID 组）的 (op,A,B) 不同。ID 组读 ID 常数并做一次 MUL 0x3C00×0x4000。
期望值由 fp16_ref.ref_fast 算，并与 numpy（结果位）和有理数实现（结果和标志）逐个核对。
"""

import json
import os
import random
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fp16_ref import (ADD, SUB, MUL, OPNAME, CATS, ID_VALUE, edge_triples, DIRECTED, category_list, draw,
                      ref_fast, result_word, crosscheck, check_directed)

SEED_BOARD = 0x647EC2B0
ID_OP = (MUL, 0x3C00, 0x4000)       # ID 组的运算：1.0 × 2.0 = 2.0
N_RANDOM = 100_000


def hx(v):
    return f"0x{v:x}"


def group(gid, op, a, b):
    r, f = ref_fast(op, a, b)
    w = result_word(op, a, b, r, f)
    return {
        "id": gid,
        "writes": [[1, hx((b << 16) | a)], [2, hx(op)]],
        "poll": [{"register": 4, "expect": "0x2", "mask": "0x7", "most_reads": 64}],
        "reads": [[3, hx(w)]],
    }, w


def main(out):
    check_directed()
    edges = edge_triples()
    directed = [t[:3] for t in DIRECTED]
    rng = random.Random(SEED_BOARD)
    cats = category_list(N_RANDOM, rng)
    rand = []
    prev = directed[-1]
    first = ID_OP                      # runs 回绕：最后一个随机组之后是 ID 组
    assert ID_OP != edges[0]
    redraws = 0
    for i, c in enumerate(cats):
        while True:
            op = (ADD, SUB, MUL)[rng.randrange(3)]
            a, b = draw(rng, op, c)
            t = (op, a, b)
            if t == prev or (i == N_RANDOM - 1 and t == first):
                redraws += 1
                continue
            break
        rand.append((op, a, b, c))
        prev = t
    rtri = [r[:3] for r in rand]

    # 期望值三方核对
    crosscheck([ID_OP] + edges + directed + rtri, 1)

    # 组 id 唯一：BOARD_ID，BOARD_EDGE_<op>_<A>_<B>，BOARD_DIR_<1..16>，BOARD_RAND_<序号>
    # ID 组：读 ID 常数，并做一次运算（MUL 0x3C00×0x4000），因为只读常数的组在“保持不变”的空板子上也会通过
    # （[engine job]）。它的 (op,A,B) 与第一个边界组、最后一个随机组都不同。
    gid, wid = group("BOARD_ID", *ID_OP)
    gid["reads"] = [[0, hx(ID_VALUE)]] + gid["reads"]
    groups = [gid]
    words = [wid]
    for op, a, b in edges:
        g, w = group(f"BOARD_EDGE_{OPNAME[op]}_{a:04X}_{b:04X}", op, a, b)
        groups.append(g)
        words.append(w)
    for k, (op, a, b) in enumerate(directed):
        g, w = group(f"BOARD_DIR_{k + 1:02d}", op, a, b)
        groups.append(g)
        words.append(w)
    for k, (op, a, b) in enumerate(rtri):
        g, w = group(f"BOARD_RAND_{k:06d}", op, a, b)
        groups.append(g)
        words.append(w)
    assert len({g["id"] for g in groups}) == len(groups)

    # 自检：相邻（含回绕）期望字不同；[26:24] ≠ 0，[23:20] = 0，不是全 1
    for k in range(len(words)):
        w, p = words[k], words[k - 1]      # k = 0 时 p 是最后一组：回绕
        assert w != p, f"第 {k} 组的 RESULT 期望字与上一组相同：{w:#x}"
        assert (w >> 24) & 7 in (1, 2, 3) and (w >> 20) & 0xF == 0 and w != (1 << 64) - 1, hex(w)
    assert len(set(edges)) == 2700

    doc = {"runs": 3, "groups": groups, "status": {"STATUS": 4, "OPCOUNT": 5}}
    with open(out, "w") as fh:
        json.dump(doc, fh, separators=(",", ":"))
        fh.write("\n")

    opc = Counter(OPNAME[r[0]] for r in rand)
    cc = Counter(r[3] for r in rand)
    cross = Counter((OPNAME[r[0]], r[3]) for r in rand)
    print(f"种子 {SEED_BOARD:#x}；写入 {out}")
    print(f"组数：ID 1（含一次运算），边界 {len(edges)}（不同三元组 {len(set(edges))}），定向 {len(directed)}，随机 {len(rand)}，"
          f"合计 {len(groups)}")
    print("随机组操作码：", dict(opc))
    print("随机组类别：", "，".join(f"{c}={cc[c]}" for c in CATS))
    print("随机组 操作码×类别：", {f"{o}/{c}": cross[(o, c)] for o in ("ADD", "SUB", "MUL") for c in CATS})
    print(f"相邻相同而重抽 {redraws} 次")
    return len(groups)


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "board_vectors.json")
    main(out)
