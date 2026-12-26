"""cam16 板测向量生成程序（spec/architecture.md §6.2）。

向量是 tests/board_vectors.json（静态文件，用 --write 模式生成）；Verifier 用 compute 运行（vectors = 该文件）：

    python3 tests/gen_board_vectors.py {results} tests/board_vectors.json

程序用 cam_model 的参考模型重新生成随机的写入、失效、查找（每组恰好一次操作），与给定文件逐字节比较，
并在 {results} 里报 board_ops、board_lookups、board_multi_hit、board_all_miss（一遍文件里的组数）。

每遍：前 16 组依次写入第 0..15 项；中间是随机操作（查找约 56%，其中有意构造的多项命中和全不命中各约 22%）；
最后 16 组依次让第 0..15 项失效，所以每遍开始时 VALID 都是 0、各项内容与上一遍无关。
生成后用一份新的模型连续重放三遍（中间不复位，与板子一样）核对：每遍每组读到的都等于文件里的期望值，
每组本类计数器恰好 +1，每遍结束 VALID == 0，读 ENTRY_* 时 SEL 指的项在本遍里已写入过。
"""
import hashlib
import json
import random
import sys
from collections import Counter

import cam_model as cm

N_GROUPS = 32000
SEED = 0xB0A2D16
RUNS = 3


def hx(v):
    return f"0x{v & cm.M64:x}"


def make_ops(rng):
    st = cm.OpStream(rng, p_lookup=0.56, p_inv=0.4, w_multi=0.22, w_miss=0.22, w_hit=0.3)
    ops = [st.op_write(i) for i in range(16)]
    for _ in range(N_GROUPS - 32):
        ops.append(st.next())
    ops += [st.op_inv(i) for i in range(16)]
    return ops, st


def build_groups(ops, rng):
    m = cm.CamRegs()
    groups = []
    for g, op in enumerate(ops):
        writes = list(op["writes"])
        if op["kind"] == "wr":
            sel = (cm.SEL, op["entry"] | (rng.getrandbits(60) << 4))
            writes = writes[:2] + [sel] + writes[2:]  # KEY_MASK, VALUE, SEL, CMD
            reads_a = [cm.ENTRY_KM, cm.ENTRY_V, cm.VALID]
            delta = cm.WR_COUNT
            tag = "wr"
        elif op["kind"] == "inv":
            writes = [(cm.SEL, op["entry"] | (rng.getrandbits(60) << 4))] + writes
            reads_a = [cm.ENTRY_KM, cm.ENTRY_V, cm.VALID]
            delta = cm.INV_COUNT
            tag = "inv"
        else:
            reads_a = [cm.RESULT, cm.LOOKUP]
            delta = cm.LOOKUP_COUNT
            tag = {"multi": "lkm", "miss": "lkx"}.get(op["cls"], "lk")
        if g == 0:
            reads_a = [cm.ID] + reads_a
        for a, d in writes:
            m.write(a, d)
        grp = {"id": f"g{g:05d}_{tag}",
               "writes": [[a, hx(d)] for a, d in writes],
               "reads": [[a, hx(m.read(a))] for a in reads_a],
               "deltas": [[delta, 1]]}
        if g == 0:
            grp["first"] = [[cm.INV_COUNT, "0x0"], [cm.LOOKUP_COUNT, "0x0"]]
        groups.append(grp)
    return groups


def verify(groups):
    """按板子的方式重放：一个模型，复位一次，整份文件连续 RUNS 遍。"""
    m = cm.CamRegs()
    cnt_reg = {cm.WR_COUNT: "wr", cm.INV_COUNT: "inv", cm.LOOKUP_COUNT: "lk"}
    for run in range(RUNS):
        assert m.valid_bits() == 0, f"run {run + 1} starts with VALID {m.valid_bits():#x}"
        written = set()
        for g, grp in enumerate(groups):
            before = {r: getattr(m, n) for r, n in cnt_reg.items()}
            for a, d in grp["writes"]:
                m.write(a, int(d, 16))
                if a == cm.CMD and (int(d, 16) >> 8) & 3 == cm.OP_WRITE:
                    written.add(int(d, 16) & 0xF)
            for a, want in grp["reads"]:
                if a in (cm.ENTRY_KM, cm.ENTRY_V):
                    assert m.sel in written, f"run {run + 1} group {grp['id']}: reads entry {m.sel} not yet written this run"
                got = m.read(a)
                assert got == int(want, 16), f"run {run + 1} group {grp['id']}: {cm.reg_name(a)} {got:#x} != file {want}"
            for r, n in cnt_reg.items():
                d = (getattr(m, n) - before[r]) & cm.M32
                want = 1 if [r, 1] in grp["deltas"] else 0
                assert d == want, f"run {run + 1} group {grp['id']}: {cm.reg_name(r)} moved by {d}, want {want}"
            if run == 0 and "first" in grp:
                for a, want in grp["first"]:
                    assert m.read(a) == int(want, 16)
        assert m.valid_bits() == 0, f"run {run + 1} ends with VALID {m.valid_bits():#x}"
        assert written == set(range(16))


def serialize(vec):
    return json.dumps(vec, separators=(",", ":")).encode()


def main():
    # 两种用法：
    #   python3 tests/gen_board_vectors.py --write tests/board_vectors.json        生成静态向量文件
    #   python3 tests/gen_board_vectors.py {results} tests/board_vectors.json       compute（vectors 即该文件）：
    #       重新生成、与文件逐字节比较，报四个 metrics，不另写向量文件
    write_mode = sys.argv[1] == "--write"
    results_path, vec_path = sys.argv[1], sys.argv[2]
    rng = random.Random(SEED)
    ops, st = make_ops(rng)
    groups = build_groups(ops, random.Random(SEED + 1))
    verify(groups)
    ids = [g["id"] for g in groups]
    assert len(set(ids)) == len(ids)

    kinds = Counter(op["kind"] for op in ops)
    hist = Counter()
    multi = miss = 0
    for grp in groups:
        for a, v in grp["reads"]:
            if a == cm.RESULT:
                w = int(v, 16)
                c = (w >> 48) & 0x1F
                hist[c] += 1
                multi += c >= 2
                miss += w == 0
    lookups = kinds["lk"]
    assert sum(hist.values()) == lookups
    assert len(groups) >= 30000 and lookups >= 15000 and multi >= 2500 and miss >= 2500, (
        len(groups), lookups, multi, miss)

    vec = {"runs": RUNS, "groups": groups,
           "status": {"WR_COUNT": cm.WR_COUNT, "INV_COUNT": cm.INV_COUNT, "LOOKUP_COUNT": cm.LOOKUP_COUNT}}
    data = serialize(vec)
    if write_mode:
        with open(vec_path, "wb") as f:
            f.write(data)
        print(f"wrote {vec_path}: {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}")
        return
    with open(vec_path, "rb") as f:
        given = f.read()
    assert given == data, (f"{vec_path} ({len(given)} bytes, sha256 {hashlib.sha256(given).hexdigest()}) is not what "
                           f"the generator makes ({len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()})")
    # 再从给定文件本身数一遍（与重生成的一致，因为逐字节相同）
    chk = json.loads(given)
    assert len(chk["groups"]) == len(groups) and chk["runs"] == RUNS

    res = {
        "metrics": {"board_ops": len(groups), "board_lookups": lookups,
                    "board_multi_hit": multi, "board_all_miss": miss},
        "units": {"board_ops": "groups", "board_lookups": "groups",
                  "board_multi_hit": "groups", "board_all_miss": "groups"},
        "design": {
            "what": "cam16 board vectors: one operation per group, expectations from tests/cam_model.py",
            "seed": SEED, "groups": len(groups), "runs": RUNS,
            "writes": kinds["wr"], "invalidates": kinds["inv"], "lookups": lookups,
            "hit_count_histogram": {str(k): v for k, v in sorted(hist.items())},
            "stale_entry_misses": st.stale_misses,
            "pass_structure": "groups 0-15 write entries 0..15, last 16 invalidate 0..15; replayed 3x without reset and checked",
            "counts_are": "per pass of the file (each of the 3 runs applies all of them)",
        },
    }
    with open(results_path, "w") as f:
        json.dump(res, f, indent=1)
    print(json.dumps(res["metrics"]), res["design"]["hit_count_histogram"])


if __name__ == "__main__":
    main()
