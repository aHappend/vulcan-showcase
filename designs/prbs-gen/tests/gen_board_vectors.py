"""生成 tests/board_vectors.json（合同 BOARD、REPLAY；spec 第 8 节）。

用法：python3 tests/gen_board_vectors.py tests/board_vectors.json

组：
- gen_prbs<n>_<g>：每种多项式 16 组 × 512 个字 = 8,192 个连续字（从种子全 1 起，第一个字是合同锚点），
  每组写 GEN_SEED = 参考模型在这一段开头的状态（自带前提，3 遍之间不复位也一样），读 CAP[0..511] 逐位比较。
- zero_prbs<n>：种子全 0 的常数输出（SEED_ZERO 在板上的一次演示）。
- inj_prbs<n>_<g>：每种多项式 250 组注入：发生器和检查器同多项式、随机非零种子，CHK_CFG（RESYNC）、CMD 清计数/清表/清标志，
  1..64 项、k ≥ 4、每项 1..16 位、每字合并后 1..16 位（有的项同字），读 ERR_CNT = 合并位数之和、CHK_WORDS = N−2、STATUS lock。
每组的写里 WALK_N 是最后一个写；读之前 poll STATUS（mask 0x3，expect 0x2）。期望值由 prbs_model.Mirror 算出。
生成器自己统计并断言规模和每条约束（knowledge:orders/20261225-77e338/lead.md：坏法覆盖要由生成器自己统计和断言）。
"""
import json
import random
import sys

from prbs_model import (Mirror, words_from, popcount, smask, nbits, NAMES, ANCHORS, M64, M32, SEED_MASK,
                        ID, ID_VALUE, GEN_CFG, GEN_SEED, GEN_STATE, WALK_N, GEN_WORDS, STATUS, CMD, CHK_CFG, ERR_CNT,
                        CHK_WORDS, CAP_COUNT, INJ_K, INJ_MASK, CAP, CAPX, CMD_CLR_CNT, CMD_INJ_CLEAR, CMD_CLR_FLAGS,
                        ST_DONE, ST_LOCK)

V = 1 << 32
GEN_GROUPS = 16
GEN_WORDS_PER = 512
INJ_GROUPS = 250
POLL = {"register": STATUS, "expect": "0x2", "mask": "0x3", "most_reads": 1000}
STATUS_REGS = {"STATUS": STATUS, "GEN_WORDS": GEN_WORDS, "GEN_STATE": GEN_STATE, "ERR_CNT": ERR_CNT,
               "CHK_WORDS": CHK_WORDS, "CAP_COUNT": CAP_COUNT}


def rand_mask(rng, bits):
    m = 0
    for b in rng.sample(range(64), bits):
        m |= 1 << b
    return m


def hx(v):
    return f"0x{v:x}"


def build(seed=20261226):
    rng = random.Random(seed)
    groups = []  # (id, writes[(a,v)], reads[addrs], meta)
    stats = {p: {"gen_words": 0, "inj_groups": 0, "entries": [], "merged_bits": [], "total_bits": [], "kmin": 1 << 40,
                 "n": [], "merges": 0, "k_ge_512": 0} for p in range(4)}
    for p in range(4):
        n = nbits(p)
        state = smask(p)
        seq = []
        for g in range(GEN_GROUPS):
            seed_w = SEED_MASK if g == 0 else state
            ws, state = words_from(p, state, GEN_WORDS_PER)
            seq += ws
            writes = [(GEN_CFG, p), (GEN_SEED, seed_w), (CHK_CFG, p), (CMD, CMD_CLR_CNT | CMD_INJ_CLEAR | CMD_CLR_FLAGS),
                      (WALK_N, GEN_WORDS_PER)]
            reads = [CAP + i for i in range(GEN_WORDS_PER)] + [GEN_STATE, GEN_WORDS, CAP_COUNT, ERR_CNT, CHK_WORDS,
                                                             STATUS, WALK_N, ID]
            groups.append((f"gen_prbs{n}_{g:02d}", writes, reads, {"kind": "gen", "p": p}))
        # 8,192 个连续字从种子全 1 起：第一个字是锚点，参考模型一次生成整段再与分组拼接比较
        whole, _ = words_from(p, smask(p), GEN_GROUPS * GEN_WORDS_PER)
        assert whole == seq and whole[0] == ANCHORS[p]
        stats[p]["gen_words"] = len(seq)
    for p in range(4):
        n = nbits(p)
        writes = [(GEN_CFG, p), (GEN_SEED, 0), (CHK_CFG, p), (CMD, CMD_CLR_CNT | CMD_INJ_CLEAR | CMD_CLR_FLAGS), (WALK_N, 100 + 50 * p)]
        reads = [CAP + i for i in range(64)] + [GEN_STATE, GEN_WORDS, CAP_COUNT, ERR_CNT, CHK_WORDS, STATUS]
        groups.append((f"zero_prbs{n}", writes, reads, {"kind": "zero", "p": p}))
    for p in range(4):
        n = nbits(p)
        for g in range(INJ_GROUPS):
            m = rng.randint(1, 64) if g >= 4 else (1, 64, 2, 63)[g]
            walk_n = rng.choice([rng.randint(max(68, m + 8), 600), rng.randint(max(68, m + 8), 2048)])
            per_word = {}
            entries = []
            while len(entries) < m:
                if per_word and rng.random() < 0.12:
                    k = rng.choice(list(per_word))
                else:
                    k = rng.randrange(4, walk_n)
                    if k in per_word:
                        continue
                bits = rng.randint(1, 16)
                mask = rand_mask(rng, bits)
                merged = per_word.get(k, 0) ^ mask
                if not 1 <= popcount(merged) <= 16:
                    continue
                if k in per_word:
                    stats[p]["merges"] += 1
                per_word[k] = merged
                entries.append((k, mask))
            seed_g = rng.getrandbits(31)
            while not seed_g & smask(p):
                seed_g = rng.getrandbits(31)
            writes = [(GEN_CFG, p), (GEN_SEED, seed_g), (CHK_CFG, p), (CMD, CMD_CLR_CNT | CMD_INJ_CLEAR | CMD_CLR_FLAGS)]
            for e, (k, mask) in enumerate(entries):
                writes += [(INJ_K + e, V | k), (INJ_MASK + e, mask)]
            writes.append((WALK_N, walk_n))
            capx = sorted(k for k in per_word if k < 512)[:4]
            reads = [ERR_CNT, CHK_WORDS, STATUS, GEN_STATE, GEN_WORDS] + [CAPX + k for k in capx] + [CAP + k for k in capx[:1]]
            groups.append((f"inj_prbs{n}_{g:03d}", writes, reads, {"kind": "inj", "p": p, "entries": entries,
                                                                    "per_word": per_word, "n": walk_n}))
            s = stats[p]
            s["inj_groups"] += 1
            s["entries"].append(m)
            s["merged_bits"] += [popcount(v) for v in per_word.values()]
            s["total_bits"].append(sum(popcount(v) for v in per_word.values()))
            s["kmin"] = min(s["kmin"], min(per_word))
            s["n"].append(walk_n)
            s["k_ge_512"] += sum(1 for k in per_word if k >= 512)
    return groups, stats


def expectations(groups, mirror):
    """把各组依次放到镜像上，得到每组每个读的期望值。"""
    out = []
    for gid, writes, reads, meta in groups:
        for a, v in writes:
            if a == WALK_N:
                mirror.walk(v)
            else:
                mirror.write(a, v)
        exp = [(a, mirror.reg(a)) for a in reads]
        out.append(exp)
        st = mirror.status()
        if meta["kind"] in ("gen", "inj"):
            assert st == ST_DONE | ST_LOCK, (gid, hex(st))
            assert mirror.chk.words == mirror.gen_words - 2
        if meta["kind"] == "inj":
            assert mirror.chk.err == sum(popcount(v) for v in meta["per_word"].values()), gid
            assert mirror.merged(meta["n"]) == meta["per_word"], gid
        if meta["kind"] == "zero":
            assert st == ST_DONE and mirror.chk.words == 0 and mirror.state == 0, gid
    return out


def main(path):
    groups, stats = build()
    # 各组自带前提：从复位状态和从跑完一遍之后的状态出发，期望完全相同（3 遍之间不复位）
    m = Mirror()
    exp1 = expectations(groups, m)
    exp2 = expectations(groups, m)
    assert exp1 == exp2, "某组依赖前面的组留下的状态"
    # 规模与约束（合同 BOARD 和 Assumptions、spec 第 8 节）
    for p in range(4):
        s = stats[p]
        assert s["gen_words"] >= 8192, (p, s["gen_words"])
        assert s["inj_groups"] == 250
        assert all(1 <= x <= 64 for x in s["entries"]) and min(s["entries"]) == 1 and max(s["entries"]) == 64
        assert all(1 <= x <= 16 for x in s["merged_bits"]) and max(s["merged_bits"]) == 16
        assert all(x >= 1 for x in s["total_bits"])
        assert s["kmin"] >= 4
    last = {}
    out_groups = []
    for (gid, writes, reads, meta), exp in zip(groups, exp1):
        assert writes[-1][0] == WALK_N and all(a != WALK_N for a, _ in writes[:-1]), gid
        for a, v in writes:
            if meta["kind"] == "inj" and a == INJ_MASK:
                pass
        for a, v in writes:
            if INJ_MASK <= a < INJ_MASK + 64:
                assert 1 <= popcount(v) <= 16, gid
            if INJ_K <= a < INJ_K + 64:
                assert v >> 32 == 1 and (v & M32) >= 4, gid
        # 能失败：至少一个读的期望不是 0、不是全 1，也不等于之前的组最后一次对这个寄存器的期望
        assert any(v not in (0, M64) and last.get(a) != v for a, v in exp), gid
        for a, v in exp:
            last[a] = v
        out_groups.append({"id": gid, "writes": [[a, hx(v)] for a, v in writes], "poll": [dict(POLL)],
                           "reads": [[a, hx(v)] for a, v in exp]})
    doc = {"runs": 3, "groups": out_groups, "status": STATUS_REGS}
    with open(path, "w") as f:
        json.dump(doc, f, separators=(",", ":"))
    accesses = sum(len(g["writes"]) + len(g["reads"]) for g in out_groups)
    unread_status = sum(sum(1 for r in STATUS_REGS.values() if r not in {a for a, _ in g["reads"]}) for g in out_groups)
    print(f"groups {len(out_groups)}  (gen {sum(1 for g in out_groups if g['id'].startswith('gen'))}, "
          f"zero 4, inj {sum(1 for g in out_groups if g['id'].startswith('inj'))})")
    print(f"accesses per run without polls: {accesses} writes+reads; status reads not in group reads: {unread_status}")
    for p in range(4):
        s = stats[p]
        print(f"{NAMES[p]}: consecutive words {s['gen_words']}, inj groups {s['inj_groups']}, entries {min(s['entries'])}..{max(s['entries'])}"
              f" (mean {sum(s['entries']) / len(s['entries']):.1f}), merged bits/word {min(s['merged_bits'])}..{max(s['merged_bits'])},"
              f" total bits/group {min(s['total_bits'])}..{max(s['total_bits'])}, k min {s['kmin']}, merges {s['merges']},"
              f" k>=512 {s['k_ge_512']}, N {min(s['n'])}..{max(s['n'])}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "tests/board_vectors.json")
