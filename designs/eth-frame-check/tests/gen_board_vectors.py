"""生成板测向量 tests/board_vectors.json（静态文件，种子固定）。

用法：python3 -B tests/gen_board_vectors.py [输出文件]   （默认 tests/board_vectors.json）

组织（spec/architecture.md 第 9 节，notes/test-plan.md）：
- 恰好 5,000 组，每组恰好一个随机帧（恰好一次 END），没有其他组。
- 约 80% 的组用 deltas 比较四个计数（这一帧的分类 +1，其余 +0）；约 20% 的组在帧之前或帧中间写 CTRL 清零，
  再按绝对值比较四个计数（这一帧的分类为 1，其余为 0；CTRL 在前、END 在后，帧计入清零之后）。
- 每组 LAST 比较绝对值、STATUS 读回 0；GOOD/FCS_ERR/RUNT/OVERSIZE/LAST/STATUS 每个编号每组只出现在一处。
- 相邻两组的 LAST 不同（含最后一组到第一组的回绕；第一组和复位值 0 也不同，因为 LAST[31]=1）。
- 生成之后用寄存器模型把 3 遍的写序列重放一遍，核对每组的每个期望值。
"""
import json
import os
import random
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from eth_ref import (RegModel, classify, last_word, random_frame, encode, M64,   # noqa: E402
                     REG_CTRL, REG_GOOD, REG_FCS_ERR, REG_RUNT, REG_OVERSIZE, REG_LAST, REG_STATUS,
                     REG_DATA, REG_END)

SEED = 0x5000B0A2
N_GROUPS = 5000
RUNS = 3
P_CLEAR = 0.20
COUNTERS = (REG_GOOD, REG_FCS_ERR, REG_RUNT, REG_OVERSIZE)


def make_groups(rng):
    groups = []
    prev_last = 0          # 复位值
    stats = Counter()
    for k in range(N_GROUPS):
        while True:
            f, meta = random_frame(rng)
            info = classify(f)
            lw = last_word(info)
            if lw != prev_last:
                break
        writes = encode(f, rng, variants=True)
        clear = rng.random() < P_CLEAR
        if clear:
            v = 1 if rng.random() < 0.8 else (rng.getrandbits(64) | 1)
            pos = rng.choice(["first", "before_end", "middle"])
            i = {"first": 0, "before_end": len(writes) - 1,
                 "middle": rng.randrange(len(writes))}[pos]
            writes.insert(i, (REG_CTRL, v))
            stats["clear_" + pos] += 1
        g = {"id": f"frame_{k:04d}", "writes": [[a, f"{d:#x}"] for a, d in writes]}
        inc = [0, 0, 0, 0]
        inc[info["cls"]] = 1
        if clear:
            g["reads"] = [[a, f"{inc[j]:#x}"] for j, a in enumerate(COUNTERS)] + \
                         [[REG_LAST, f"{lw:#x}"], [REG_STATUS, "0x0"]]
        else:
            g["reads"] = [[REG_LAST, f"{lw:#x}"], [REG_STATUS, "0x0"]]
            g["deltas"] = [[a, inc[j]] for j, a in enumerate(COUNTERS)]
        groups.append((g, f, info, clear))
        prev_last = lw
        stats["cls_%d" % info["cls"]] += 1
        stats["vlan"] += info["vlan"]
        stats["bcast"] += info["bcast"]
        stats["mcast"] += info["mcast"]
        stats["corrupted"] += meta["corrupted"]
        stats["clear"] += clear
        stats["bytes"] += info["L"]
    # 回绕：最后一组的 LAST 不能等于第一组的
    first_last = int(groups[0][0]["reads"][-2][1], 16)
    assert int(groups[-1][0]["reads"][-2][1], 16) != first_last, "最后一组的 LAST 与第一组相同"
    return groups, stats


def selfcheck(groups):
    """把 3 遍的写序列按寄存器语义重放，核对每组的期望；并核对每组的写恰好拼出那一帧、恰好一次 END。"""
    m = RegModel()
    prev_read = {REG_LAST: 0, REG_STATUS: 0}   # 上电复位值（板子只在加载映像时复位一次）
    for run in range(RUNS):
        for g, f, info, clear in groups:
            before = [m.read(a) for a in COUNTERS]
            n_end = sum(1 for a, _ in g["writes"] if a == REG_END)
            assert n_end == 1, (g["id"], n_end)
            n0 = len(m.frames)
            for a, d in g["writes"]:
                assert a in (REG_DATA, REG_END, REG_CTRL)
                m.write(a, int(d, 16))
            assert len(m.frames) == n0 + 1
            assert m.frames[-1] == info
            idx = [r[0] for r in g["reads"]] + [r[0] for r in g.get("deltas", [])]
            assert len(idx) == len(set(idx)), f"{g['id']}: 同一编号在组里出现两次"
            for a, want in g["reads"]:
                assert m.read(a) == int(want, 16), (run, g["id"], a, m.read(a), want)
            for a, dlt in g.get("deltas", []):
                assert (m.read(a) - before[a - REG_GOOD]) % (1 << 64) == dlt, (run, g["id"], a)
            # 能失败：LAST 不为 0、不为全 1、与上一次读到的 LAST 不同（含上一组之后 status 的读、上一遍末组、上电）
            lw = m.read(REG_LAST)
            assert lw not in (0, M64) and lw != prev_read[REG_LAST], (run, g["id"])
            # 计数：deltas 组有一个 +1；清零组有一个计数为 1
            assert sum(v for _, v in g.get("deltas", [])) == 1 or clear
            prev_read[REG_LAST] = lw
            prev_read[REG_STATUS] = m.read(REG_STATUS)
            assert m.read(REG_STATUS) == 0


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                             "board_vectors.json")
    rng = random.Random(SEED)
    groups, stats = make_groups(rng)
    selfcheck(groups)
    lines = ['{"runs": %d, "status": {"STATUS": %d, "LAST": %d}, "groups": [' % (RUNS, REG_STATUS, REG_LAST)]
    for i, (g, _, _, _) in enumerate(groups):
        lines.append(json.dumps(g, separators=(",", ":")) + ("," if i + 1 < len(groups) else ""))
    lines.append("]}")
    text = "\n".join(lines) + "\n"
    json.loads(text)
    with open(out, "w") as fh:
        fh.write(text)
    acc = sum(len(g["writes"]) + len(g["reads"]) + 2 * len(g.get("deltas", [])) for g, _, _, _ in groups)
    print(f"wrote {out}: {len(groups)} groups, {len(text)} bytes; accesses/run (writes+reads+2*deltas) {acc}")
    print("stats:", dict(stats))


if __name__ == "__main__":
    main()
