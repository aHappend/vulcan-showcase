"""生成板测向量 tests/board_vectors.json（Verifier）。

用法（工作区根目录）：python3 tests/gen_board_vectors.py
输入：spec/streams.json（64 条流，与 test_filter 同一批），tests/biquad_model.py（整数模型，先用 y_sha256 核对）。
每条流一组，组号即流的 id，次序即 streams.json 的次序：
  writes：CTRL=1（清除）、B0 B1 B2 A1 A2、1,024 次 SAMPLE（wdata = x & 0xFFFF）
  reads ：B0..A2 读回（5 次）、1,024 次 OUT（期望 0x10000 | (y & 0xFFFF)，64 位全比较）、STATUS（期望 0：缓冲已读空）
  deltas：IN_COUNT +1024、POP_COUNT +1024、DROP_COUNT +0
  first ：第一组在第 1 遍读 ID（0x4249_5155_4144_0001）
status：STATUS(2)、IN_COUNT(5)、POP_COUNT(6)、DROP_COUNT(7)（OUT 有读副作用，不放）。
每组以清除开头，三遍读到的完全一样。
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import biquad_model as M  # noqa: E402

CTRL, STATUS, SAMPLE, OUT, IN_COUNT, POP_COUNT, DROP_COUNT, ID = 1, 2, 3, 4, 5, 6, 7, 0
COEF_REGS = (8, 9, 10, 11, 12)
ID_VALUE = 0x4249_5155_4144_0001


def h(v):
    return "0x%x" % v


def main():
    streams = M.load_streams(os.path.join(HERE, "..", "spec", "streams.json"))
    expected = M.check_streams(streams)
    groups = []
    for i, (s, ys) in enumerate(zip(streams, expected)):
        writes = [[CTRL, h(1)]]
        writes += [[a, h(w)] for a, w in zip(COEF_REGS, s["coef_words"])]
        writes += [[SAMPLE, h(x & 0xFFFF)] for x in s["x"]]
        reads = [[a, h(w)] for a, w in zip(COEF_REGS, s["coef_words"])]
        reads += [[OUT, h(M.out_word(y))] for y in ys]
        reads += [[STATUS, h(0)]]
        g = {"id": s["id"], "writes": writes, "reads": reads,
             "deltas": [[IN_COUNT, 1024], [POP_COUNT, 1024], [DROP_COUNT, 0]]}
        if i == 0:
            g["first"] = [[ID, h(ID_VALUE)]]
        # 不动的板子必失败：OUT 期望值有 VALID 位（不是 0），不全是全 1，且不全相同
        outs = [M.out_word(y) for y in ys]
        assert len(set(outs)) > 1 and all(o & 0x10000 for o in outs)
        assert sum(1 for w in writes if w[0] == SAMPLE) == 1024 and sum(1 for r in reads if r[0] == OUT) == 1024
        groups.append(g)
    assert len(groups) == 64
    doc = {"runs": 3, "groups": groups,
           "status": {"STATUS": STATUS, "IN_COUNT": IN_COUNT, "POP_COUNT": POP_COUNT, "DROP_COUNT": DROP_COUNT}}
    out = os.path.join(HERE, "board_vectors.json")
    with open(out, "w") as f:
        json.dump(doc, f, separators=(",", ":"))
        f.write("\n")
    print("wrote %s: %d groups" % (out, len(groups)))


if __name__ == "__main__":
    main()
