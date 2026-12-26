"""生成 tests/board_vectors.json（BOARD、BOARD_SCALE、REPLAY 的板测向量）。固定种子，静态 JSON。

用法（在工作区根目录）：PYTHONDONTWRITEBYTECODE=1 python3 tests/gen_board_vectors.py [输出路径]

依据：合同 BOARD / BOARD_SCALE 和 spec/architecture.md 第 7 节。共 30,200 组，每组一次运算：
- 200 组边界：{0, 1, 0xFFFFFFFF(-1), 0x7FFFFFFF(最大正数), 0x80000000(最小负数)} 的 25 个有序对 × 8 条指令；
- 30,000 组随机：8 条指令各 3,750 组。操作数分布：约 70% 两个操作数都取 muldiv_ref.rand_operand
  （一半均匀 32 位，其余按有效位均匀、小幅值、扩展边界值）；约 30% 被除数（乘法为 OPA）的有效位按 0..32 轮换、
  另一个操作数取 rand_operand，让除法提前结束的每一类延迟都出现。
每组：writes [[1, OPA], [2, OPB], [3, op]]；reads [[0, ID], [4, "0x2"], [5, 结果], [3, op]]；deltas [[6, 1]]；
期望结果由 muldiv_ref.ref 计算（参考模型先过 self_check）。status 列 STATUS/CMD/OPS_DONE/OPS_REFUSED。

STATUS 前先读 ID（spec §7，[engine job] 之后加的）：PCIe 写是 posted 的，写后紧跟的读到达单元
只比 CMD 写晚约 10 到 14 拍，比除法最坏的 37 拍还短；读是 non-posted 的，主机要等 ID 读完成才发
STATUS 读，所以 STATUS 读至少晚 CMD 写一个读往返（板上约 3.7 µs 一次访问，几百拍）。
"""

import hashlib
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import muldiv_ref as M  # noqa: E402

SEED = 20261225
N_PER_OP = 3750
STATUS_REGS = {"STATUS": 4, "CMD": 3, "OPS_DONE": 6, "OPS_REFUSED": 7}
ID = "0x4D554C4449563332"   # 寄存器 0 的常数 "MULDIV32"


def hx(v):
    return f"0x{v:x}"


def random_pairs():
    rng = random.Random(SEED)
    items = []
    for op in range(8):
        for k in range(N_PER_OP):
            if rng.random() < 0.3:
                s = k % 33
                if op in M.SIGNED_DIV_OPS or op in (1, 2):
                    a = M.signed_with_magnitude_bits(rng, s)
                else:
                    a = M.value_with_bits(rng, s)
                b = M.rand_operand(rng)
                cls = f"bits{s}"
            else:
                a, b = M.rand_operand(rng), M.rand_operand(rng)
                cls = "mixed"
            items.append((op, a, b, cls))
    rng.shuffle(items)
    return items


def group(gid, op, a, b):
    res = M.ref(op, a, b)
    return {
        "id": gid,
        "writes": [[1, hx(a)], [2, hx(b)], [3, hx(op)]],
        "reads": [[0, ID], [4, "0x2"], [5, hx(res)], [3, hx(op)]],
        "deltas": [[6, 1]],
    }


def build():
    n = M.self_check()
    edge = [(op, a, b) for op in range(8) for a in M.BOARD_EDGE for b in M.BOARD_EDGE]
    rnd = random_pairs()
    groups = []
    for op, a, b in edge:
        groups.append(group(f"BOARD_{len(groups):05d}", op, a, b))
    for op, a, b, _ in rnd:
        groups.append(group(f"BOARD_{len(groups):05d}", op, a, b))

    # ---- 自检 ----
    assert len(edge) == 200 and len(set(edge)) == 200
    assert len(rnd) == 30000
    per_op = [sum(1 for x in rnd if x[0] == op) for op in range(8)]
    assert per_op == [N_PER_OP] * 8, per_op
    assert len(groups) == 30200
    assert len({g["id"] for g in groups}) == len(groups)
    for g in groups:
        idx = [r[0] for r in g["reads"]] + [d[0] for d in g["deltas"]]
        assert len(idx) == len(set(idx)), "每组每个索引只读一次"
        op = int(g["writes"][2][1], 16)
        a, b = int(g["writes"][0][1], 16), int(g["writes"][1][1], 16)
        assert 0 <= a <= M.MASK and 0 <= b <= M.MASK and 0 <= op <= 7
        assert [r[0] for r in g["reads"]] == [0, 4, 5, 3]           # ID 读在 STATUS 读之前
        assert g["reads"][0][1] == ID and g["reads"][1][1] == "0x2"
        assert int(g["reads"][2][1], 16) == M.alt(op, a, b)        # 第二种写法再核对一次
        # 每组都能失败：OPS_DONE 的 delta +1，在全 0、全 1、不变的假板上 delta 都是 0
        assert g["deltas"] == [[6, 1]]
    # 统计
    div_bits = {op: sorted({M.dividend_bits(op, a) for o, a, b, _ in rnd if o == op}) for op in M.DIV_OPS}
    for op in M.DIV_OPS:
        assert div_bits[op] == list(range(33)), (M.OPS[op], div_bits[op])
    stats = {
        "groups": len(groups),
        "edge_groups": len(edge),
        "random_groups": len(rnd),
        "random_per_op": {M.OPS[op]: per_op[op] for op in range(8)},
        "random_bits_class": sum(1 for x in rnd if x[3] != "mixed"),
        "random_div_by_zero": sum(1 for op, a, b, _ in rnd if op in M.DIV_OPS and b == 0),
        "random_overflow": sum(1 for op, a, b, _ in rnd if op in M.SIGNED_DIV_OPS and a == M.INT_MIN and b == M.MASK),
        "random_div_dividend_bits_0_32_each_op": True,
        "model_self_check_cases": n,
    }
    return {"runs": 3, "status": STATUS_REGS, "groups": groups}, stats


def write(doc, path):
    head = json.dumps({"runs": doc["runs"], "status": doc["status"]}, separators=(", ", ": "))[:-1]
    body = ",\n".join(json.dumps(g, separators=(",", ":")) for g in doc["groups"])
    text = head + ', "groups": [\n' + body + "\n]}\n"
    assert json.loads(text) == doc
    with open(path, "w") as f:
        f.write(text)
    return hashlib.sha256(text.encode()).hexdigest()


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                             "board_vectors.json")
    doc, stats = build()
    sha = write(doc, out)
    print(json.dumps(stats, ensure_ascii=False, indent=1))
    print(f"{out}: sha256 {sha}")
