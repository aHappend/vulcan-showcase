"""生成 plru8 的板测向量 tests/board_vectors.json（spec/architecture.md 第 7 节；board 工具格式，runs = 3）。

用法：python3 tests/gen_board_vectors.py [输出路径]（默认 tests/board_vectors.json）。固定种子，结果逐字节可复现。

各段（按文件顺序；每一遍都从 seq8_dirty 的 CLEAR 开始，所以 3 遍读到的相同）：
1. seq8_dirty：CLEAR，再对 64 组各访问 2 次（路号 < 7，状态必非零），读回 64 个 STATE[s]（非零）。
   seq8_0：CLEAR，读 64 个 REPL[s]，期望全 0。seq8_k（k = 1..8）：对 64 组各 ACCESS 一次 SEQ8[k-1]，
   读 64 个 REPL[s]，期望 SEQ8[k]（k = 8 时为第 9 次读出的 0）。期望值写死自 plru_model.SEQ8（用户确认的值）。
2. isol_base：CLEAR，再多次访问把 64 组弄成非零、各不相同的状态，读回 64 个 STATE[s]。
   isol_sSS_wW（64 组 x 8 路 = 512 组）：访问 set SS 的 way W，读回全部 64 个 STATE[s]（其他 63 组 = 访问前的
   非零基准，逐位比对），再读 REPL[SS]。基准里出现 0 时插一个 isol_fix 组把它弄回非零。
3. clear_NN_dirty / clear_NN（16 对）：前者访问若干组并读回非零状态；后者 CLEAR（wdata 取 0、全 1、随机），
   紧跟一次 ACCESS，读回 64 个 STATE[s]（被访问组非零、其余为 0）和 64 个 REPL[s]。
4. bus_undef：写若干未定义地址和 RO 地址，再访问一组，读回 64 个 STATE[s]（未定义写不改变状态）和几个
   未定义地址（读 0）。
5. 随机段 rand_00001 ...：只在 rand_00001 开头 CLEAR 一次，状态跨组累积。每组 1..16 次 ACCESS，组号互不相同，
   之后逐个读回被访问组的 REPL[s] 和 STATE[s]；部分组最后写 SEL 并读 REPL_SEL / STATE_SEL。
   组号分段：均匀、集中打同一组（每组都含热点组）、相邻组（窗口 4 组，含 63->0 回绕）、位边界组。
   随机访问总数 RAND_ACCESSES（≥ 50,000）。
每个含 ACCESS 的组用 deltas 读 ACCESS_COUNT（期望 = 本组访问次数），每个含 CLEAR 的组用 deltas 读 CLEAR_COUNT
（期望 1），所以每组在全 0、全 1、不变三种板上都会失败。

生成后自检：从输出文件本身按 writes 重放模型（从复位和从一遍结束后的状态各一次），核对每个读的期望、
每组的 delta、SEQ8 组的写死值、组号互不相同、随机访问总数。
"""

import json
import random
import sys
from collections import Counter

sys.path.insert(0, __file__.rsplit("/", 1)[0] if "/" in __file__ else ".")

from plru_model import (A_ACCESS, A_ACCESS_COUNT, A_CLEAR, A_CLEAR_COUNT, A_ID, A_REPL0, A_REPL_SEL, A_SEL, A_STATE0,
                        A_STATE_SEL, DEFINED, MASK64, NSETS, RO_ADDRS, SEQ8, SEQ8_NINTH, Plru8Regs, access,
                        access_wdata, victim)

SEED = 0x743F_B0A2
RAND_ACCESSES = 60_000
RAND_PREFIX = "rand_"
STATUS = {"ACCESS": A_ACCESS, "ACCESS_COUNT": A_ACCESS_COUNT, "CLEAR_COUNT": A_CLEAR_COUNT}
# 不写的地址：softreg 上 host ABI 的索引（16..21）和 shell 自己的寄存器窗口 0x1ff00..0x1ffff
NO_WRITE = set(range(16, 22)) | set(range(0x1FF00, 0x20000))


def hx(v):
    return f"0x{v & MASK64:x}"


class Gen:
    def __init__(self):
        self.m = Plru8Regs()
        self.groups = []

    def group(self, gid, writes, reads):
        """writes：[(addr, data)]，按顺序生效；reads：[addr]，期望由模型在全部写之后算出。"""
        m = self.m
        na = sum(1 for a, _ in writes if a == A_ACCESS)
        nc = sum(1 for a, _ in writes if a == A_CLEAR)
        for a, d in writes:
            assert a not in NO_WRITE
            m.write(a, d)
        g = {"id": gid, "writes": [[a, hx(d)] for a, d in writes],
             "reads": [[a, hx(m.read(a))] for a in reads]}
        deltas = []
        if na:
            deltas.append([A_ACCESS_COUNT, na])
        if nc:
            deltas.append([A_CLEAR_COUNT, nc])
        assert deltas, f"{gid}: 没有 ACCESS 也没有 CLEAR，在不变的板上不能失败"
        g["deltas"] = deltas
        self.groups.append(g)
        return g


def build():
    r = random.Random(SEED)
    G = Gen()
    m = G.m
    ALL_STATE = [A_STATE0 + s for s in range(NSETS)]
    ALL_REPL = [A_REPL0 + s for s in range(NSETS)]

    # 1. SEQ8
    w = [(A_CLEAR, r.getrandbits(64))]
    for _ in range(2):
        for s in range(NSETS):
            w.append((A_ACCESS, access_wdata(s, r.randrange(7), r.getrandbits(64))))
    G.group("seq8_dirty", w, ALL_STATE)
    assert all(m.state), "seq8_dirty 之后应 64 组全部非零"
    G.group("seq8_0", [(A_CLEAR, r.getrandbits(64))], ALL_REPL)
    expect_steps = list(SEQ8) + [SEQ8_NINTH]
    for k in range(1, 9):
        order = list(range(NSETS))
        r.shuffle(order)
        g = G.group(f"seq8_{k}", [(A_ACCESS, access_wdata(s, SEQ8[k - 1], r.getrandbits(64))) for s in order],
                    ALL_REPL)
        want = expect_steps[k]
        assert all(int(v, 16) == want for _, v in g["reads"]), f"seq8_{k}: 模型与写死的 {want} 不符"

    # 2. 隔离
    w = [(A_CLEAR, r.getrandbits(64))]
    tmp = Plru8Regs()
    for _ in range(60):
        for s in range(NSETS):
            if tmp.state[s] == 0 or r.random() < 0.35:
                d = access_wdata(s, r.randrange(8))
                tmp.write(A_ACCESS, d)
                w.append((A_ACCESS, d))
        if all(tmp.state) and len(set(tmp.state)) >= 56:
            break
    G.group("isol_base", w, ALL_STATE)
    assert all(m.state) and len(set(m.state)) >= 50, f"隔离基准：{len(set(m.state))} 种不同值"
    trials = [(s, ww) for s in range(NSETS) for ww in range(8)]
    r.shuffle(trials)
    nfix = 0
    for s, ww in trials:
        zeros = [x for x in range(NSETS) if m.state[x] == 0]
        if zeros:
            nfix += 1
            G.group(f"isol_fix{nfix:03d}", [(A_ACCESS, access_wdata(x, r.randrange(7))) for x in zeros],
                    [A_STATE0 + x for x in zeros])
        before = list(m.state)
        assert all(before)
        G.group(f"isol_s{s:02d}_w{ww}", [(A_ACCESS, access_wdata(s, ww, r.getrandbits(64)))],
                ALL_STATE + [A_REPL0 + s])
        assert all(m.state[x] == before[x] for x in range(NSETS) if x != s)

    # 3. 清除
    for n in range(16):
        sets = r.sample(range(NSETS), r.randrange(20, 64))
        G.group(f"clear_{n:02d}_dirty", [(A_ACCESS, access_wdata(s, r.randrange(7))) for s in sets],
                [A_STATE0 + s for s in sets])
        assert m.nonzero_sets() >= 20
        wd = (0, MASK64)[n] if n < 2 else r.getrandbits(64)
        s, ww = r.randrange(NSETS), r.randrange(7)
        G.group(f"clear_{n:02d}", [(A_CLEAR, wd), (A_ACCESS, access_wdata(s, ww))], ALL_STATE + ALL_REPL)
        assert m.nonzero_sets() == 1 and m.state[s] == access(0, ww) != 0

    # 4. 未定义 / RO 地址写
    for n in range(4):
        undef = []
        while len(undef) < 64:
            a = r.choice((r.getrandbits(18), r.randrange(8, 0x40), r.randrange(0xC0, 0x400),
                          r.choice(sorted(DEFINED)) | (1 << r.randrange(8, 17))))
            if a not in DEFINED and a not in NO_WRITE:
                undef.append(a)
        ro = r.sample(RO_ADDRS, 32)
        s, ww = r.randrange(NSETS), r.randrange(8)
        writes = ([(A_SEL, r.randrange(1, NSETS))] + [(a, r.getrandbits(64)) for a in undef + ro]
                  + [(A_ACCESS, access_wdata(s, ww))])
        G.group(f"bus_undef_{n}", writes, ALL_STATE + undef[:8] + [A_SEL, A_ID])

    # 5. 随机段
    total = 0
    idx = 0
    left = 0
    mode, base = "uniform", 0
    modes = Counter()
    while total < RAND_ACCESSES:
        if left == 0:
            mode = r.choices(("uniform", "hot", "adjacent", "boundary"), (5, 2, 2, 1))[0]
            left = r.randrange(20, 120)
            base = r.randrange(NSETS)
        left -= 1
        modes[mode] += 1
        if mode == "hot":
            n = r.randrange(1, 5)
            sets = [base] + r.sample([x for x in range(NSETS) if x != base], n - 1)
            r.shuffle(sets)
        elif mode == "adjacent":
            sets = r.sample([(base + i) % NSETS for i in range(4)], r.randrange(1, 5))
        elif mode == "boundary":
            sets = r.sample((0, 1, 31, 32, 62, 63), r.randrange(1, 7))
        else:
            sets = r.sample(range(NSETS), r.randrange(1, 17))
        sets = sets[:RAND_ACCESSES - total] if total + len(sets) > RAND_ACCESSES else sets
        idx += 1
        writes = [(A_CLEAR, r.getrandbits(64))] if idx == 1 else []
        writes += [(A_ACCESS, access_wdata(s, r.randrange(8), r.getrandbits(64) if r.random() < 0.3 else 0))
                   for s in sets]
        reads = []
        for s in sets:
            reads += [A_REPL0 + s, A_STATE0 + s]
        if r.random() < 0.15:
            ss = r.choice(sets)
            writes.append((A_SEL, ss))
            reads += [A_REPL_SEL, A_STATE_SEL]
        G.group(f"{RAND_PREFIX}{idx:05d}", writes, reads)
        total += len(sets)
    if idx == 1 or G.m.nonzero_sets() == 0:
        raise AssertionError("随机段异常")
    return {"runs": 3, "groups": G.groups, "status": STATUS}, total, modes


def verify(doc):
    """从文件本身重放：按 writes 还原，模型算每个读的期望；从复位和从一遍结束后各一次。"""
    groups = doc["groups"]
    ids = [g["id"] for g in groups]
    assert len(ids) == len(set(ids)), "组 id 重复"
    assert doc["runs"] == 3 and doc["status"] == STATUS
    m = Plru8Regs()
    rand_acc = 0
    for run in range(2):
        for g in groups:
            sets = []
            for a, d in g["writes"]:
                a, d = int(a), int(d, 16)
                assert a not in NO_WRITE, f"{g['id']} 写了禁止的地址 {a:#x}"
                m.write(a, d)
                if a == A_ACCESS:
                    sets.append(d & 0x3F)
            na = sum(1 for a, _ in g["writes"] if a == A_ACCESS)
            nc = sum(1 for a, _ in g["writes"] if a == A_CLEAR)
            want_d = ([[A_ACCESS_COUNT, na]] if na else []) + ([[A_CLEAR_COUNT, nc]] if nc else [])
            assert g["deltas"] == want_d and want_d, f"{g['id']}: deltas {g['deltas']}，应为 {want_d}"
            for a, v in g["reads"]:
                assert int(v, 16) == m.read(a), f"run {run} {g['id']}: 读 {a:#x} 期望 {v}，重放得 {m.read(a):#x}"
            if g["id"].startswith(RAND_PREFIX):
                assert len(sets) == len(set(sets)), f"{g['id']}: 一组内的访问组号重复"
                rd = [int(a) for a, _ in g["reads"]]
                for s in sets:
                    assert A_REPL0 + s in rd, f"{g['id']}: 访问的 set {s} 没有读回 REPL"
                if run == 0:
                    rand_acc += len(sets)
    # SEQ8 写死的值
    byid = {g["id"]: g for g in groups}
    exp = list(SEQ8) + [SEQ8_NINTH]
    for k in range(9):
        g = byid[f"seq8_{k}"]
        assert [int(a) for a, _ in g["reads"]] == [A_REPL0 + s for s in range(NSETS)]
        assert all(int(v, 16) == exp[k] for _, v in g["reads"]), f"seq8_{k} 的期望应全为 {exp[k]}"
        if k:
            ways = {(int(d, 16) >> 8) & 7 for _, d in g["writes"]}
            sets = sorted(int(d, 16) & 0x3F for _, d in g["writes"])
            assert ways == {exp[k - 1]} and sets == list(range(NSETS)), f"seq8_{k} 的写"
    assert [int(a) for a, _ in byid["seq8_0"]["writes"]] == [A_CLEAR]
    # 隔离组：其他 63 组的期望非零
    n_isol = 0
    for g in groups:
        if g["id"].startswith("isol_s"):
            n_isol += 1
            s = int(g["id"][6:8])
            vals = [int(v, 16) for i, (_, v) in enumerate(g["reads"][:NSETS]) if i != s]
            assert len(vals) == NSETS - 1 and all(vals), f"{g['id']}: 其他 63 组的基准里有 0"
    assert n_isol == 512
    return rand_acc


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "tests/board_vectors.json"
    doc, total, modes = build()
    text = json.dumps(doc, separators=(",", ":")) + "\n"
    doc2 = json.loads(text)
    rand_acc = verify(doc2)
    assert rand_acc == total >= 50_000, f"随机访问 {rand_acc}"
    with open(out, "w") as f:
        f.write(text)
    ng = len(doc["groups"])
    nrand = sum(1 for g in doc["groups"] if g["id"].startswith(RAND_PREFIX))
    acc = sum(len(g["writes"]) + len(g["reads"]) + 2 * len(g["deltas"]) + len(STATUS) for g in doc["groups"])
    print(f"{out}: {ng} 组（随机 {nrand} 组，随机访问 {rand_acc} 次，段落 {dict(modes)}），"
          f"每遍约 {acc} 次寄存器访问，{len(text)} 字节")


if __name__ == "__main__":
    main()
