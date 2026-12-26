#!/usr/bin/env python3
"""生成 movavg 的板测向量 tests/board_vectors.json（spec/architecture.md §8，合同的设计规则）。

用法：python3 tests/gen_board_vectors.py [输出路径]（默认 tests/board_vectors.json）。固定种子，输出逐字节可重现。

每组：writes = CTRL←0x1（清空）、N←初始 N、样本写（WCHG 组中间插入改 N 的写）；
poll STATUS mask 0x7FF expect = 本组样本数（READY），most_reads 64；
reads = 每个样本的 OUT 一次（全位期望：VALID、SEQ、n、平均值、0 位），最后读一次 STATUS（READY=0、OCC=0、
HIST=min(样本数,256)、标志 0，全位）；deltas：ACCEPTED +样本数、POPPED +样本数。
生成后打印并断言组成规则，用独立的直接求和模型核对每个期望，并把整份文件按板测工具的顺序在逐沿模型上重放 3 遍。
"""
import hashlib
import json
import os
import random
import sys
from fractions import Fraction

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from movavg_ref import (RefFilter, BusChecker, REG_CTRL, REG_N, REG_SAMPLE, REG_OUT, REG_STATUS, REG_DROP,
                        REG_ACC, REG_POP, CTRL_CLEAR_HIST, M64, status_word, s16, gen_rand, gen_alt, gen_step,
                        selfcheck_rounding, round_avg_fraction)

SEED = 20261226
RUNS = 3
MOST_READS = 64
STATUS_REGS = {"N": REG_N, "STATUS": REG_STATUS, "DROP_COUNT": REG_DROP, "ACCEPTED": REG_ACC, "POPPED": REG_POP}

N_RAND = 800
N_CONST = 45          # MAX、MIN、ALT、STEP 各
N_WCHG_EACH = 60      # GROW、SHRINK、MULTI、SHRINK_GROW 各
SPECIAL_N = [1, 2, 3, 4, 8, 16, 64, 128, 129, 200, 254, 255, 256]


def hx(v):
    return "0x%x" % (v & M64)


def length(rng, big):
    if big == "1024":
        return 1024
    if big == "512":
        return rng.randint(400, 700)
    return rng.randint(256, 300)


def make_plan(rng):
    """每组：类别、id 的子类、写入事件表 [("N", v) | ("S", x)]。"""
    groups = []
    # RAND：N 按 1..256 的打乱排列循环，长度多数 256..300，少数 1024 和 400..700
    perm = []
    while len(perm) < N_RAND:
        p = list(range(1, 257))
        rng.shuffle(p)
        perm += p
    for i in range(N_RAND):
        N = perm[i]
        big = "1024" if i % 50 == 7 else ("512" if i % 25 == 3 else "")
        k = length(rng, big)
        flav = ("uniform", "edges", "small", "mix")[i % 4]
        xs = gen_rand(rng, k, flav)
        groups.append(("RAND", flav.upper(), N, [("N", N)] + [("S", x) for x in xs]))
    # 常值类：N 含 SPECIAL_N（含 1、2、255、256），其余随机
    for cls in ("MAX", "MIN", "ALT", "STEP"):
        ns = SPECIAL_N + [rng.randint(1, 256) for _ in range(N_CONST - len(SPECIAL_N))]
        rng.shuffle(ns)
        for j, N in enumerate(ns):
            k = length(rng, "1024" if j == 5 else "")
            if cls == "MAX":
                xs, sub = [32767] * k, "ALL"
            elif cls == "MIN":
                xs, sub = [-32768] * k, "ALL"
            elif cls == "ALT":
                sub = ("ext", "ext_neg_first", "pair", "sym")[j % 4]
                xs = gen_alt(rng, k, sub)
            else:
                sub = ("min2max", "max2min", "rand", "multi")[j % 4]
                at = rng.randint(1, max(1, k - min(N, 256) - 1))
                xs = gen_step(rng, k, sub, at)
            groups.append((cls, sub.upper(), N, [("N", N)] + [("S", x) for x in xs]))
    # WCHG
    for sub in ("GROW", "SHRINK", "MULTI", "SHRINKGROW"):
        for j in range(N_WCHG_EACH):
            k = length(rng, "1024" if j % 20 == 9 else "")
            xs = gen_rand(rng, k, ("uniform", "mix", "edges")[j % 3])
            ev = []
            if sub == "GROW":
                n1 = rng.randint(1, 255) if j else 1
                n2 = rng.randint(n1 + 1, 256) if j != 1 else 256
                cut = rng.randint(1, k - 1)
                ev = [("N", n1)] + [("S", x) for x in xs[:cut]] + [("N", n2)] + [("S", x) for x in xs[cut:]]
            elif sub == "SHRINK":
                n1 = rng.randint(2, 256) if j else 256
                n2 = rng.randint(1, n1 - 1) if j else 1
                cut = rng.randint(1, k - 1)
                ev = [("N", n1)] + [("S", x) for x in xs[:cut]] + [("N", n2)] + [("S", x) for x in xs[cut:]]
            elif sub == "MULTI":
                changes = rng.randint(3, 8)
                cuts = sorted(rng.randint(1, k - 1) for _ in range(changes))
                if j % 6 == 0:
                    cuts[1] = cuts[0]          # 连着改两次（中间没有样本）
                ev = [("N", rng.choice((1, 2, 255, 256, rng.randint(1, 256))))]
                pos = 0
                for c in cuts:
                    ev += [("S", x) for x in xs[pos:c]]
                    ev.append(("N", rng.choice((1, 2, 255, 256, rng.randint(1, 256)))))
                    pos = c
                ev += [("S", x) for x in xs[pos:]]
            else:
                # 先缩小、再放大到超过缩小期间写入的样本数
                n1 = rng.randint(30, 256)
                k1 = rng.randint(n1 // 2, min(200, k - 40))
                n2 = rng.randint(1, 20)
                k2 = rng.randint(1, 30)
                n3 = rng.randint(max(n2, k2) + 1, 256)
                ev = ([("N", n1)] + [("S", x) for x in xs[:k1]] + [("N", n2)] +
                      [("S", x) for x in xs[k1:k1 + k2]] + [("N", n3)] + [("S", x) for x in xs[k1 + k2:]])
            groups.append(("WCHG", sub, ev[0][1], ev))
    return groups


def build_group(cls, sub, idx, ev, rng):
    f = RefFilter()
    writes = [[REG_CTRL, hx(CTRL_CLEAR_HIST)]]
    outs = []
    ns = []
    for kind, v in ev:
        if kind == "N":
            assert f.write_n(v)
            ns.append(v)
            writes.append([REG_N, hx(v)])
        else:
            d = v & 0xFFFF
            if cls in ("RAND", "WCHG") and rng.random() < 0.25:
                d |= rng.getrandbits(48) << 16          # [63:16] 忽略
            writes.append([REG_SAMPLE, hx(d)])
            outs.append(f.accept(v))
    k = len(outs)
    assert 256 <= k <= 1024
    if cls == "WCHG":
        nid = "N" + "_".join(str(n) for n in ns)
        if len(nid) > 40:
            nid = "N%d_%dchanges" % (ns[0], len(ns) - 1)
    else:
        nid = "N%d" % ns[0]
    gid = "%s_%s_%04d_%s" % (cls, sub, idx, nid)
    reads = [[REG_OUT, hx(w)] for w in outs]
    reads.append([REG_STATUS, hx(status_word(0, 0, min(k, 256), 0, 0))])
    g = {"id": gid, "writes": writes,
         "poll": [{"register": REG_STATUS, "expect": hx(k), "mask": "0x7ff", "most_reads": MOST_READS}],
         "reads": reads,
         "deltas": [[REG_ACC, k], [REG_POP, k]]}
    return g, ns, k


def independent_check(groups_ev):
    """独立模型：直接对最近 n 个样本求和，Fraction 舍入。"""
    for g, ev in groups_ev:
        N = 1
        hist = []
        out = []
        for kind, v in ev:
            if kind == "N":
                N = v
            else:
                hist.append(s16(v))
                n = min(N, len(hist))
                S = sum(hist[-n:])
                out.append((n, round_avg_fraction(S, n)))
        reads = [int(r[1], 16) for r in g["reads"] if r[0] == REG_OUT]
        assert len(reads) == len(out)
        for i, (w, (n, a)) in enumerate(zip(reads, out)):
            want = (1 << 63) | (i << 32) | (n << 16) | (a & 0xFFFF)
            assert w == want, (g["id"], i, hex(w), hex(want))


def replay(doc):
    """按板测工具的顺序（deltas 前读、writes、poll、reads、deltas/状态读）在逐沿模型上重放 RUNS 遍。"""
    chk = BusChecker()
    e = 100
    gap = 16
    for run in range(RUNS):
        for g in doc["groups"]:
            def rd(addr, got):
                nonlocal e
                chk.read(e, addr, got)
                e += gap
            before = {a: chk.acc if a == REG_ACC else chk.pop for a, _ in g["deltas"]}
            for a, d in g["writes"]:
                chk.write(e, a, int(d, 16))
                e += 1                      # 写后紧跟（posted）
            e += 200                        # poll 第一次读之前，输出都已算完（≤ 64 拍）
            p = g["poll"][0]
            rd(p["register"], status_word(int(p["expect"], 16), int(p["expect"], 16),
                                         chk.ref.hist, chk.ovf, chk.nerr))
            for a, v in g["reads"]:
                rd(a, int(v, 16))
            for a, dv in g["deltas"]:
                now = chk.acc if a == REG_ACC else chk.pop
                assert (now - before[a]) & M64 == dv, (g["id"], a)
            for name, a in doc["status"].items():
                want = {REG_N: chk.ref.N, REG_STATUS: None, REG_DROP: chk.drop, REG_ACC: chk.acc,
                        REG_POP: chk.pop}[a]
                if a == REG_STATUS:
                    want = status_word(0, 0, chk.ref.hist, chk.ovf, chk.nerr)
                rd(a, want)
    assert chk.n_dropped == 0 and chk.ovf == 0 and chk.nerr == 0
    return chk


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                  "board_vectors.json")
    assert selfcheck_rounding(random.Random(SEED), 20000)
    rng = random.Random(SEED)
    plan = make_plan(rng)
    rng.shuffle(plan)
    # 相邻两组（含最后一组与下一遍的第一组）的读不能全相同：同类常值组不相邻
    for _ in range(1000):
        bad = [i for i in range(len(plan)) if plan[i][0] == plan[(i + 1) % len(plan)][0] and plan[i][0] in ("MAX", "MIN")]
        if not bad:
            break
        i = bad[0]
        j = rng.randrange(len(plan))
        plan[(i + 1) % len(plan)], plan[j] = plan[j], plan[(i + 1) % len(plan)]
    groups = []
    gev = []
    counts = {}
    sub_counts = {}
    nset = set()
    nset_cls = {}
    samples = 0
    wchg_changes = []
    for idx, (cls, sub, N0, ev) in enumerate(plan):
        g, ns, k = build_group(cls, sub, idx, ev, rng)
        groups.append(g)
        gev.append((g, ev))
        counts[cls] = counts.get(cls, 0) + 1
        sub_counts[(cls, sub)] = sub_counts.get((cls, sub), 0) + 1
        nset.update(ns)
        nset_cls.setdefault(cls, set()).update(ns[:1])
        samples += k
        if cls == "WCHG":
            wchg_changes.append((sub, ns, ev))
    doc = {"runs": RUNS, "groups": groups, "status": STATUS_REGS}

    # ---- 组成规则（合同的设计规则、spec §8） ----
    ids = [g["id"] for g in groups]
    assert len(set(ids)) == len(ids)
    for g in groups:
        assert g["id"].split("_")[0] in ("RAND", "MAX", "MIN", "ALT", "STEP", "WCHG")
    assert counts["RAND"] >= 600, counts
    for cls in ("MAX", "MIN", "ALT", "STEP"):
        assert counts[cls] >= 40, counts
        assert {1, 2, 255, 256} <= nset_cls[cls] and len(nset_cls[cls]) >= 10, (cls, sorted(nset_cls[cls]))
    assert counts["WCHG"] >= 200
    grow = shrink = multi = sg = 0
    for sub, ns, ev in wchg_changes:
        if any(b > a for a, b in zip(ns, ns[1:])):
            grow += 1
        if any(b < a for a, b in zip(ns, ns[1:])):
            shrink += 1
        if len(ns) - 1 >= 3:
            multi += 1
        if sub == "SHRINKGROW":
            # 缩小期间写入的样本数 < 放大后的 N
            seg, i = [], 0
            cnt = 0
            for kind, v in ev[1:]:
                if kind == "N":
                    seg.append(cnt)
                    cnt = 0
                else:
                    cnt += 1
            assert ns[1] < ns[0] and ns[2] > ns[1] and ns[2] > seg[1], (ns, seg)
            sg += 1
    assert grow >= 50 and shrink >= 50 and multi >= 50 and sg >= 1, (grow, shrink, multi, sg)
    assert len(nset) >= 200 and 1 in nset and 256 in nset, len(nset)
    assert len(groups) >= 1200
    assert samples >= 300000
    compared = 0
    for g in groups:
        nout = sum(1 for r in g["reads"] if r[0] == REG_OUT)
        nsw = sum(1 for w in g["writes"] if w[0] == REG_SAMPLE)
        assert nout == nsw >= 256
        assert all(len(r) == 2 for r in g["reads"])          # 全位比较：没有掩码、没有 observe
        assert "observe" not in g and "first" not in g
        assert int(g["poll"][0]["expect"], 16) == nsw <= 1024
        outs = [r[1] for r in g["reads"] if r[0] == REG_OUT]
        assert len(set(outs)) >= 2                           # SEQ 递增：组内读数不全相同
        compared += nout
    # 相邻两组的读（按寄存器、按次序）不全相同，含末组与下一遍首组
    for i in range(len(groups)):
        a = groups[i]["reads"]
        b = groups[(i + 1) % len(groups)]["reads"]
        assert a != b, (groups[i]["id"], groups[(i + 1) % len(groups)]["id"])

    independent_check(gev)
    chk = replay(doc)

    text = json.dumps(doc, separators=(",", ":"))
    with open(out_path, "w") as fh:
        fh.write(text)
    sha = hashlib.sha256(text.encode()).hexdigest()
    writes = sum(len(g["writes"]) for g in groups)
    reads = sum(len(g["reads"]) for g in groups)
    print("groups %d: %s" % (len(groups), ", ".join("%s %d" % kv for kv in sorted(counts.items()))))
    print("  subclasses: %s" % ", ".join("%s_%s %d" % (c, s, n) for (c, s), n in sorted(sub_counts.items())))
    print("  WCHG: grows %d, shrinks %d, >=3 changes %d, shrink-then-grow %d" % (grow, shrink, multi, sg))
    for cls in ("MAX", "MIN", "ALT", "STEP"):
        print("  %s: %d distinct N, incl 1,2,255,256: %s" % (cls, len(nset_cls[cls]), sorted(nset_cls[cls])))
    print("distinct N over all groups: %d (min %d, max %d)" % (len(nset), min(nset), max(nset)))
    print("samples per run: %d (per group %d..%d); OUT reads compared in full per run: %d"
          % (samples, min(int(g["poll"][0]["expect"], 16) for g in groups),
             max(int(g["poll"][0]["expect"], 16) for g in groups), compared))
    print("accesses per run: writes %d, reads %d, poll reads counted at most_reads %d, delta reads %d, status reads %d"
          % (writes, reads, len(groups) * MOST_READS, len(groups) * 4, len(groups) * len(STATUS_REGS)))
    print("replay on the edge model: %d runs, %d reads checked" % (RUNS, chk.n_reads))
    print("wrote %s: %d bytes, sha256 %s" % (out_path, len(text), sha))


if __name__ == "__main__":
    main()
