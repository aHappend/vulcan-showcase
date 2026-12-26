"""生成 tests/board_vectors.json（静态 JSON，不经 compute）：python3 tests/gen_board_vectors.py

组的顺序（每组自己写好它依赖的寄存器；全文件重复 3 遍，中间不复位）：
  INIT_RESET               写 G2B_IN、读 G2B_OUT/G2B_IN/ID；first（只比第 1 遍）读 B2G_IN、B2G_OUT、CNT_VALUE 的复位值 0
  EDGE_B2G_<ZERO|ONES|BITnn>, EDGE_G2B_<...>   66 + 66 个边界组
  B2G_00000 .. B2G_19999   写 B2G_IN = random_b2g_values()[i]，读 B2G_OUT、B2G_IN
  G2B_00000 .. G2B_19999   写 G2B_IN = random_g2b_values()[i]，读 G2B_OUT、G2B_IN
  CNT_*                    计数器段：清零或设置开始，每步一组（写 CNT_STEP，读 CNT_VALUE），共 2,100 步
  WRAP_*                   回绕段：设到二进制 0xFFFFFFC0 后 128 步（第 64 步回绕），再设 0x80000000 后 32 步
期望值为 0 或全 1 的读（全 0 转换、g2b(1<<63)、全 1 输入的读回、清零后、回绕那一步）所在的组都另带一个能读错的读：
同组另一种转换的非零结果（伴随值）和/或 ID 常数。
生成后：用 gray_ref.RoleModel 把文件按 3 遍重放，核对每个期望；检查每组每个索引只读一次；检查每组都能读错。
"""
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gray_ref as ref  # noqa: E402

RUNS = 3
STATUS = {"B2G_IN": ref.B2G_IN, "G2B_IN": ref.G2B_IN, "CNT_VALUE": ref.CNT_VALUE}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "board_vectors.json")


def h(v):
    return f"0x{v:016x}"


class Gen:
    def __init__(self):
        self.m = ref.RoleModel()      # 生成时的状态（第 1 遍）
        self.groups = []
        self.rng = random.Random(ref.SEED_AUX)

    def companion(self, kind):
        """伴随转换：随机输入，结果非 0、非全 1。"""
        while True:
            v = self.rng.getrandbits(64)
            if kind == "b2g" and ref.b2g(v) not in (0, ref.MASK64):
                return v
            if kind == "g2b" and ref.g2b(v) not in (0, ref.MASK64):
                return v

    def group(self, gid, writes, reads, first=None):
        for a, d in writes:
            self.m.write(a, d)
        g = {"id": gid,
             "writes": [[a, h(d)] for a, d in writes],
             "reads": [[a, h(self.m.read(a))] for a in reads]}
        if first:
            g["first"] = [[a, h(v)] for a, v in first]
        self.groups.append(g)

    def junk(self):
        r = self.rng.random()
        if r < 0.05:
            return 0
        if r < 0.10:
            return ref.MASK64
        return self.rng.getrandbits(64)


def build():
    ref.selfcheck()
    G = Gen()
    rng = G.rng
    # ---- 第 1 组：复位值（first，只比第 1 遍）+ 能读错的 G2B 转换和 ID ----
    c = G.companion("g2b")
    G.group("INIT_RESET", [(ref.G2B_IN, c)], [ref.G2B_OUT, ref.G2B_IN, ref.ID],
            first=[(ref.B2G_IN, 0), (ref.B2G_OUT, 0), (ref.CNT_VALUE, 0)])
    # ---- 边界组 ----
    for kind, IN, OUT_, OTHER_IN, OTHER_OUT in (("B2G", ref.B2G_IN, ref.B2G_OUT, ref.G2B_IN, ref.G2B_OUT),
                                                ("G2B", ref.G2B_IN, ref.G2B_OUT, ref.B2G_IN, ref.B2G_OUT)):
        for v in ref.edge_values():
            writes = [(IN, v)]
            reads = [OUT_, IN]
            res = ref.b2g(v) if kind == "B2G" else ref.g2b(v)
            if res in (0, ref.MASK64) or v in (0, ref.MASK64):
                cv = G.companion("g2b" if kind == "B2G" else "b2g")
                writes.append((OTHER_IN, cv))
                reads += [OTHER_OUT, ref.ID]
            G.group(f"EDGE_{kind}_{ref.edge_name(v)}", writes, reads)
    # ---- 随机转换组（与仿真同一批，同一顺序） ----
    b2g_vals = ref.random_b2g_values()
    g2b_vals = ref.random_g2b_values()
    assert len(b2g_vals) == len(g2b_vals) == 20000
    for i, v in enumerate(b2g_vals):
        G.group(f"B2G_{i:05d}", [(ref.B2G_IN, v)], [ref.B2G_OUT, ref.B2G_IN])
    for i, v in enumerate(g2b_vals):
        G.group(f"G2B_{i:05d}", [(ref.G2B_IN, v)], [ref.G2B_OUT, ref.G2B_IN])

    # ---- 计数器段 ----
    steps = {"CNT": 0, "WRAP": 0}

    def clear_group(gid):
        cv = G.companion("b2g")
        G.group(gid, [(ref.CNT_SET, rng.getrandbits(32) | 1), (ref.CNT_CLEAR, G.junk()), (ref.B2G_IN, cv)],
                [ref.CNT_VALUE, ref.B2G_OUT, ref.ID])

    def set_group(gid, v):
        assert v not in (0,)
        G.group(gid, [(ref.CNT_SET, (rng.getrandbits(32) << 32) | v)], [ref.CNT_VALUE])
        assert G.m.cnt.value() == v

    def step_groups(prefix, seg, count):
        for k in range(count):
            before = G.m.cnt.value()
            after_bin = (ref.bin_of_gray(before, 32) + 1) & ref.MASK32
            gid = f"{prefix}_{seg}_{k:04d}"
            if ref.gray(after_bin, 32) == 0:
                # 回绕那一步读出 0：同组加一个伴随转换和 ID
                cv = G.companion("g2b")
                G.group(gid, [(ref.CNT_STEP, G.junk()), (ref.G2B_IN, cv)], [ref.CNT_VALUE, ref.G2B_OUT, ref.ID])
            else:
                G.group(gid, [(ref.CNT_STEP, G.junk())], [ref.CNT_VALUE])
            after = G.m.cnt.value()
            assert ref.popcount(before ^ after) == 1
            steps[prefix] += 1

    clear_group("CNT_A_CLEAR")
    step_groups("CNT", "A", 800)                                   # 从清零开始 800 步
    set_group("CNT_B_SET", rng.getrandbits(32) | 0x10)
    step_groups("CNT", "B", 300)                                   # 随机设置值
    set_group("CNT_C_SET", ref.gray(0x7FFF_FFE0, 32))
    step_groups("CNT", "C", 300)                                   # 跨二进制 0x7FFFFFFF -> 0x80000000
    set_group("CNT_D_SET", ref.gray(0x0000_FFC0, 32))
    step_groups("CNT", "D", 300)
    set_group("CNT_E_SET", rng.getrandbits(32) | 0x1)
    step_groups("CNT", "E", 200)
    clear_group("CNT_F_CLEAR")
    step_groups("CNT", "F", 200)                                   # 再清零后 200 步
    assert steps["CNT"] == 2100
    # ---- 回绕段 ----
    set_group("WRAP_A_SET", ref.gray(0xFFFF_FFC0, 32))
    step_groups("WRAP", "A", 128)                                  # 第 64 步（WRAP_A_0063）回绕到 0
    set_group("WRAP_B_SET", 0x8000_0000)
    step_groups("WRAP", "B", 32)                                   # 第 1 步（WRAP_B_0000）回绕到 0
    return {"runs": RUNS, "groups": G.groups, "status": STATUS}, steps


def verify(vec):
    """独立重放：按板测工具的顺序（写、读、first、status）在 RoleModel 上跑 RUNS 遍，核对期望和能否读错。"""
    groups = vec["groups"]
    ids = [g["id"] for g in groups]
    assert len(set(ids)) == len(ids), "组 id 重复"
    for g in groups:
        idx = [r[0] for r in g["reads"]] + [r[0] for r in g.get("first", [])]
        assert len(idx) == len(set(idx)), f"{g['id']}：同一索引读了不止一次"
        for a, _ in g["writes"]:
            assert a in ref.DEFINED and a not in (ref.ID, ref.B2G_OUT, ref.G2B_OUT, ref.CNT_VALUE), g["id"]
    m = ref.RoleModel()
    last = {}                    # 每个索引最近一次被读到的值（上电：复位值）
    for a in ref.DEFINED:
        last[a] = m.read(a)
    cannot_fail = []
    for run in range(RUNS):
        for g in groups:
            for a, d in g["writes"]:
                m.write(a, int(d, 16))
            ok = False
            entries = [(a, e, True) for a, e in g["reads"]]
            entries += [(a, e, run == 0) for a, e in g.get("first", [])]   # first 只在第 1 遍比较
            for a, e, compared in entries:
                e = int(e, 16)
                got = m.read(a)
                if compared:
                    assert got == e, f"run {run} {g['id']}: {ref.name(a)} 模型 0x{got:016x} != 期望 0x{e:016x}"
                    if e not in (0, ref.MASK64) and e != last.get(a, 0):
                        ok = True
                last[a] = got
            for a in vec["status"].values():
                last[a] = m.read(a)
            if not ok:
                cannot_fail.append((run, g["id"]))
    assert not cannot_fail, f"这些组可能读不错：{cannot_fail[:10]}（共 {len(cannot_fail)}）"
    return True


def main():
    vec, steps = build()
    verify(vec)
    groups = vec["groups"]
    n_b2g = sum(1 for g in groups if g["id"].startswith("B2G_"))
    n_g2b = sum(1 for g in groups if g["id"].startswith("G2B_"))
    n_edge = sum(1 for g in groups if g["id"].startswith("EDGE_"))
    accesses = sum(len(g["writes"]) + len(g["reads"]) + len(vec["status"]) for g in groups)
    with open(OUT, "w") as f:
        f.write('{"runs": %d, "status": %s, "groups": [\n' % (vec["runs"], json.dumps(vec["status"])))
        f.write(",\n".join(json.dumps(g, separators=(",", ":")) for g in groups))
        f.write("\n]}\n")
    print(f"groups={len(groups)} B2G={n_b2g} G2B={n_g2b} EDGE={n_edge} cnt_steps={steps['CNT']} "
          f"wrap_steps={steps['WRAP']} accesses_per_run(含 status，未合并)={accesses}")


if __name__ == "__main__":
    main()
