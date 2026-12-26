"""生成 tests/board_vectors.json（pwm3_dt 板测，spec 第 6 节）。

python3 tests/gen_board_vectors.py [--groups N] [--out tests/board_vectors.json] [--draft]

每组：
  写   fresh：CTRL=0（停止），PERIOD、CMP0..2、DEAD，CLEAR=0b10（预约清零），CTRL=EN(|ESTOP)
       mid  ：运行中写 PERIOD、CMP0..2、DEAD（随机顺序），CLEAR=0b10，CTRL=EN(|ESTOP)
  读   W 个互不相同的 WAIT 索引（期望 = 索引本身；每次至少 961 拍），再读回读和统计。
期望值：从组开始的状态出发，用参考模型在多种“组间间隔 / 写入落点 / 访问间隔”下各算一次，
另加一种在读统计前多等很久的情形；全部一致才比对，否则（只允许 MINGAP）放进 observe。
MINGAP 只在 spec 6 的条件（该对稳态下两边每周期都打开、组末不在急停）下比对，期望 = 新 D。
"""
import argparse
import copy
import hashlib
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pwm3_model import (Top, ID, ID_VALUE, CTRL, PERIOD, CMP0, CMP1, CMP2, DEAD, CLEAR, HCNT0, LCNT0,  # noqa: E402
                        MINGAP0, OVERLAP0, STATUS, PERIODS, ACT_PD, ACT_CMP, WAIT0, WAIT_N, WAIT_LATENCY)

ALL1 = (1 << 64) - 1
STATUS_REGS = {"STATUS": STATUS, "PERIODS": PERIODS, "ACT_PD": ACT_PD}
G0_CMP2 = 0x1234          # 第 0 组写回读的值（其他组不用它）


def hx(v):
    return "0x%x" % v


def pe(P):
    return P or 1


# ------------------------------------------------------------------ 组的配置
class Gen:
    def __init__(self, seed):
        self.rng = random.Random(seed)

    def P(self):
        r, u = self.rng, self.rng.random()
        if u < 0.40:
            return r.randint(1, 64)
        if u < 0.65:
            return r.randint(65, 1000)
        if u < 0.85:
            return r.randint(1001, 8000)
        if u < 0.95:
            return r.randint(8001, 30000)
        return r.randint(30001, 65535)

    def D(self):
        r = self.rng
        if r.random() < 0.25:
            return r.choice([0, 1, 2, 254, 255])
        return r.randint(0, 255)

    def C(self, P, D):
        r, Pe = self.rng, pe(P)
        u = r.random()
        if u < 0.08:
            c = 0
        elif u < 0.14:
            c = Pe - 1
        elif u < 0.20:
            c = P
        elif u < 0.24:
            c = r.randint(Pe + 1, 65535) if Pe < 65535 else 65535
        elif u < 0.26:
            c = 65535
        elif u < 0.29:
            c = D // 2 + r.choice([0, 1])            # 2C = D 或 D-1 / D+1 附近
        elif u < 0.32:
            c = Pe - (D // 2) - r.choice([0, 1])     # 2(P-C) = D 附近
        else:
            c = r.randint(1, max(1, Pe - 1))
        return max(0, min(65535, c))


def directed():
    """边界情形清单（spec 第 6 节）：(kind, P, (C0,C1,C2), D, ctrl, 说明)。"""
    L = []
    for D in (0, 1, 254, 255):
        L.append(("fresh", 300, (150, 128, 172), D, 1, f"D={D}"))
        L.append(("mid", 301, (150, 129, 172), D, 1, f"中途改为 D={D}"))
    L += [
        ("fresh", 50, (0, 49, 50), 4, 1, "C=0, C=P-1, C=P"),
        ("fresh", 50, (51, 65535, 25), 4, 1, "C>P, C=65535"),
        ("mid", 51, (0, 50, 51), 3, 1, "中途改为 C=0, C=P-1, C=P"),
        ("mid", 52, (53, 1000, 26), 5, 1, "中途改为 C>P"),
        ("fresh", 1, (0, 1, 2), 0, 1, "P=1 D=0"),
        ("fresh", 1, (0, 1, 2), 1, 1, "P=1 D=1"),
        ("fresh", 1, (0, 1, 2), 5, 1, "P=1 D=5（合同例）"),
        ("fresh", 1, (0, 1, 2), 255, 1, "P=1 D=255"),
        ("mid", 1, (1, 0, 3), 2, 1, "中途改为 P=1"),
        ("fresh", 2, (0, 1, 2), 0, 1, "P=2 D=0"),
        ("fresh", 2, (1, 2, 3), 1, 1, "P=2 D=1"),
        ("fresh", 2, (1, 0, 2), 3, 1, "P=2 D=3"),
        ("mid", 2, (1, 1, 0), 0, 1, "中途改为 P=2"),
        ("fresh", 0, (0, 1, 5), 0, 1, "P=0 D=0"),
        ("fresh", 0, (1, 0, 2), 3, 1, "P=0 D=3"),
        ("mid", 0, (0, 1, 2), 1, 1, "中途改为 P=0"),
        ("fresh", 65535, (32768, 1, 65534), 255, 1, "P=65535 D=255"),
        ("fresh", 65535, (0, 65535, 100), 0, 1, "P=65535 C=0/65535 D=0"),
        ("mid", 65535, (32767, 65534, 2), 10, 1, "中途 P=65535 -> P=65535"),
        ("mid", 7, (3, 6, 1), 2, 1, "中途 P=65535 -> P=7"),
        ("mid", 65534, (30000, 65533, 129), 254, 1, "中途 P=7 -> P=65534"),
        ("fresh", 65000, (32500, 64999, 127), 254, 1, "P=65000"),
        ("fresh", 64000, (100, 63900, 32000), 77, 1, "P=64000"),
        ("mid", 62000, (31000, 1, 61999), 1, 1, "中途改为 P=62000"),
        ("fresh", 500, (50, 450, 250), 100, 1, "2C=D, 2(P-C)=D"),
        ("fresh", 500, (51, 449, 250), 101, 1, "2C=D+1, 2(P-C)=D+1"),
        ("mid", 501, (50, 451, 250), 100, 1, "中途改为 2C=D, 2(P-C)=D"),
        ("mid", 499, (51, 448, 249), 101, 1, "中途改为 2C=D+1, 2(P-C)=D+1"),
        ("fresh", 400, (127, 273, 200), 254, 1, "2C=D, 2(P-C)=D, D=254"),
        ("fresh", 400, (128, 272, 200), 255, 1, "2C=D+1, 2(P-C)=D+1, D=255"),
        ("fresh", 200, (60, 140, 100), 7, 3, "急停置位（启动即急停）"),
        ("mid", 200, (60, 140, 100), 7, 1, "清除急停，配置不变"),
        ("mid", 210, (61, 141, 101), 8, 3, "运行中急停 + 改配置"),
        ("mid", 90, (30, 60, 45), 3, 1, "清除急停并改配置"),
        ("mid", 90, (30, 60, 45), 3, 3, "运行中急停，配置不变"),
        ("mid", 91, (31, 61, 46), 4, 1, "清除急停 + 改配置"),
        ("fresh", 33, (5, 17, 30), 2, 1, "关闭使能再打开，三相不同"),
    ]
    return L


def classify(spec, prev_ctrl):
    kind, P, C, D, ctrl = spec[:5]
    Pe = pe(P)
    cats = []
    if D in (0, 1, 254, 255):
        cats.append(f"D={D}")
    for c in C:
        if c == 0:
            cats.append("C=0")
        if P >= 1 and c == P - 1:
            cats.append("C=P-1")
        if c == P:
            cats.append("C=P")
        if c > P:
            cats.append("C>P")
        if 0 < c < Pe:
            if 2 * c == D:
                cats.append("2C=D")
            if 2 * c == D + 1:
                cats.append("2C=D+1")
            if 2 * (Pe - c) == D:
                cats.append("2(P-C)=D")
            if 2 * (Pe - c) == D + 1:
                cats.append("2(P-C)=D+1")
    if P == 0:
        cats.append("P=0")
    if P == 1:
        cats.append("P=1")
    if P == 2:
        cats.append("P=2")
    if P >= 60000:
        cats.append("P>=60000")
    if ctrl == 3:
        cats.append("急停置位")
    if prev_ctrl == 3 and ctrl == 1:
        cats.append("急停清除后恢复")
    if kind == "fresh":
        cats.append("关闭使能再打开")
    if len(set(C)) == 3:
        cats.append("三相不同的C")
    if kind == "mid":
        cats.append("中途改配置")
    return sorted(set(cats))


def mingap_compared(P, c, D, ctrl):
    Pe = pe(P)
    return ctrl == 1 and 0 < c < Pe and 2 * c > D and 2 * (Pe - c) > D


# ------------------------------------------------------------------ 一组的施加（模型）
def group_writes(spec, rng):
    kind, P, C, D, ctrl = spec[:5]
    cfg = [(PERIOD, P), (CMP0, C[0]), (CMP1, C[1]), (CMP2, C[2]), (DEAD, D)]
    if kind == "mid":
        rng.shuffle(cfg)
        return cfg + [(CLEAR, 2), (CTRL, ctrl)]
    return [(CTRL, 0)] + cfg + [(CLEAR, 2), (CTRL, ctrl)]


STAT_READS = ([ID, CTRL, PERIOD, CMP0, CMP1, CMP2, DEAD, CLEAR]
              + [HCNT0 + k for k in range(3)] + [LCNT0 + k for k in range(3)]
              + [MINGAP0 + k for k in range(3)] + [OVERLAP0 + k for k in range(3)]
              + [STATUS, ACT_PD, ACT_CMP])


def apply(top, writes, W, gap, offset, extra, status_after=True):
    """在 top 上施加一组：offset 拍组间间隔，写，W 次 WAIT，extra 拍额外等待，读。返回 (读到的值, 用的拍数)。"""
    c0 = top.cycle
    top.idle(offset)
    for w in writes:
        top.edge(write=w)
        top.idle(gap())
    for j in range(W):
        top.edge(read=WAIT0 + j)
        top.idle(WAIT_LATENCY - 1 + gap())
    top.idle(extra)
    vals = {}
    for a in STAT_READS:
        vals[a] = top.edge(read=a)
        top.idle(gap())
    if status_after:
        for a in STATUS_REGS.values():
            top.edge(read=a)
            top.idle(gap())
    return vals, top.cycle - c0


def wait_count(Pe_cur, Pe_new, fresh):
    T = (0 if fresh else 2 * Pe_cur) + 4 * Pe_new + 64
    if 2 * Pe_new <= 300:
        T += 300 + 4 * Pe_new
    return -(-T // (WAIT_LATENCY + 1)) + 2


def scenarios(rng, Pe_old):
    """(名字, 组间间隔, 访问间隔函数)。"""
    per = 2 * Pe_old
    longoff = min(2_000_000, 300 * per + 20_000) + rng.randrange(per)
    return [
        ("g0", 0, lambda: 0),
        ("g16", rng.randrange(per), lambda: 16),
        ("host400", rng.randrange(per + 600), lambda: rng.randint(200, 600)),
        ("jitter", rng.randrange(per + 5000), lambda: rng.choice([0, 1, 3, rng.randint(0, 5000)])),
        ("g1500", 7 + rng.randrange(per), lambda: 1500),
        ("long", longoff, lambda: rng.randint(0, 2000)),
    ]


def solve_group(start, spec, prev_spec, rng):
    kind, P, C, D, ctrl = spec[:5]
    Pe_new = pe(P)
    Pe_old = pe(prev_spec[1]) if prev_spec else 1
    writes = group_writes(spec, rng)
    W = wait_count(max(Pe_old, Pe_new), Pe_new, kind == "fresh")
    while True:
        if W > WAIT_N:
            raise AssertionError(f"W={W} 超过 WAIT 窗口：spec={spec} prev={prev_spec} 不稳定："
                                 + "; ".join(f"{a:#x}: " + ",".join(f"{n}={v[a]:#x}" for n, v in results)
                                             for a in unstable))
        results = []
        for name, off, gap in scenarios(rng, Pe_old):
            vals, _ = apply(copy.deepcopy(start), writes, W, gap, off, 0)
            results.append((name, vals))
        # 在最快的情形下，读统计之前再多等很久：值必须不变（稳态）
        vals_late, _ = apply(copy.deepcopy(start), writes, W, lambda: 0, 0, 8 * Pe_new + 3000)
        results.append(("late", vals_late))
        for _, v in results:
            v[STATUS] &= 7          # STATUS 只比对 run/hold/预约位
        unstable = [a for a in STAT_READS
                    if a not in range(MINGAP0, MINGAP0 + 3)
                    and len({v[a] for _, v in results}) != 1]
        if not unstable:
            break
        W += 2
    reads, observe, notes = [], [], []
    for j in range(W):
        reads.append([WAIT0 + j, hx(WAIT0 + j)])
    for a in STAT_READS:
        vs = {v[a] for _, v in results}
        if MINGAP0 <= a < MINGAP0 + 3:
            i = a - MINGAP0
            if mingap_compared(P, C[i], D, ctrl):
                assert vs == {D}, f"MINGAP{i} 在比对条件下不等于新 D：{vs} spec={spec}"
                reads.append([a, hx(D)])
            else:
                observe.append(a)
                notes.append(f"MINGAP{i} observe ({sorted(vs)})")
            continue
        (v,) = vs
        if a == STATUS:
            reads.append([a, hx(v & 7), "0x7"])     # 只比对 run/hold/预约位；输出位只记录
        else:
            reads.append([a, hx(v)])
    # 名义推进（board_replay 的 spacing 16）
    nominal = copy.deepcopy(start)
    apply(nominal, writes, W, lambda: 16, 0, 0)
    return writes, reads, observe, W, nominal, results[0][1], notes


def build(n_groups, seed, draft=False):
    gen = Gen(seed)
    rng = random.Random(seed + 1)
    specs = []
    d = directed()
    n_rand = max(0, n_groups - len(d))
    # 随机组：约 1/3 中途改配置，约 6% 以急停结束
    kinds = ["mid"] * round(n_groups / 3 - sum(1 for s in d if s[0] == "mid"))
    kinds += ["fresh"] * (n_rand - len(kinds))
    rng.shuffle(kinds)
    rand_specs = []
    for k in kinds:
        P = gen.P()
        D = gen.D()
        C = tuple(gen.C(P, D) for _ in range(3))
        ctrl = 3 if rng.random() < 0.06 else 1
        rand_specs.append((k, P, C, D, ctrl, "随机"))
    # 定向组按“一个 fresh 加其后的 mid”成块，整块随机插入随机组之间（急停置位/清除的先后关系保持）；
    # 第 1 组必须是 fresh（各遍之间不复位）
    chunks = []
    for s in d:
        if s[0] == "fresh" or not chunks:
            chunks.append([s])
        else:
            chunks[-1].append(s)
    order = rand_specs[:]
    for ch in chunks:
        pos = rng.randrange(len(order) + 1)
        order[pos:pos] = ch
    order.insert(0, ("fresh", 100, (30, 0, 100), 5, 1, "合同的例子 P=100 C=30 D=5"))
    specs = order[:n_groups] if draft else order[:n_groups]

    top = Top()
    groups = []
    # 第 0 组：复位值（first，只在第 1 遍比对）+ CMP2 写回读
    reset_first = [[ID, hx(ID_VALUE)], [CTRL, "0x0"], [PERIOD, "0x3e8"], [DEAD, "0x10"], [CMP0, "0x0"],
                   [CMP1, "0x0"], [CLEAR, "0x0"]]
    reset_first += [[HCNT0 + k, "0x0"] for k in range(6)]
    reset_first += [[MINGAP0 + k, "0xffff"] for k in range(3)]
    reset_first += [[OVERLAP0 + k, "0x0"] for k in range(3)]
    reset_first += [[STATUS, "0x0"], [PERIODS, "0x0"], [ACT_PD, "0x0"], [ACT_CMP, "0x0"]]
    groups.append({"id": "board_0000", "about": "复位值（first，只在第 1 遍比对）；写 CMP2 并回读",
                   "writes": [[CMP2, hx(G0_CMP2)]], "reads": [[ID, hx(ID_VALUE)], [CMP2, hx(G0_CMP2)]],
                   "first": reset_first})
    top.edge(write=(CMP2, G0_CMP2))
    for a in [ID, CMP2] + [x[0] for x in reset_first if x[0] not in (ID,)]:
        top.idle(16)
        top.edge(read=a)
    top.idle(16)
    stats = {"mid": 0, "fresh": 0, "W": [], "cycles_nominal": 0, "accesses": 0, "mingap_observe": 0,
             "mingap_compared": 0, "cats": {}}
    prev = None
    prev_ctrl = 0
    for gi, spec in enumerate(specs, start=1):
        # mid 组要求上一组在运行（所有组都以 EN=1 结束）
        assert spec[0] == "fresh" or prev is not None
        c0 = top.cycle
        writes, reads, observe, W, top_next, _, notes = solve_group(top, spec, prev, rng)
        gid = "board_%04d" % gi
        cats = classify(spec, prev_ctrl)
        for c in cats:
            stats["cats"].setdefault(c, []).append(gid)
        kind, P, C, D, ctrl = spec[:5]
        about = (f"{'中途改配置' if kind == 'mid' else '停止后重新启动'} P={P} C={C[0]},{C[1]},{C[2]} D={D} "
                 f"CTRL={ctrl}；{spec[5]}；W={W}")
        g = {"id": gid, "about": about, "writes": [[a, hx(v)] for a, v in writes], "reads": reads}
        if observe:
            g["observe"] = observe
        groups.append(g)
        stats[kind] += 1
        stats["W"].append(W)
        stats["mingap_observe"] += len(observe)
        stats["mingap_compared"] += 3 - len(observe)
        stats["accesses"] += len(writes) + len(reads) + len(observe) + len(STATUS_REGS)
        top = top_next
        stats["cycles_nominal"] += top.cycle - c0
        prev, prev_ctrl = spec, ctrl
    return groups, stats


def can_fail_check(groups, runs):
    """每组至少有一个精确比对的读，其期望 ∉ {0, 全 1, 该索引上一次的期望}（含跨遍）。"""
    last = {}
    bad = []
    for run in range(runs):
        for g in groups:
            ok = False
            for r in g["reads"] + (g.get("first", []) if run == 0 else []):
                a, v = r[0], int(r[1], 16)
                mask = int(r[2], 16) if len(r) > 2 else ALL1
                if (v & mask) not in (0, ALL1 & mask) and last.get(a) != v:
                    ok = True
            for r in g["reads"]:
                last[r[0]] = int(r[1], 16)
            if not ok:
                bad.append((run, g["id"]))
    return bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--groups", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=20261225)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "board_vectors.json"))
    ap.add_argument("--draft", action="store_true", help="只取前 N 组（草稿）")
    ap.add_argument("--runs", type=int, default=3)
    a = ap.parse_args()
    groups, st = build(a.groups, a.seed, a.draft)
    bad = can_fail_check(groups, a.runs)
    assert not bad, f"这些组在“读数不变”的板子上也会通过：{bad[:10]}"
    for c in ("D=0", "D=1", "D=254", "D=255", "C=0", "C=P-1", "C=P", "C>P", "P=1", "P=2", "P>=60000",
              "2C=D", "2C=D+1", "2(P-C)=D", "2(P-C)=D+1", "P=0", "急停置位", "急停清除后恢复",
              "关闭使能再打开", "三相不同的C", "中途改配置"):
        if not a.draft:
            assert st["cats"].get(c), f"边界情形 {c} 没有组"
    vec = {"runs": a.runs, "groups": groups, "status": STATUS_REGS}
    text = json.dumps(vec, ensure_ascii=False, separators=(",", ":"))
    with open(a.out, "w") as f:
        f.write(text)
    sha = hashlib.sha256(text.encode()).hexdigest()
    n = len(groups) - 1
    Ws = st["W"]
    summ = {
        "file": os.path.basename(a.out), "sha256": sha, "groups": len(groups), "pwm_groups": n,
        "mid_run_groups": st["mid"], "fresh_groups": st["fresh"], "mid_share": round(st["mid"] / n, 3),
        "W_min": min(Ws), "W_max": max(Ws), "W_sum": sum(Ws),
        "nominal_cycles_per_run_spacing16": st["cycles_nominal"], "accesses_per_run": st["accesses"],
        "mingap_compared": st["mingap_compared"], "mingap_observed": st["mingap_observe"],
        "categories": {k: {"count": len(v), "groups": v[:12]} for k, v in sorted(st["cats"].items())},
    }
    with open(os.path.splitext(a.out)[0] + "_summary.json", "w") as f:
        json.dump(summ, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in summ.items() if k != "categories"}, ensure_ascii=False))
    for k, v in sorted(st["cats"].items()):
        print(f"  {k}: {len(v)}  e.g. {v[:6]}")


if __name__ == "__main__":
    main()
