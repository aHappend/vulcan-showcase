"""生成板测向量 tests/board_vectors.json 和摘要 tests/board_vectors_summary.txt（JSON 内容；spec 第 8 节）。

用法（在工作区根目录）：python3 tests/gen_board_vectors.py
确定性：固定种子，重复运行输出逐字节相同。

每组：writes = [CLEAR（数据 0x2），若干 SAMPLE]；reads = BIN[0..255]、TOTAL、MAX_BIN，全部是参考模型的值；
组 1 的 first 读 ID。status = TOTAL、STAT_WRITES、STAT_CLEARS、STAT_LAST。runs = 3。
断言：每遍 >= 300,000 字节；必需场景齐全；每组 TOTAL >= 8、!= 全 1、!= 前一组 TOTAL（含上电 TOTAL=0 和跨遍）。
"""

import hashlib
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hist_model import (HistModel, self_check, BIN_BASE, REG_ID, REG_SAMPLE, REG_CLEAR, REG_TOTAL, REG_MAX_BIN,
                        REG_STAT_WRITES, REG_STAT_CLEARS, REG_STAT_LAST, M64, id_value, uniform_words,
                        single_bin_words, skewed_words, skewed_high_words, tie_words, all_bins_equal_words,
                        directed_words)

SEED = 0xB0A2D
RUNS = 3
MIN_BYTES_PER_PASS = 300_000
CLEAR_DATA = 0x2  # CLEAR 的数据被忽略；用 0x2（若板子工具按宿主 ABI 看索引 2，也只是 clear 位）
HERE = os.path.dirname(os.path.abspath(__file__))


def scenarios(rng):
    """(id, 场景, 分布, 字列表, 说明)"""
    out = []
    rand_bin = rng.choice([b for b in range(1, 255)])
    out.append(("g01_single_bin_0", "single_bin", "single_bin", single_bin_words(2500, 0x00), "全部字节 0x00"))
    out.append(("g02_single_bin_255", "single_bin", "single_bin", single_bin_words(2501, 0xFF), "全部字节 0xFF"))
    out.append((f"g03_single_bin_{rand_bin:02x}", "single_bin", "single_bin", single_bin_words(2502, rand_bin),
                f"全部字节 {rand_bin:#04x}（随机桶）"))
    out.append(("g04_uniform_a", "uniform", "uniform", uniform_words(rng, 10000), "64 位均匀随机字"))
    out.append(("g05_skewed_zipf", "skewed", "skewed", skewed_words(rng, 8000, s=1.1),
                "Zipf s=1.1，随机排列的字节值"))
    tb = rng.randrange(0, 255)
    ws, peak = tie_words(rng, 3000, [tb, tb + 1])
    out.append((f"g06_tie_adjacent_{tb:02x}_{tb + 1:02x}", "tie_adjacent", "tie", ws,
                f"桶 {tb:#04x} 与 {tb + 1:#04x} 并列最大（各 {peak}），其余桶 < {peak}"))
    a, b = sorted(rng.sample(range(256), 2))
    while b - a < 2:
        a, b = sorted(rng.sample(range(256), 2))
    ws, peak = tie_words(rng, 3001, [b, a])
    out.append((f"g07_tie_nonadjacent_{a:02x}_{b:02x}", "tie_nonadjacent", "tie", ws,
                f"桶 {a:#04x} 与 {b:#04x} 并列最大（各 {peak}），其余桶 < {peak}"))
    dw = directed_words()
    reps = (1000 + len(dw) - 1) // len(dw)
    out.append(("g08_directed", "directed", "directed", (dw * reps)[:1000],
                "定向字（0x00/0xFF、全同、全异、各字节通道）循环"))
    out.append(("g09_skewed_high", "skewed", "skewed", skewed_high_words(rng, 6000, mean=12.0),
                "偏向大字节值：255 - floor(Exp(12))"))
    out.append(("g10_uniform_b", "uniform", "uniform", uniform_words(rng, 4003), "64 位均匀随机字"))
    ws, peak = tie_words(rng, 2000, [0xFE, 0x80, 0x07])
    out.append(("g11_tie_three_way_07_80_fe", "tie_nonadjacent", "tie", ws,
                f"桶 0x07、0x80、0xFE 三方并列最大（各 {peak}）"))
    ws, peak = tie_words(rng, 2002, [0xFF, 0x00])
    out.append(("g12_tie_00_ff", "tie_nonadjacent", "tie", ws, f"桶 0x00 与 0xFF 并列最大（各 {peak}）"))
    out.append(("g13_all_bins_equal", "tie_all", "tie", all_bins_equal_words(rng, 40),
                "256 个桶各 40 次：全部并列，MAX_BIN=0"))
    out.append(("g14_skewed_flat", "skewed", "skewed", skewed_words(rng, 3500, s=0.5), "平缓的 Zipf s=0.5"))
    return out


def main():
    self_check()
    rng = random.Random(SEED)
    model = HistModel(32)
    groups = []
    summary_groups = []
    totals = []
    for gid, scen, dist, words, note in scenarios(rng):
        writes = [[REG_CLEAR, f"{CLEAR_DATA:#x}"]]
        model.clear()
        for w in words:
            model.sample(w)
            writes.append([REG_SAMPLE, f"{w:#018x}"])
        reads = [[BIN_BASE + i, f"{model.bins[i]:#x}"] for i in range(256)]
        reads.append([REG_TOTAL, f"{model.total:#x}"])
        reads.append([REG_MAX_BIN, f"{model.max_bin():#x}"])
        g = {"id": gid, "writes": writes, "reads": reads}
        if not groups:
            g["first"] = [[REG_ID, f"{id_value(32):#x}"]]
        groups.append(g)
        totals.append(model.total)
        summary_groups.append({
            "id": gid, "scenario": scen, "distribution": dist, "note": note,
            "sample_writes": len(words), "bytes": 8 * len(words), "total": model.total,
            "max_bin": model.max_bin(), "max_count": max(model.bins),
            "nonzero_bins": sum(1 for v in model.bins if v),
            "accesses": len(writes) + len(reads) + (1 if "first" in g else 0),
        })

    # ---- 断言（spec 第 8 节） ----
    bytes_per_pass = sum(s["bytes"] for s in summary_groups)
    assert bytes_per_pass >= MIN_BYTES_PER_PASS, bytes_per_pass
    ids = [g["id"] for g in groups]
    assert len(set(ids)) == len(ids)
    for t in totals:
        assert t >= 8 and t != 0 and t != M64
    seq = [0] + totals * RUNS  # 上电 TOTAL=0，然后 3 遍
    for i in range(1, len(seq)):
        assert seq[i] != seq[i - 1], (i, seq[i])
    scen = [(s["scenario"], s) for s in summary_groups]
    singles = [s for k, s in scen if k == "single_bin"]
    single_bins = {s["max_bin"] for s in singles}
    assert 0x00 in single_bins and 0xFF in single_bins and any(b not in (0, 255) for b in single_bins)
    for s in singles:
        assert s["nonzero_bins"] == 1
    assert any(k == "uniform" for k, _ in scen) and any(k == "skewed" for k, _ in scen)
    assert any(k == "tie_adjacent" for k, _ in scen) and any(k == "tie_nonadjacent" for k, _ in scen)
    # 每组都写了 SAMPLE，第一个写是 CLEAR
    for g in groups:
        assert g["writes"][0][0] == REG_CLEAR and len(g["writes"]) >= 2

    vec = {"runs": RUNS, "groups": groups,
           "status": {"TOTAL": REG_TOTAL, "STAT_WRITES": REG_STAT_WRITES, "STAT_CLEARS": REG_STAT_CLEARS,
                      "STAT_LAST": REG_STAT_LAST}}
    text = json.dumps(vec, separators=(",", ":")) + "\n"
    vpath = os.path.join(HERE, "board_vectors.json")
    with open(vpath, "w") as f:
        f.write(text)
    sha = hashlib.sha256(text.encode()).hexdigest()
    accesses = sum(s["accesses"] for s in summary_groups)
    summary = {
        "vectors": "tests/board_vectors.json", "vectors_sha256": sha, "generator": "tests/gen_board_vectors.py",
        "model": "tests/hist_model.py", "seed": SEED, "count_w": 32, "runs": RUNS,
        "groups_per_pass": len(groups), "bytes_per_pass": bytes_per_pass,
        "sample_writes_per_pass": bytes_per_pass // 8, "accesses_per_pass": accesses,
        "bytes_all_runs": bytes_per_pass * RUNS,
        "rules_checked": [
            f"bytes_per_pass >= {MIN_BYTES_PER_PASS}",
            "single_bin groups for bin 0x00, 0xFF and a random bin, each with exactly one nonzero bin",
            "uniform, skewed, tie_adjacent, tie_nonadjacent scenarios present",
            "every group: CLEAR first, >= 1 SAMPLE, TOTAL >= 8, TOTAL != 2^64-1",
            "every group's TOTAL differs from the group before it (power-up TOTAL=0 before group 1; last group of a pass before group 1 of the next)",
        ],
        "groups": summary_groups,
    }
    # 摘要用 .txt（内容是 JSON）：tests/ 下的 .json 会被板测工具当成向量文件
    with open(os.path.join(HERE, "board_vectors_summary.txt"), "w") as f:
        json.dump(summary, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(f"groups {len(groups)}, bytes/pass {bytes_per_pass}, accesses/pass {accesses}, sha256 {sha}")
    for s in summary_groups:
        print(f"  {s['id']:32s} {s['distribution']:10s} bytes {s['bytes']:6d} total {s['total']:6d} "
              f"max_bin {s['max_bin']:#04x} max {s['max_count']}")


if __name__ == "__main__":
    main()
