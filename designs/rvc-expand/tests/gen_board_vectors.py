"""生成 tests/board_vectors.json（BOARD_SIZE / BOARD_FUNC / REPLAY 的板测向量）。

用法：python3 tests/gen_board_vectors.py [输出路径，默认 tests/board_vectors.json]
规则（spec/architecture.md §9，notes/test-plan.md）：
  - 每个编码恰好一组，顺序 0x0001, 0x0002, ..., 0xFFFF, 0x0000（0x0000 的期望等于复位值，放最后）；
  - 组内：写 INSN（序号 1）= 编码；读 RESULT（序号 2）比较全部 64 位，期望来自 tests/rvc_ref.py；
    deltas：WR_COUNT（序号 3）每组 +1；第一组另读 ID（序号 0）= 0x5256434558500001；
  - status 只用 WR_COUNT（3）；runs = 3。
生成后自检：65536 个编码各一次、组 id 唯一、期望与模型一致、相邻读数都不同（含上电值到首组、一遍末组到下一遍首组）、
期望不为 0 也不为全 1；再把写出的文件读回逐组核对。
"""
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import rvc_ref  # noqa: E402

ID_VALUE = 0x5256434558500001
RESULT_RESET = 0x0000000100000000
RUNS = 3
ORDER = list(range(1, 0x10000)) + [0]


def build():
    groups = []
    for k, c in enumerate(ORDER):
        g = {"id": f"BOARD_FUNC_{c:04x}",
             "writes": [[1, f"0x{c:04x}"]],
             "reads": [[2, f"0x{rvc_ref.result(c):016x}"]],
             "deltas": [[3, 1]]}
        if k == 0:
            g["reads"].append([0, f"0x{ID_VALUE:016x}"])
        groups.append(g)
    return {"runs": RUNS, "groups": groups, "status": {"WR_COUNT": 3}}


def selfcheck(v):
    groups = v["groups"]
    assert len(groups) == 65536, len(groups)
    ids = [g["id"] for g in groups]
    assert len(set(ids)) == 65536, "组 id 不唯一"
    codes = []
    for g in groups:
        assert len(g["writes"]) == 1 and g["writes"][0][0] == 1, g["id"]
        c = int(g["writes"][0][1], 16)
        assert 0 <= c <= 0xFFFF and g["id"] == f"BOARD_FUNC_{c:04x}", g["id"]
        codes.append(c)
        reads = {r[0]: int(r[1], 16) for r in g["reads"]}
        assert len(reads) == len(g["reads"]), f"{g['id']}: 同一序号读两次"
        assert reads[2] == rvc_ref.result(c), f"{g['id']}: 期望与参考模型不同"
        assert (reads[2] >> 48) == c and ((reads[2] >> 33) & 0x7FFF) == 0, g["id"]
        assert reads[2] not in (0, (1 << 64) - 1), f"{g['id']}: 期望是 0 或全 1，假板也能通过"
        assert g["deltas"] == [[3, 1]], g["id"]
    assert codes == ORDER, "顺序不是 0x0001..0xFFFF, 0x0000"
    assert sorted(codes) == list(range(65536)), "不是 65536 个编码各一次"
    # 相邻关系：上一次 RESULT 读数（上电为复位值；第 2、3 遍的首组之前是上一遍末组）
    seq = [int(g["reads"][0][1], 16) for g in groups]
    prev = RESULT_RESET
    for run in range(RUNS):
        for k, r in enumerate(seq):
            assert r != prev, f"第 {run + 1} 遍第 {k + 1} 组的 RESULT 期望与上一次读数相同：{r:#018x}"
            prev = r
    assert int(groups[0]["reads"][1][1], 16) == ID_VALUE


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "board_vectors.json")
    v = build()
    selfcheck(v)
    text = json.dumps(v, separators=(",", ":")) + "\n"
    with open(out, "w") as f:
        f.write(text)
    with open(out) as f:
        back = json.load(f)
    assert back == v
    selfcheck(back)
    n_ill = sum((int(g["reads"][0][1], 16) >> 32) & 1 for g in back["groups"])
    print(f"wrote {out}: {len(back['groups'])} groups, runs {back['runs']}, illegal {n_ill}, "
          f"legal {65536 - n_ill}, {len(text)} bytes, sha256 {hashlib.sha256(text.encode()).hexdigest()}")


if __name__ == "__main__":
    main()
