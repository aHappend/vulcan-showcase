"""生成 freq_meter 的板测向量（spec/architecture.md 第 6 节），固定种子。

用法：
  python3 tests/gen_board_vectors.py            -> tests/board_vectors.json（完整）
  python3 tests/gen_board_vectors.py --draft    -> tests/lab/draft_vectors.json（草稿，几组，含最长组）

每个合法组：写 CFG_N..CFG_G、START=1；读 m = ceil((P+G+17)/1001)+2 个不同的 WAIT 索引（只记录）；
读 STATUS、COUNT、MAX_W、MIN_W（参考模型精确值）；deltas NUM_ACCEPTED +1、NUM_REJECTED +0、NUM_DONE +1。
非法组：写越界配置、START；读 STATUS（ERR=1，DONE/NOPULSE 保持）、COUNT、MAX_W、MIN_W（保持上一次结果）；
deltas NUM_REJECTED +1、其余 +0。
"""
import json
import math
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fm_model as fm  # noqa: E402

ID_VALUE = 0x4652_4551_4D54_5231
CFG_N, CFG_H, CFG_H2, CFG_P, CFG_G = 0x20, 0x21, 0x22, 0x23, 0x24
START, STATUS, COUNT, MAX_W, MIN_W = 0x28, 0x29, 0x2A, 0x2B, 0x2C
NUM_ACC, NUM_REJ, NUM_DONE = 0x30, 0x31, 0x32
WAIT0 = 0x8000
WAIT_N = 0x8000
SEED = 20261225
NMAX, GMAX = fm.N_MAX, fm.G_MAX


def hx(v):
    return "0x%x" % (v & fm.MASK64)


def wait_count(P, G):
    return math.ceil((P + G + 17) / 1001) + 2


class Gen:
    def __init__(self):
        self.groups = []
        self.ids = set()
        self.last = None          # (count, max, min, nopulse) of the last accepted measurement
        self.done = 0             # DONE bit as the design should hold it
        self.accesses = []        # (id, writes, reads) as counted here
        self.stats = {"legal": 0, "illegal": 0, "random": 0}

    def _id(self, gid):
        assert gid not in self.ids, gid
        self.ids.add(gid)
        return gid

    def reset_group(self):
        # 复位值组在 do-nothing 板（still）上也会通过，不能失败（[engine job]、-084be006），
        # 所以不放进板测：复位值由仿真（每个测试开头）证明。ID 读并到第一个合法组的 reads 里。
        self.want_id = True

    def legal_group(self, gid, cfg, kind="legal"):
        N, H, H2, P, G = cfg
        assert fm.legal(*cfg), (gid, cfg)
        cnt, mx, mn, nop = fm.measure(*cfg)
        if P + G <= 300_000:
            assert fm.measure_cycles(*cfg) == (cnt, mx, mn, nop), (gid, cfg)
        m = wait_count(P, G)
        assert m <= WAIT_N
        writes = [[CFG_N, hx(N)], [CFG_H, hx(H)], [CFG_H2, hx(H2)], [CFG_P, hx(P)], [CFG_G, hx(G)],
                  [START, "0x1"]]
        reads = [[WAIT0 + j, "0x0", [{"mask": "0x1", "values": ["0x0", "0x1"]}]] for j in range(m)]
        reads += [[STATUS, hx(0x2 | (nop << 3))], [COUNT, hx(cnt)], [MAX_W, hx(mx)], [MIN_W, hx(mn)]]
        if getattr(self, "want_id", False):
            reads.append([0, hx(ID_VALUE)])
            self.want_id = False
        g = {"id": self._id(gid), "writes": writes, "reads": reads,
             "deltas": [[NUM_ACC, 1], [NUM_REJ, 0], [NUM_DONE, 1]]}
        self.groups.append(g)
        self.last = (cnt, mx, mn, nop)
        self.done = 1
        self.stats["legal"] += 1
        if kind == "random":
            self.stats["random"] += 1
        self.accesses.append((gid, len(writes), len(reads) + 3))
        return g

    def illegal_group(self, gid, cfg):
        assert not fm.legal(*cfg), (gid, cfg)
        assert self.last is not None and self.last[0] != 0, "非法组前一组的结果要非零"
        cnt, mx, mn, nop = self.last
        writes = [[a, hx(v)] for a, v in zip((CFG_N, CFG_H, CFG_H2, CFG_P, CFG_G), cfg)] + [[START, "0x1"]]
        reads = [[STATUS, hx(0x4 | (self.done << 1) | (nop << 3))], [COUNT, hx(cnt)],
                 [MAX_W, hx(mx)], [MIN_W, hx(mn)]]
        g = {"id": self._id(gid), "writes": writes, "reads": reads,
             "deltas": [[NUM_ACC, 0], [NUM_REJ, 1], [NUM_DONE, 0]]}
        self.groups.append(g)
        self.stats["illegal"] += 1
        self.accesses.append((gid, len(writes), len(reads) + 3))
        return g

    def doc(self):
        return {"runs": 3, "groups": self.groups,
                "status": {"STATUS": STATUS, "NUM_ACCEPTED": NUM_ACC, "NUM_REJECTED": NUM_REJ,
                           "NUM_DONE": NUM_DONE}}


def draw_random(rng):
    u = rng.uniform(1.0, 20.0)
    N = min(NMAX, max(2, round(2 ** u)))
    H = rng.randint(1, N - 1)
    H2 = rng.randint(1, N - 1)
    P = rng.randint(0, N - 1)
    G = min(GMAX, max(1, round(2 ** rng.uniform(0.0, 24.0))))
    return (N, H, H2, P, G)


def category(cfg):
    N, G = cfg[0], cfg[4]
    cats = []
    if G < N:
        cats.append("lt")
    if N / 2 <= G <= 2 * N:
        cats.append("approx")
    if G >= 10 * N:
        cats.append("gg")
    return cats


def endpoint_cases():
    M = NMAX
    c = [
        ("ep_n2_p0_gmax", (2, 1, 1, 0, GMAX)),              # 计数最大 2^23
        ("ep_n2_p1_g1", (2, 1, 1, 1, 1)),
        ("ep_n2_p0_g1", (2, 1, 1, 0, 1)),
        ("ep_n2_p0_g2", (2, 1, 1, 0, 2)),
        ("ep_n2_p1_g3", (2, 1, 1, 1, 3)),
        ("ep_n3_h1_h2_2_p2_g7", (3, 1, 2, 2, 7)),
        ("ep_nmax_h1_h2max_p0_gmax", (M, 1, M - 1, 0, GMAX)),
        ("ep_nmax_hmax_h2_1_p0_g5n", (M, M - 1, 1, 0, 5 * M)),
        ("ep_nmax_h1_h2_1_p7_g3n", (M, 1, 1, 7, 3 * M)),
        ("ep_nmax_hmax_h2max_p1_g4n", (M, M - 1, M - 1, 1, 4 * M)),
        ("ep_longest_nmax_pmax_gmax", (M, M - 1, 1, M - 1, GMAX)),   # 最长一组
        ("ep_heq_n1000", (1000, 377, 377, 13, 25_000)),
        ("ep_hlt_n1000", (1000, 100, 900, 13, 25_000)),
        ("ep_hgt_n1000", (1000, 900, 100, 13, 25_000)),
        ("ep_p0_n777", (777, 300, 500, 0, 7_000)),
        ("ep_pmax_n777", (777, 300, 500, 776, 7_000)),
        ("ep_g1_p0_n50", (50, 20, 30, 0, 1)),
        ("ep_g1_pmid_n50", (50, 20, 30, 25, 1)),
        ("ep_g1_phigh_n50", (50, 20, 30, 19, 1)),
        ("ep_gmax_n12345", (12345, 6000, 11000, 4321, GMAX)),
        ("ep_glt_n100000", (100_000, 40_000, 60_000, 500, 70_000)),
        ("ep_geq_n100000_p0", (100_000, 40_000, 60_000, 0, 100_000)),
        ("ep_geq_n100000_p500", (100_000, 40_000, 60_000, 500, 100_000)),
        ("ep_ggt_n100000", (100_000, 40_000, 60_000, 500, 1_234_567)),
        ("ep_glt_n2000_tiny", (2000, 1999, 1, 1999, 1)),
        ("ep_geq_n2_g2_p1", (2, 1, 1, 1, 2)),
    ]
    return c


def alignment_cases():
    out = []
    for N, H, H2 in ((10, 3, 5), (10, 9, 4), (10, 2, 9), (2, 1, 1), (1000, 999, 999),
                     (65536, 65535, 123)):
        for case in fm.align_cases(N, H, H2):
            out.append((case[0], case[1:]))
    # N = 2^20（H=N−1 偶、H2=5 奇）：只取 P=0、k=1（奇）和 k=2（偶）的四种末拍，控制重放拍数
    for case in fm.align_cases(NMAX, NMAX - 1, 5):
        if case[4] == 0 and ("_k1" in case[0] or "_k2" in case[0]):
            out.append((case[0], case[1:]))
    return out


def illegal_cases():
    M, GM = NMAX, GMAX
    return [
        ("ill_n0", (0, 1, 1, 0, 10)),
        ("ill_n1", (1, 1, 1, 0, 10)),
        ("ill_nmax_plus1", (M + 1, 1, 1, 0, 10)),
        ("ill_n_bit32", ((1 << 32) | 10, 3, 5, 0, 22)),
        ("ill_n_bit63", ((1 << 63) | 10, 3, 5, 0, 22)),
        ("ill_n_allones", (fm.MASK64, 3, 5, 0, 22)),
        ("ill_h0", (10, 0, 5, 0, 22)),
        ("ill_h_eq_n", (10, 10, 5, 0, 22)),
        ("ill_h_bit40", (10, (1 << 40) | 3, 5, 0, 22)),
        ("ill_h2_0", (10, 3, 0, 0, 22)),
        ("ill_h2_eq_n", (10, 3, 10, 0, 22)),
        ("ill_h2_bit63", (10, 3, (1 << 63) | 5, 0, 22)),
        ("ill_p_eq_n", (10, 3, 5, 10, 22)),
        ("ill_p_bit32", (10, 3, 5, (1 << 32), 22)),
        ("ill_g0", (10, 3, 5, 0, 0)),
        ("ill_gmax_plus1", (10, 3, 5, 0, GM + 1)),
        ("ill_g_bit32", (10, 3, 5, 0, (1 << 32) | 22)),
        ("ill_g_bit63", (10, 3, 5, 0, (1 << 63) | 22)),
        ("ill_nmax_h_eq_n", (M, M, 1, 0, 10)),
        ("ill_nmax_p_eq_n", (M, 1, 1, M, 10)),
    ]


def build_full():
    rng = random.Random(SEED)
    g = Gen()
    g.reset_group()
    for gid, cfg in endpoint_cases():
        g.legal_group(gid, cfg)
    for gid, cfg in alignment_cases():
        g.legal_group(gid, cfg)
    # 随机组：300 组基本抽样，再按类别补抽到每类 >= 40
    rand = [draw_random(rng) for _ in range(300)]
    need = {"lt": 40, "approx": 40, "gg": 40}
    for cat in need:
        while sum(1 for c in rand if cat in category(c)) < need[cat]:
            c = draw_random(rng)
            if cat in category(c):
                rand.append(c)
    ill = illegal_cases()
    # 非法组插在随机组之间：每 15 个随机组之后插一个（前一组结果非零才插）
    ill_i = 0
    for i, cfg in enumerate(rand):
        g.legal_group("rnd%03d" % i, cfg, kind="random")
        if ill_i < len(ill) and i % 15 == 7 and g.last[0] != 0:
            gid, c = ill[ill_i]
            g.illegal_group(gid, c)
            ill_i += 1
    # 剩下的非法组：先放一组无完整脉冲但计数非零的合法组，再接剩余非法组（检查 NOPULSE 保持 1）
    g.legal_group("np_before_illegal", (50, 20, 30, 0, 15))
    assert g.last == (1, 0, 0, 1), g.last
    while ill_i < len(ill):
        gid, c = ill[ill_i]
        g.illegal_group(gid, c)
        ill_i += 1
    # 非法之后再用合法配置启动，ERR 清掉
    g.legal_group("legal_after_illegal", (10, 3, 5, 0, 22))
    cats = {k: sum(1 for c in rand if k in category(c)) for k in need}
    return g, rand, cats


def build_draft():
    g = Gen()
    g.reset_group()
    g.legal_group("d_short", (10, 3, 5, 0, 22))
    g.illegal_group("d_illegal_n1", (1, 1, 1, 0, 10))
    g.legal_group("d_longest", (NMAX, NMAX - 1, 1, NMAX - 1, GMAX))
    g.legal_group("d_after", (1000, 999, 1, 1, 4567))
    return g


def summary(g, extra=""):
    per_run = sum(w + r for _, w, r in g.accesses)
    status_reads = 4 * len(g.groups)
    print(f"groups {len(g.groups)}  legal {g.stats['legal']}  illegal {g.stats['illegal']}  random {g.stats['random']} {extra}")
    print(f"accesses per run (writes + reads + deltas-after, my count): {per_run}; plus status reads {status_reads}")
    return per_run


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    fm.contract_examples()
    fm.self_check()
    if "--draft" in sys.argv:
        g = build_draft()
        path = os.path.join(here, "lab", "draft_vectors.json")
        summary(g)
        for gid, w, r in g.accesses:
            print(f"  {gid}: writes {w} reads {r} (incl. 3 delta reads after)")
    else:
        g, rand, cats = build_full()
        path = os.path.join(here, "board_vectors.json")
        summary(g, f"categories {cats}")
        assert g.stats["random"] >= 300 and all(v >= 40 for v in cats.values())
        assert g.stats["illegal"] >= 10
        tot_pg = sum(c[3] + c[4] for c in rand)
        all_pg = sum(gr_pg(gr) for gr in g.groups)
        print(f"random sum(P+G) per run {tot_pg}; all groups sum(P+G) per run {all_pg}; "
              f"longest group P+G = {max(gr_pg(gr) for gr in g.groups)}")
        tags = {t: sum(1 for gr in g.groups if t in gr["id"]) for t in
                ("lasthigh", "falltick", "nextrise", "beforerise", "even", "odd", "_P0_", "_P1_", "ep_", "ill_")}
        print("named coverage:", tags)
        assert all(v > 0 for v in tags.values()), tags
        nop = sum(1 for gr in g.groups if gr.get("reads") and any(r[0] == STATUS and int(r[1], 16) & 8 for r in gr["reads"]))
        print(f"groups expecting NOPULSE=1: {nop}")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(g.doc(), f, separators=(",", ":"))
    print("wrote", path, os.path.getsize(path), "bytes")


def gr_pg(gr):
    w = dict((a, int(v, 16)) for a, v in gr.get("writes", []))
    if CFG_P in w and CFG_G in w and fm.legal(w[CFG_N], w[CFG_H], w[CFG_H2], w[CFG_P], w[CFG_G]):
        return w[CFG_P] + w[CFG_G]
    return 0


if __name__ == "__main__":
    main()
