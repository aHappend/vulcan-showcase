"""生成 tests/board_vectors.json（合同“板测向量的规则”、spec/architecture.md §9），期望值来自 tests/wrr_model.py。

用法：python3 tests/gen_board_vectors.py [输出路径]（默认 tests/board_vectors.json），统计写到 tests/board_vectors_stats.json。

每组一段完整运行：writes WEIGHTS、LEN、REQ[0..⌈LEN/8⌉−1]、CTRL=1；poll STATUS mask 0x3 expect 0x2 most_reads 8192；
reads GRANT[0..⌈LEN/8⌉−1]（最后一个字在 LEN 不是 8 的倍数时用 mask 只比前 LEN 拍：评审 3 的意见）、LAST_GRANTS、STATUS=0x2；
deltas RUN_COUNT +1（什么都不做的板上计数不动，每组都能失败）。
组：260 个 LEN=4096 随机组（RAND_xxx，种子与 FUNC 不同）、BOARD_ALLREQ、BOARD_SINGLE、BOARD_ZERO、
CORNER 的全部定向情况各一组（CORNER_<name>，含 LEN=1 和 LEN=1024）。
"""
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import wrr_model as M  # noqa: E402

BOARD_SEED = 0x57524152_B0A2
N_RANDOM = 260
MOST_READS = 8192


def hx(v):
    return f"0x{v:x}"


def runs_of(reqs):
    """连续相同请求向量的段：[(值, 长度)]。"""
    out = []
    for r in reqs:
        if out and out[-1][0] == r:
            out[-1][1] += 1
        else:
            out.append([r, 1])
    return [(v, n) for v, n in out]


def group(gid, case):
    L = len(case.reqs)
    want = M.arbitrate(case.weights, case.reqs)
    gwords = M.req_words(want)
    writes = [[M.REG_WEIGHTS, hx(M.weights_word(case.weights))], [M.REG_LEN, hx(L)]]
    for k, w in enumerate(M.req_words(case.reqs, case.tail)):
        writes.append([M.REQ_BASE + k, hx(w)])
    writes.append([M.REG_CTRL, "0x1"])
    reads = []
    nw = M.nwords(L)
    for k in range(nw):
        if k == nw - 1 and L % 8:
            reads.append([M.GRANT_BASE + k, hx(gwords[k]), hx(M.last_word_mask(L))])
        else:
            reads.append([M.GRANT_BASE + k, hx(gwords[k])])
    lg = sum(1 for g in want if g)
    reads.append([M.REG_LAST_GRANTS, hx(lg)])
    reads.append([M.REG_STATUS, hx(M.ST_DONE)])
    return {
        "id": gid,
        "writes": writes,
        "poll": [{"register": M.REG_STATUS, "expect": "0x2", "mask": "0x3", "most_reads": MOST_READS}],
        "reads": reads,
        "deltas": [[M.REG_RUN_COUNT, 1]],
    }, want


def named_cases():
    rng = random.Random(BOARD_SEED ^ 0x5A5A)
    allreq = M.Case("BOARD_ALLREQ", [rng.randint(1, 15) for _ in range(8)], [0xFF] * 4096)
    ws = [rng.randint(1, 15) for _ in range(8)]
    single = M.Case("BOARD_SINGLE", ws, M.single_path_reqs(rng, ws, 4096))
    zreq = [rng.getrandbits(8) for _ in range(4096)]
    zero = M.Case("BOARD_ZERO", [0] * 8, zreq)
    return allreq, single, zero


def check_allreq(c):
    assert len(c.reqs) == 4096, "BOARD_ALLREQ: LEN != 4096"
    assert all(r == 0xFF for r in c.reqs), "BOARD_ALLREQ: a beat is not 0xFF"
    assert all(1 <= w <= 15 for w in c.weights), f"BOARD_ALLREQ: a weight is 0: {c.weights}"
    assert len(set(c.weights)) > 1, "BOARD_ALLREQ: weights not random"
    return {"len": 4096, "beats_0xFF": 4096, "weights": c.weights}


def check_single(c):
    L = len(c.reqs)
    assert L == 4096, "BOARD_SINGLE: LEN != 4096"
    assert all(M.popcount(r) <= 1 for r in c.reqs), "BOARD_SINGLE: a beat requests more than one path"
    assert all(1 <= w <= 15 for w in c.weights), f"BOARD_SINGLE: a weight is 0: {c.weights}"
    segs = runs_of(c.reqs)
    per = {}
    for v, n in segs:
        if v:
            i = v.bit_length() - 1
            d = per.setdefault(i, {"segments": 0, "le_weight": 0, "gt_weight": 0})
            d["segments"] += 1
            d["le_weight" if n <= c.weights[i] else "gt_weight"] += 1
    assert sorted(per) == list(range(8)), f"BOARD_SINGLE: paths seen {sorted(per)}"
    for i, d in per.items():
        assert d["segments"] >= 3 and d["le_weight"] >= 1 and d["gt_weight"] >= 1, f"BOARD_SINGLE: path {i}: {d}"
    idle_beats = sum(1 for r in c.reqs if r == 0)
    idle_between = sum(1 for k in range(1, len(segs) - 1) if segs[k][0] == 0)
    assert idle_beats > 0 and idle_between >= 8, f"BOARD_SINGLE: idle beats {idle_beats}, idle gaps {idle_between}"
    # 至少有若干处：同一路的段之后紧接着全无请求的拍，又紧接着另一路（全无请求结束一轮）
    adj = sum(1 for k in range(len(segs) - 1) if segs[k][0] and segs[k + 1][0] and segs[k][0] != segs[k + 1][0])
    return {"len": L, "weights": c.weights, "per_path": {str(i): per[i] for i in range(8)},
            "idle_beats": idle_beats, "idle_gaps": idle_between, "path_changes_without_gap": adj}


def check_zero(c, want):
    assert len(c.reqs) == 4096, "BOARD_ZERO: LEN != 4096"
    assert all(w == 0 for w in c.weights), "BOARD_ZERO: a weight is not 0"
    nz = sum(1 for r in c.reqs if r)
    assert nz > 0, "BOARD_ZERO: all requests are 0"
    assert all(g == 0 for g in want), "BOARD_ZERO: model grants something"
    return {"len": 4096, "nonzero_req_beats": nz, "req_density": round(sum(M.popcount(r) for r in c.reqs) / (8 * 4096), 4)}


def verify_file(doc):
    """从文件本身重放：按 writes 还原权重、LEN、请求，跑模型，和 reads 的期望逐项比对；统计 GRANT 读个数。"""
    n_grant_reads = 0
    for g in doc["groups"]:
        regs = {}
        for a, v in g["writes"]:
            regs[a] = int(v, 16)
        assert g["writes"][-1] == [M.REG_CTRL, "0x1"], g["id"]
        L = regs[M.REG_LEN]
        assert 1 <= L <= 4096, g["id"]
        ww = regs[M.REG_WEIGHTS]
        w = [(ww >> (4 * i)) & 0xF for i in range(8)]
        nw = M.nwords(L)
        reqs = M.unpack_beats([regs[M.REQ_BASE + k] for k in range(nw)], L)
        assert all((M.REQ_BASE + k) in regs for k in range(nw)), g["id"]
        want = M.arbitrate(w, reqs)
        gw = M.req_words(want)
        rd = g["reads"]
        assert len(rd) == nw + 2, g["id"]
        for k in range(nw):
            e = rd[k]
            assert e[0] == M.GRANT_BASE + k and int(e[1], 16) == gw[k], (g["id"], k)
            if len(e) == 3:
                assert k == nw - 1 and L % 8 and int(e[2], 16) == M.last_word_mask(L), (g["id"], k)
            else:
                assert k < nw - 1 or L % 8 == 0, (g["id"], k)
            n_grant_reads += 1
        assert rd[nw] == [M.REG_LAST_GRANTS, hx(sum(1 for x in want if x))], g["id"]
        assert rd[nw + 1] == [M.REG_STATUS, "0x2"], g["id"]
        assert g["deltas"] == [[M.REG_RUN_COUNT, 1]], g["id"]
        p = g["poll"]
        assert len(p) == 1 and p[0]["register"] == 2 and p[0]["mask"] == "0x3" and p[0]["expect"] == "0x2" \
            and p[0]["most_reads"] >= 8192, g["id"]
    return n_grant_reads


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "board_vectors.json")
    groups = []
    stats = {"groups": {}, "len": {}}
    expected_grant_reads = 0

    rand = M.func_cases(n=N_RANDOM, seed=BOARD_SEED, prefix="RAND")
    dens = []
    for c in rand:
        g, want = group(c.name, c)
        groups.append(g)
        expected_grant_reads += M.nwords(len(c.reqs))
        dens.append(sum(M.popcount(r) for r in c.reqs) / (8 * len(c.reqs)))
    assert len(rand) >= 256 and all(len(c.reqs) == 4096 for c in rand)
    assert min(dens) < 0.15 and max(dens) > 0.85, f"random densities {min(dens)}..{max(dens)}"
    assert sum(1 for c in rand if 0 in c.weights) >= 50, "few random groups with a zero weight"
    stats["random"] = {
        "groups": len(rand), "len": 4096,
        "density_min": round(min(dens), 4), "density_max": round(max(dens), 4),
        "density_bins": {f"{b / 10:.1f}-{(b + 1) / 10:.1f}": sum(1 for d in dens if b / 10 <= d < (b + 1) / 10) for b in range(10)},
        "groups_with_zero_weight": sum(1 for c in rand if 0 in c.weights),
        "model": M.describe(rand),
    }

    allreq, single, zero = named_cases()
    named_stats = {}
    for c in (allreq, single, zero):
        g, want = group(c.name, c)
        groups.append(g)
        expected_grant_reads += M.nwords(len(c.reqs))
        if c is allreq:
            named_stats[c.name] = check_allreq(c)
            assert any(want) and all(want), "BOARD_ALLREQ: a beat without a grant"
        elif c is single:
            named_stats[c.name] = check_single(c)
        else:
            named_stats[c.name] = check_zero(c, want)
            assert g["reads"][-2] == [M.REG_LAST_GRANTS, "0x0"]
    stats["named"] = named_stats

    corner = M.corner_cases()
    for c in corner:
        g, _ = group("CORNER_" + c.name.upper(), c)
        groups.append(g)
        expected_grant_reads += M.nwords(len(c.reqs))
    clens = sorted({len(c.reqs) for c in corner})
    assert 1 in clens and 1024 in clens and 4096 in clens, clens
    kinds = {}
    for c in corner:
        kinds[c.kind] = kinds.get(c.kind, 0) + 1
    stats["corner"] = {"groups": len(corner), "kinds": kinds, "lens": clens}

    ids = [g["id"] for g in groups]
    assert len(set(ids)) == len(ids), "duplicate group ids"
    for nm in ("BOARD_ALLREQ", "BOARD_SINGLE", "BOARD_ZERO"):
        assert ids.count(nm) == 1, nm
    assert len(groups) >= 270, len(groups)

    doc = {"runs": 3, "groups": groups, "status": {"STATUS": M.REG_STATUS, "RUN_COUNT": M.REG_RUN_COUNT,
                                                   "LAST_GRANTS": M.REG_LAST_GRANTS}}
    n_grant = verify_file(doc)
    assert n_grant == expected_grant_reads, (n_grant, expected_grant_reads)

    lens = {}
    for g in groups:
        L = int(g["writes"][1][1], 16)
        lens[L] = lens.get(L, 0) + 1
    acc = sum(len(g["writes"]) + len(g["reads"]) + 2 for g in groups)   # + delta 的前后两次读，poll 另计
    stats["groups"] = {"total": len(groups), "random": len(rand), "named": 3, "corner": len(corner)}
    stats["len"] = {str(k): v for k, v in sorted(lens.items())}
    stats["grant_reads"] = n_grant
    stats["accesses_per_run_without_polls"] = acc
    stats["most_reads"] = MOST_READS

    with open(out_path, "w") as f:
        f.write('{"runs": 3, "status": ' + json.dumps(doc["status"]) + ', "groups": [\n')
        f.write(",\n".join(json.dumps(g, separators=(",", ":")) for g in groups))
        f.write("\n]}\n")
    with open(os.path.join(os.path.dirname(out_path), "board_vectors_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, ensure_ascii=False)
    print(json.dumps({k: stats[k] for k in ("groups", "len", "grant_reads", "accesses_per_run_without_polls")}))


if __name__ == "__main__":
    main()
