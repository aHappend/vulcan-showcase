"""生成 mac_bank 的板测向量 tests/board_vectors.json（spec/architecture.md 第 7 节）。

用法（在工作区根目录）：python3 tests/gen_board_vectors.py [--out tests/board_vectors.json]
固定种子，结果可复现；同时在标准输出打印各组统计（写进 notes/test-plan.md）。

每组：CLEAR=0xFF 自建前提 -> 随机 ADD/MAC 混合（含两次部分掩码 CLEAR）-> reads 读回 8 个 ACC 与 8 个 CNT，
GLOBAL_OPS 以 deltas 比较（该组 ADD+MAC 次数）。status = {"ID": 0, "GLOBAL_OPS": 1}，runs = 3。
"""

import argparse
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mac_bank_model import (A_ACC, A_ADD, A_CLEAR, A_CNT, A_GLOBAL_OPS, A_ID, A_MAC, ID_VALUE, INT32_MAX,  # noqa: E402
                            INT32_MIN, MASK64, NCH, MacBankModel, mac_product, mac_word)

SEED = 20261224
GROUP_SIZES = [180, 220, 200, 190, 210, 200, 205, 195, 185, 215]   # ADD+MAC 次数，合计 2000
assert sum(GROUP_SIZES) == 2000

EDGE32 = [INT32_MIN, INT32_MAX, -1, 0, 1, INT32_MIN + 1]
EDGE64 = [MASK64, 1 << 63, (1 << 63) - 1, 1, 0, MASK64 - 0xFF, 0x8000000000000001]


def h64(v):
    return f"0x{v & MASK64:016x}"


def gen_ops(rng, n):
    """n 个 ADD/MAC：(addr, data)。"""
    ops = []
    while len(ops) < n:
        ch = rng.randrange(NCH)
        for _ in range(rng.randint(1, 6)):
            if rng.random() < 0.45:
                r = rng.random()
                if r < 0.15:
                    v = rng.choice(EDGE64)
                elif r < 0.50:
                    v = (-rng.randint(1, 1 << 40)) & MASK64          # 负数
                else:
                    v = rng.getrandbits(64)
                ops.append((A_ADD + ch, v))
            else:
                def s():
                    return rng.choice(EDGE32) if rng.random() < 0.2 else rng.randint(INT32_MIN, INT32_MAX)
                ops.append((A_MAC + ch, mac_word(s(), s())))
    ops = ops[:n]
    # 强制的边界项：INT32_MIN×INT32_MIN 连写 5 次（同通道），以及 MIN×MAX、-1×-1、MAX×MAX、MIN×-1 各一次
    ch = rng.randrange(NCH)
    pos = rng.randrange(n - 5)
    for k in range(5):
        ops[pos + k] = (A_MAC + ch, mac_word(INT32_MIN, INT32_MIN))
    for a, b in [(INT32_MIN, INT32_MAX), (-1, -1), (INT32_MAX, INT32_MAX), (INT32_MIN, -1)]:
        p = rng.randrange(n)
        while pos <= p < pos + 5:
            p = rng.randrange(n)
        ops[p] = (A_MAC + rng.randrange(NCH), mac_word(a, b))
    return ops


def build_group(rng, gid, n, prev_acc):
    """返回 (group, stats, acc)；不满足自检时返回 None（换随机数重来）。"""
    m = MacBankModel()
    ops = gen_ops(rng, n)
    # 两次部分掩码 CLEAR，插在 1/4..3/4 之间的随机位置；第二个带高位无关位
    cpos = sorted(rng.sample(range(n // 4, 3 * n // 4), 2))
    masks = []
    for k in range(2):
        mk = rng.randrange(1, 255)
        while mk in (0x00, 0xFF):
            mk = rng.randrange(1, 255)
        hi = (rng.getrandbits(56) << 8) if k == 1 else 0
        masks.append(mk | hi)
    writes = [[A_CLEAR, h64(0xFF)]]
    m.write(A_CLEAR, 0xFF)
    st = dict(id=gid, ops=n, add=0, mac=0, neg=0, minmin=0, minmax=0, m1m1=0, edge_mac=0, edge_add=0,
              wrap_unsigned=0, wrap_signed=0, clears=[], clear_effective=True)
    for idx, (a, v) in enumerate(ops):
        if idx in cpos:
            mk = masks[cpos.index(idx)]
            low = mk & 0xFF
            hit = any(m.acc[i] for i in range(NCH) if low >> i & 1)
            kept = any(m.acc[i] for i in range(NCH) if not low >> i & 1)
            if not (hit and kept):
                st["clear_effective"] = False
            st["clears"].append(f"{mk:#x}@{idx}")
            writes.append([A_CLEAR, h64(mk)])
            m.write(A_CLEAR, mk)
        i = (a - A_ADD) % NCH
        old = m.acc[i]
        if A_ADD <= a < A_ADD + NCH:
            st["add"] += 1
            operand = v - (1 << 64) if v >> 63 else v            # 补码解释
            st["neg"] += operand < 0
            st["edge_add"] += v in EDGE64
        else:
            st["mac"] += 1
            operand = mac_product(v)
            x, y = (v >> 32) & 0xFFFFFFFF, v & 0xFFFFFFFF
            sx = x - (1 << 32) if x >> 31 else x
            sy = y - (1 << 32) if y >> 31 else y
            st["neg"] += (sx < 0) or (sy < 0)
            st["minmin"] += sx == INT32_MIN and sy == INT32_MIN
            st["minmax"] += {sx, sy} == {INT32_MIN, INT32_MAX}
            st["m1m1"] += sx == -1 and sy == -1
            st["edge_mac"] += sx in EDGE32 or sy in EDGE32
        uns = old + operand                                      # ACC 作无符号
        sgn = (old - (1 << 64) if old >> 63 else old) + operand  # ACC 作有符号
        st["wrap_unsigned"] += not (0 <= uns < (1 << 64))
        st["wrap_signed"] += not (-(1 << 63) <= sgn < (1 << 63))
        writes.append([a, h64(v)])
        m.write(a, v)
    assert m.gops == n
    reads = []
    if gid == 1:
        reads.append([A_ID, h64(ID_VALUE)])
    reads += [[A_ACC + i, h64(m.acc[i])] for i in range(NCH)]
    reads += [[A_CNT + i, h64(m.cnt[i])] for i in range(NCH)]
    ok = (st["clear_effective"] and st["minmin"] >= 5 and st["wrap_signed"] >= 1 and st["wrap_unsigned"] >= 1
          and all(c > 0 for c in m.cnt)
          and all(x not in (0, MASK64) for x in m.acc)
          and (prev_acc is None or all(a != b for a, b in zip(m.acc, prev_acc))))
    if not ok:
        return None
    st["acc"] = list(m.acc)
    st["cnt"] = list(m.cnt)
    group = {"id": f"mix_{gid:02d}", "writes": writes, "reads": reads, "deltas": [[A_GLOBAL_OPS, n]]}
    return group, st, list(m.acc)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="tests/board_vectors.json")
    args = ap.parse_args()
    rng = random.Random(SEED)
    groups, stats, prev, retries = [], [], None, 0
    for gid, n in enumerate(GROUP_SIZES, start=1):
        while True:
            r = build_group(rng, gid, n, prev)
            if r is not None:
                break
            retries += 1
        g, st, prev = r
        groups.append(g)
        stats.append(st)
    # 跨遍：最后一组之后紧接下一遍的第一组
    assert all(a != b for a, b in zip(stats[-1]["acc"], stats[0]["acc"])), "last/first group ACC coincide"
    # 相邻组的 CNT 读回也不能全同
    for k in range(len(stats)):
        assert stats[k]["cnt"] != stats[k - 1]["cnt"], f"group {k + 1} CNT equal to previous group's"
    doc = {"runs": 3, "groups": groups, "status": {"ID": A_ID, "GLOBAL_OPS": A_GLOBAL_OPS}}
    with open(args.out, "w") as f:
        json.dump(doc, f, indent=1)
        f.write("\n")

    tot = {k: sum(s[k] for s in stats) for k in
           ("ops", "add", "mac", "neg", "minmin", "minmax", "m1m1", "edge_mac", "edge_add", "wrap_unsigned",
            "wrap_signed")}
    print(f"seed {SEED}, groups {len(groups)}, retries {retries}")
    print("| 组 | ADD+MAC | ADD | MAC | 含负操作数 | MIN×MIN | MIN×MAX | -1×-1 | 边界MAC | 边界ADD | 无符号回绕 | 有符号溢出 | 部分掩码 CLEAR（掩码@位置） |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for s in stats:
        print(f"| mix_{s['id']:02d} | {s['ops']} | {s['add']} | {s['mac']} | {s['neg']} | {s['minmin']} | "
              f"{s['minmax']} | {s['m1m1']} | {s['edge_mac']} | {s['edge_add']} | {s['wrap_unsigned']} | "
              f"{s['wrap_signed']} | {', '.join(s['clears'])} |")
    print(f"| 合计 | {tot['ops']} | {tot['add']} | {tot['mac']} | {tot['neg']} | {tot['minmin']} | {tot['minmax']} | "
          f"{tot['m1m1']} | {tot['edge_mac']} | {tot['edge_add']} | {tot['wrap_unsigned']} | {tot['wrap_signed']} | "
          f"{2 * len(groups)} 次 |")
    nw = sum(len(g["writes"]) for g in groups)
    nr = sum(len(g["reads"]) for g in groups)
    print(f"writes per run {nw} (incl. {len(groups)} CLEAR=0xff and {2 * len(groups)} partial CLEAR), reads per run {nr}")


if __name__ == "__main__":
    main()
