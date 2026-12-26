"""写 tests/board_vectors.json（spec V-3），固定种子；打印并断言每一类的组数和包数，再用寄存器模型按板测工具的顺序重放全文件 3 遍核对。

用法：python3 tests/gen_board_vectors.py [输出路径]
"""

import json
import random
import sys
from collections import Counter

import cobs_cases as cases
from cobs_ref import ERR_TRUNC, ERR_LONG, ERR_EMPTY
from cobs_model import (Role, words_of, enc_bound, dec_bound, wait_count, M64, ID, STATUS, MODE, STICKY_CLEAR,
                        ENC_COMMIT, DEC_GO, RES_CLEAR, ENC_LEN, RES_COUNT, RES_LEN0, ENC_COUNT, GOOD_COUNT,
                        ERR_COUNT, ERR_TRUNC_R, ERR_LONG_R, ERR_EMPTY_R, OVF_COUNT, REJ_COUNT, DEC_BYTES, TX_DATA,
                        DIN_DATA, ENC_DATA, RES_DATA, WAIT, RES_WORDS_PER_SLOT)

RUNS = 3
STATUS_REGS = {"STATUS": STATUS, "ENC_LEN": ENC_LEN, "RES_COUNT": RES_COUNT, "ENC_COUNT": ENC_COUNT,
               "GOOD_COUNT": GOOD_COUNT, "ERR_COUNT": ERR_COUNT, "OVF_COUNT": OVF_COUNT, "REJ_COUNT": REJ_COUNT,
               "DEC_BYTES": DEC_BYTES}
DELTA_REGS = (ENC_COUNT, GOOD_COUNT, ERR_COUNT, ERR_TRUNC_R, ERR_LONG_R, ERR_EMPTY_R, OVF_COUNT, REJ_COUNT, DEC_BYTES)
BUSY_FIELD = [{"mask": "0x1", "values": ["0x0", "0x1"]}]     # WAIT：只记录 busy（W-2）


def hx(v):
    return f"0x{v & M64:x}"


class Gen:
    def __init__(self):
        self.m = Role()
        self.groups = []
        self.alias = 0
        self.rng = random.Random(cases.SEED + 99)
        self.stats = Counter()

    def _wait_reads(self, n):
        out = []
        for _ in range(n):
            out.append([WAIT + self.alias, "0x0", BUSY_FIELD])
            self.alias = (self.alias + 1) % 0x20000
        return out

    def group(self, gid, writes, nwait, read_regs, cat):
        """writes：[(索引, 值)]；read_regs：在 WAIT 之后精确比对的索引（期望值由模型算）。"""
        m = self.m
        before = {a: m.read(a) for a in DELTA_REGS}
        for a, v in writes:
            m.write(a, v)
        m.finish()
        reads = self._wait_reads(nwait)
        reads += [[a, hx(m.read(a))] for a in read_regs]
        deltas = [[a, (m.read(a) - before[a]) & M64] for a in DELTA_REGS]
        g = {"id": gid, "writes": [[a, hx(v)] for a, v in writes], "reads": reads, "deltas": deltas}
        self.groups.append(g)
        self.stats[cat] += 1
        assert any(d for _, d in deltas), f"{gid}: no counter moves: a board that does nothing could pass it"
        return g

    def loop_packet(self, gid, p, cat):
        pad = [self.rng.randint(1, 255) for _ in range(8)]
        w = [(MODE, 1), (STICKY_CLEAR, 0), (RES_CLEAR, 1)]
        w += [(TX_DATA + i, v) for i, v in enumerate(words_of(p, pad))]
        w += [(ENC_COMMIT, len(p))]
        enc_words = (len(p) + 1 + (len(p) + 253) // 254 + 1 + 7) // 8      # 上限；实际按模型
        m = self.m
        # 读的列表要在写之后按模型知道 ENC_LEN：先算一份
        tmp_len = len(cases.encode(p))
        rr = [STATUS, ENC_LEN] + [ENC_DATA + i for i in range((tmp_len + 7) // 8)]
        rr += [RES_COUNT, RES_LEN0] + [RES_DATA + i for i in range((len(p) + 7) // 8)]
        g = self.group(gid, w, wait_count(enc_bound(len(p))), rr, cat)
        assert m.res_count == 1 and m.res_len[0] == len(p) and m.resbuf[0][:len(p)] == list(p)
        assert m.enc_len == tmp_len <= enc_words * 8
        return g

    def din_stream(self, gid, s, cat):
        assert 1 <= len(s) <= 8192
        pad = [self.rng.randint(1, 255) for _ in range(8)]
        w = [(MODE, 0), (STICKY_CLEAR, 0), (RES_CLEAR, 1)]
        w += [(DIN_DATA + i, v) for i, v in enumerate(words_of(s, pad))]
        w += [(DEC_GO, len(s))]
        # 结果槽：用参考解码预先算出来
        from cobs_ref import decode_stream, ERR_NONE
        goods = [d for e, d in decode_stream(s) if e == ERR_NONE][:4]
        rr = [STATUS, RES_COUNT] + [RES_LEN0 + k for k in range(4)]
        for k, d in enumerate(goods):
            rr += [RES_DATA + RES_WORDS_PER_SLOT * k + i for i in range((len(d) + 7) // 8)]
        g = self.group(gid, w, wait_count(dec_bound(len(s))), rr, cat)
        assert self.m.res_count == len(goods)
        return g

    def reject(self, gid, a, v, cat):
        w = [(MODE, 0), (STICKY_CLEAR, 0), (a, v)]
        return self.group(gid, w, 1, [STATUS, ENC_LEN, RES_COUNT], cat)


def build():
    gen = Gen()
    pk = cases.enc_packets()
    cats = Counter(cat for cat, _ in pk)
    # 1. 环回：每个包一组
    for i, (cat, p) in enumerate(pk):
        g = gen.loop_packet(f"loop_{i:04d}", p, "loop:" + cat)
        if i == 0:
            g["reads"].insert(0, [ID, hx(gen.m.read(ID))])
    # 2. 坏流
    bs = cases.bad_streams()
    for i, b in enumerate(bs):
        cls = {ERR_TRUNC: "trunc", ERR_LONG: "long", ERR_EMPTY: "empty"}.get(b["cls"], "mixed")
        gen.din_stream(f"err_{i:03d}_{cls}", b["stream"], "err:" + cls)
        gen.stats["err_kind:" + b["kind"]] += 1
        if b["follow_good"]:
            gen.stats["err_followed_by_good"] += 1
        gen.stats[f"err_prefix_good:{b['prefix_good']}"] += 1
    for name, s in (("user_example", [0x03, 0x11, 0x00, 0x22, 0x00]),
                    ("spec_d5_a", [0x03, 0x11, 0x00, 0x02, 0x22, 0x00]),
                    ("spec_d5_c", [0, 0, 1, 0, 2, 0x33, 0])):
        gen.din_stream(f"err_{name}", s, "err:spec_example")
    # 3. 直接解码的合法流
    for i, (cat, s, _) in enumerate(cases.direct_streams()):
        gen.din_stream(f"dec_{i:03d}_{cat}", s, "dec:" + cat)
    for cat, s, _ in cases.overflow_streams():
        gen.din_stream(f"dec_{cat}", s, "dec:overflow")
    # 4. 少量拒绝（ENC 的假设、R-3）
    for j, L in enumerate((0, 1025, (1 << 32) | 1, M64)):
        gen.reject(f"rej_enc_{j}", ENC_COMMIT, L, "reject:enc_commit")
    for j, N in enumerate((0, 8193)):
        gen.reject(f"rej_dec_{j}", DEC_GO, N, "reject:dec_go")
    doc = {"runs": RUNS, "groups": gen.groups, "status": STATUS_REGS}
    return doc, gen.stats, cats, bs


def replay(doc):
    """按板测工具的顺序重放：每遍每组：deltas 的前读、写、reads（逐个比对）、deltas 的后读；组后读 status。"""
    m = Role()
    last = {}
    exact_ok = 0
    accesses = 0
    for run in range(doc["runs"]):
        for g in doc["groups"]:
            before = {a: m.read(a) for a, _ in g["deltas"]}
            for a, v in g["writes"]:
                m.write(a, int(v, 16))
            m.finish()
            can = False
            for r in g["reads"]:
                a, want = r[0], int(r[1], 16)
                got = m.read(a)
                if len(r) == 2:
                    assert got == want, (run, g["id"], hex(a), hex(got), hex(want))
                    if want not in (0, M64) and last.get(a) != want:
                        can = True
                else:
                    assert (got & 1) in (0, 1)
                last[a] = got
            for a, d in g["deltas"]:
                assert (m.read(a) - before[a]) & M64 == d, (run, g["id"], hex(a))
                last[a] = m.read(a)
            for a in doc["status"].values():
                last[a] = m.read(a)
            accesses += len(g["writes"]) + len(g["reads"]) + 2 * len(g["deltas"]) + len(doc["status"])
            if run == 0 and can:
                exact_ok += 1
    return exact_ok, accesses // doc["runs"]


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "tests/board_vectors.json"
    doc, st, cats, bs = build()
    groups = doc["groups"]
    ids = [g["id"] for g in groups]
    assert len(set(ids)) == len(ids)
    # ---- 规模的断言（V-3）----
    n_random = st["loop:random"]
    assert n_random >= 3000, n_random
    for cat in cases.SPEC_CATS:
        assert st["loop:" + cat] >= 1, cat
    for cat in ("zeros_1", "zeros_254", "zeros_255", "zeros_1024", "nonzero_1", "nonzero_253", "nonzero_254",
                "nonzero_255", "nonzero_508", "nonzero_509", "nonzero_1024"):
        assert st["loop:" + cat] == 1, cat
    assert st["loop:zero_near_254k"] >= 20
    n_err = st["err:trunc"] + st["err:long"] + st["err:empty"] + st["err:mixed"] + st["err:spec_example"]
    assert n_err >= 100, n_err
    for cls in ("trunc", "long", "empty"):
        assert st["err:" + cls] >= 50, cls
    for k in cases.TRUNC_KINDS + cases.LONG_KINDS + cases.EMPTY_KINDS:
        assert st["err_kind:" + k] >= 3, k                 # 每种坏法都有，不是只轮询前几项
    for npre in range(4):
        assert st[f"err_prefix_good:{npre}"] >= 30
    assert st["err_followed_by_good"] >= 100
    assert st["dec:end254_paper"] >= 4 and st["dec:end254_short"] >= 4 and st["dec:multi"] >= 100
    assert st["dec:extra_zeros"] >= 10
    bad_frames = Counter()
    from cobs_ref import decode_stream
    for b in bs:
        for e, _ in decode_stream(b["stream"]):
            if e:
                bad_frames[e] += 1
    exact_ok, acc = replay(doc)
    print("groups", len(groups))
    for k in sorted(st):
        print(f"  {k}: {st[k]}")
    print("bad frames by class in the err groups (1 trunc, 2 long, 3 empty):", dict(bad_frames))
    print("loop packets:", sum(v for k, v in st.items() if k.startswith("loop:")),
          "random:", n_random, "specified:", sum(v for k, v in st.items() if k.startswith("loop:") and k != "loop:random"))
    print("err groups:", n_err, "dec legal groups:", sum(v for k, v in st.items() if k.startswith("dec:")))
    print("groups with an exact read that can fail by itself (not 0, not all ones, not its last value):",
          exact_ok, "of", len(groups), "; every group has a nonzero counter delta")
    print("accesses per run (my count, writes + reads + 2 x deltas + status):", acc)
    with open(out, "w") as f:
        json.dump(doc, f, separators=(",", ":"))
    print("wrote", out)


if __name__ == "__main__":
    main()
