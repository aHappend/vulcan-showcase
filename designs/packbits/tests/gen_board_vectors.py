"""packbits 板测向量生成器：写 tests/board_vectors.json。

用法：python3 -I tests/gen_board_vectors.py [输出路径]（在 tests/ 里运行或给出路径都可以）

每段原数据两组（合同的设计规则、spec §7）：
  BOARD_s<段号>_enc：写 IN_BUF（覆盖 IN_LEN 的字）、IN_LEN、CTRL=1；poll STATUS 到 DONE；读 STATUS、OUT_LEN、全部编码字；OP_COUNT delta +1
  BOARD_s<段号>_dec：写参考编码流、IN_LEN=编码长、OUT_MAX=原长、CTRL=2；poll；读 STATUS、OUT_LEN、全部原数据字；delta +1
报错组（不计入段数）：BOARD_err<号>_<名>：截断、超长、拒收，读 STATUS、OUT_LEN、部分输出和其后一个字；delta +1。

生成器自己断言：编码组数 = 往返组数 ≥ 500 且一一配对（同一段号），各类别段数，覆盖的边界长度；
然后用 RegModel 按工具的顺序（写、poll、读、delta）把整个文件重放 3 遍，核对每个期望。
"""
import json
import os
import random
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import pb_ref as ref      # noqa: E402
import pb_cases as pc     # noqa: E402

N_SEGMENTS = 520
SEED = 20261226
READ_CYCLES_MIN = 3      # 一次读在 role 侧最少占的拍数（读延迟 2 + 1），poll 的 most_reads 按它算
POLL_MARGIN = 64


def h(v):
    return f"0x{v & ref.MASK64:x}"


def most_reads(op, in_len, out_len):
    return ref.bound_cycles(op, in_len, out_len) // READ_CYCLES_MIN + POLL_MARGIN


def make_segments(rng):
    segs = []   # (class, data)
    for vid, inp, _ in ref.ENC_VECTORS:
        segs.append(("fixed_" + vid, inp))
    # 每类 × 边界长度
    bl = [0, 1, 2, 3, 127, 128, 129, 130, 131, 255, 256, 257, 4095, 4096]
    for L in bl:
        for cls in ("same", "diff", "mixed"):
            segs.append((cls, pc.CLASSES[cls](rng, L)))
    for L in (0, 1, 2, 3, 100, 128, 129, 130, 200, 256):
        segs.append(("distinct", pc.all_distinct(rng, L)))
    # 4096 满长各类
    for cls in ("same", "diff", "mixed", "litb", "rand", "small", "diff", "mixed"):
        segs.append((cls, pc.CLASSES[cls](rng, 4096)))
    # 随机补足：全相同、全不同、混合为主，加上字面段切断边界、随机、少字母
    plan = ["same"] * 3 + ["diff"] * 3 + ["mixed"] * 5 + ["litb"] * 2 + ["rand"] * 2 + ["small"] * 2
    i = 0
    while len(segs) < N_SEGMENTS:
        cls = plan[i % len(plan)]
        i += 1
        k = rng.random()
        if k < 0.10:
            L = rng.choice([0, 1])
        elif k < 0.25:
            L = rng.choice([2, 3, 127, 128, 129, 130, 131, 256, 257])
        elif k < 0.70:
            L = rng.randint(0, 600)
        else:
            L = rng.randint(0, 4096)
        segs.append((cls, pc.CLASSES[cls](rng, L)))
    return segs


def in_writes(data, rng):
    b = bytearray(data)
    if len(b) % 8:
        b += bytes(rng.randrange(256) for _ in range(8 - len(b) % 8))   # IN_LEN 之外的字节：垃圾
    return [[ref.IN_BUF0 + j, h(w)] for j, w in enumerate(ref.words_of(bytes(b)))]


def out_reads(out, extra_words=0):
    n = (len(out) + 7) // 8
    ws = ref.words_of(out, n + extra_words)
    return [[ref.OUT_BUF0 + j, h(w)] for j, w in enumerate(ws)]


def poll(op, in_len, out_len):
    return [{"register": ref.R_STATUS, "expect": "0x2", "mask": "0x3", "most_reads": most_reads(op, in_len, out_len)}]


def enc_group(gid, data, rng):
    enc = ref.encode(data)
    w = in_writes(data, rng) + [[ref.R_IN_LEN, h(len(data))], [ref.R_CTRL, "0x1"]]
    r = [[ref.R_STATUS, h(ref.ST_DONE)], [ref.R_OUT_LEN, h(len(enc))]] + out_reads(enc, 1 if len(enc) == 0 else 0)
    return {"id": gid, "writes": w, "poll": poll("enc", len(data), len(enc)), "reads": r,
            "deltas": [[ref.R_OP_COUNT, 1]]}, enc


def dec_group(gid, stream, out_max, rng, extra_words=0):
    res, out = ref.decode(stream, out_max)
    w = in_writes(stream, rng) + [[ref.R_IN_LEN, h(len(stream))], [ref.R_OUT_MAX, h(out_max)], [ref.R_CTRL, "0x2"]]
    ew = extra_words if extra_words else (1 if len(out) == 0 else 0)
    r = [[ref.R_STATUS, h(ref.dec_status(res))], [ref.R_OUT_LEN, h(len(out))]] + out_reads(out, ew)
    return {"id": gid, "writes": w, "poll": poll("dec", len(stream), len(out)), "reads": r,
            "deltas": [[ref.R_OP_COUNT, 1]]}, res, out


def reject_group(gid, op, in_len, out_max):
    B = ref.ST_DEC if op == "dec" else 0
    w = [[ref.R_IN_LEN, h(in_len)], [ref.R_OUT_MAX, h(out_max)], [ref.R_CTRL, "0x2" if op == "dec" else "0x1"]]
    r = [[ref.R_STATUS, h(ref.ST_DONE | ref.ST_LEN | B)], [ref.R_OUT_LEN, "0x0"],
         [ref.R_IN_LEN, h(in_len)], [ref.R_OUT_MAX, h(out_max)]] + \
        [[ref.OUT_BUF0 + j, "0x0"] for j in range(4)]
    return {"id": gid, "writes": w, "poll": poll(op, 0, 0), "reads": r, "deltas": [[ref.R_OP_COUNT, 1]]}


def build():
    rng = random.Random(SEED)
    ref.selfcheck()
    segs = make_segments(rng)
    groups = []
    meta = {"segments": [], "errors": []}
    cls_count = Counter()
    lens = Counter()
    err_groups = []
    # 报错组按段穿插（每 25 段后放一个），保证报错之后的段照常
    err_specs = []
    for vid, s, om, res, st, out in ref.DEC_VECTORS:
        if res != "ok":
            err_specs.append(("dec", vid, s, om))
    err_specs += [
        ("dec", "trunc_lit128_end", b"\x7F" + bytes(range(100)), 4096),
        ("dec", "trunc_after_segs", b"\x81\x41\x02\x01\x02\x03\xFE\x09\x05\x01", 4096),
        ("dec", "over_exact_minus1", b"\x81\x41\x81\x42", 255),
        ("dec", "over_full4096_plus1", b"\x81\x41" * 32 + b"\x00\x42", 4096),
        ("dec", "trunc_8192_end", b"\x80" * 8190 + b"\x05\x41", 4096),
        ("rej", "enc_in_4097", "enc", 4097, 0),
        ("rej", "enc_in_2p32", "enc", 1 << 32, 0),
        ("rej", "dec_in_8193", "dec", 8193, 0),
        ("rej", "dec_om_4097", "dec", 0, 4097),
        ("rej", "dec_om_2p63", "dec", 0, 1 << 63),
    ]
    ei = 0
    for si, (cls, data) in enumerate(segs):
        g1, enc = enc_group(f"BOARD_s{si:04d}_enc", data, rng)
        g2, res, out = dec_group(f"BOARD_s{si:04d}_dec", enc, len(data), rng)
        assert res == "ok" and out == data, f"segment {si}: reference round trip"
        groups += [g1, g2]
        base = cls.split("_")[0]
        cls_count[base] += 1
        lens[len(data)] += 1
        meta["segments"].append({"seg": si, "class": cls, "len": len(data), "enc_len": len(enc)})
        if si % 25 == 24 and ei < len(err_specs):
            e = err_specs[ei]
            if e[0] == "dec":
                _, name, s, om = e
                gid = f"BOARD_err{ei:02d}_{name}"
                g, r2, o2 = dec_group(gid, s, om, rng, extra_words=2)
                assert r2 != "ok", name
                meta["errors"].append({"id": gid, "result": r2, "out_len": len(o2)})
            else:
                _, name, op, il, om = e
                gid = f"BOARD_err{ei:02d}_rej_{name}"
                g = reject_group(gid, op, il, om)
                meta["errors"].append({"id": gid, "result": "reject"})
            groups.append(g)
            err_groups.append(gid)
            ei += 1
    while ei < len(err_specs):       # 余下的报错组放末尾，之后再放一对正常段
        raise AssertionError("error groups did not fit between segments")
    # ---- 自检：配对和覆盖
    enc_ids = [g["id"] for g in groups if g["id"].endswith("_enc")]
    dec_ids = [g["id"] for g in groups if g["id"].endswith("_dec")]
    assert len(enc_ids) == len(dec_ids) >= 500, (len(enc_ids), len(dec_ids))
    assert [i[:-4] for i in enc_ids] == [i[:-4] for i in dec_ids], "enc/dec groups not paired one to one"
    pos = {g["id"]: k for k, g in enumerate(groups)}
    for a, b in zip(enc_ids, dec_ids):
        assert pos[b] == pos[a] + 1, f"{a} not followed by its round trip {b}"
    assert len(set(pos)) == len(groups), "duplicate group ids"
    for L in (0, 1, 128, 129, 130, 4096):
        assert lens[L] >= 3, f"length {L} covered only {lens[L]} times"
    for c in ("same", "diff", "mixed", "distinct", "fixed"):
        assert cls_count[c] >= 10, f"class {c}: {cls_count[c]}"
    kinds = Counter(e["result"] for e in meta["errors"])
    assert kinds["trunc"] >= 5 and kinds["over"] >= 5 and kinds["reject"] >= 5, kinds
    doc = {"runs": 3, "groups": groups,
           "status": {"STATUS": ref.R_STATUS, "OUT_LEN": ref.R_OUT_LEN, "OP_COUNT": ref.R_OP_COUNT}}
    summary = {"segments": len(enc_ids), "enc_groups": len(enc_ids), "dec_groups": len(dec_ids),
               "error_groups": len(err_groups), "groups": len(groups), "classes": dict(cls_count),
               "error_kinds": dict(kinds), "bytes_total": sum(m["len"] for m in meta["segments"]),
               "len_0": lens[0], "len_1": lens[1], "len_128": lens[128], "len_129": lens[129],
               "len_130": lens[130], "len_4096": lens[4096]}
    return doc, summary


def replay(doc):
    """用 RegModel 按 board 的顺序把文件重放 runs 遍：写、（poll 看完成态）、读、delta。"""
    m = ref.RegModel()
    acc = 0
    for run in range(doc["runs"]):
        for g in doc["groups"]:
            before = {d[0]: m.read(d[0]) for d in g.get("deltas", [])}
            acc += 2 * len(before)
            for a, v in g["writes"]:
                m.write(a, int(v, 16))
                acc += 1
            for p in g.get("poll", []):
                got = m.read(p["register"])
                assert got & int(p["mask"], 16) == int(p["expect"], 16), f"run {run} {g['id']}: poll"
                acc += 1
            for a, v in g["reads"]:
                got = m.read(a)
                assert got == int(v, 16), f"run {run} {g['id']}: read {a:#x} {got:#x} != {v}"
                acc += 1
            for a, dv in g.get("deltas", []):
                assert (m.read(a) - before[a]) & ref.MASK64 == dv, f"run {run} {g['id']}: delta"
    return acc


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "board_vectors.json")
    doc, summary = build()
    acc = replay(doc)
    summary["model_accesses_3runs_poll_once"] = acc
    with open(out, "w") as f:
        json.dump(doc, f, separators=(",", ":"))
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    print("bytes", os.path.getsize(out))


if __name__ == "__main__":
    main()
