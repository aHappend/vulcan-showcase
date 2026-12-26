"""Generate tests/board_vectors.json for the base64 role (softreg), per the contract's BOARD and BOARD_SCALE
and spec/architecture.md section 9.

    python3 tests/gen_board_vectors.py [out.json]

Every group sets its own preconditions (IN_BUF words, IN_LEN, CONTROL), polls STATUS until (BUSY,DONE)=(0,1),
then reads STATUS (MODE, ERROR, ERR_CLASS), OUT_LEN, ERR_POS, IN_LEN and the output words exactly (one word past
the output where there is room, which reads 0), with OP_COUNT as a delta of +1, so a board that does nothing
fails every group. Expectations come from Python's base64 (b64encode, b64decode(validate=True)) and spec
section 7's rule (b64_ref.judge), which b64_ref.selfcheck() holds to the running Python first.
The generator counts the groups of each kind and asserts the contract's numbers, then replays the whole file
(3 runs) through the register model b64_ref.Model and checks every expectation and that each group needs
nothing an earlier group wrote.
"""
import base64
import json
import random
import sys
from collections import Counter

sys.path.insert(0, __file__.rsplit("/", 1)[0] if "/" in __file__ else ".")
import b64_ref as R  # noqa: E402

SEED = 20261226
RUNS = 3
POLL = {"register": R.STATUS, "expect": "0x2", "mask": "0x3", "most_reads": 20000}
ILLEGAL = [0x00, 0x09, 0x0A, 0x0D, 0x20, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x29, 0x2A, 0x2C, 0x2D,
           0x2E, 0x3A, 0x3B, 0x3C, 0x3E, 0x3F, 0x40, 0x5B, 0x5C, 0x5D, 0x5E, 0x5F, 0x60, 0x7B, 0x7C, 0x7D, 0x7E,
           0x7F, 0x80, 0x9F, 0xAA, 0xC0, 0xC1, 0xE2, 0xFE, 0xFF]
TEXT_TAIL = [0x21, 0x3D, 0x00, 0xFF, 0x0A, 0x20, 0x41, 0x2F]     # bytes past IN_LEN in the last word: ignored


def hx(v):
    return f"0x{v & R.M64:x}"


class Gen:
    def __init__(self):
        self.rng = random.Random(SEED)
        self.groups = []
        self.kinds = Counter()

    def rbytes(self, n):
        return bytes(self.rng.getrandbits(8) for _ in range(n))

    def group(self, gid, kind, mode, stream, in_len, filler, expect_cls, expect_pos, expect_out, extra_reads=()):
        """One operation: writes, poll, exact reads, OP_COUNT delta."""
        writes = []
        if stream:
            for w, v in enumerate(R.words_of(stream, filler)):
                writes.append([R.IN_BUF + w, hx(v)])
        writes.append([R.IN_LEN, hx(in_len)])
        writes.append([R.CONTROL, hx(mode)])
        cls = expect_cls
        st = R.status_word(mode, cls)
        reads = [[a, hx(v)] for a, v in extra_reads]
        reads += [[R.STATUS, hx(st)], [R.OUT_LEN, hx(len(expect_out))], [R.ERR_POS, hx(expect_pos)],
                  [R.IN_LEN, hx(in_len)]]
        nw = (len(expect_out) + 7) // 8
        n_read = min(R.NWORDS, nw + 1)
        for w in range(n_read):
            reads.append([R.OUT_BUF + w, hx(R.word_of(expect_out, w))])
        g = {"id": gid, "writes": writes, "poll": [dict(POLL)], "reads": reads, "deltas": [[R.OP_COUNT, 1]]}
        self.groups.append((kind, g, {"mode": mode, "cls": cls, "pos": expect_pos, "out": expect_out,
                                      "in_len": in_len}))
        self.kinds[kind] += 1
        return g

    # ---- data segments --------------------------------------------------------------------------
    def segments(self):
        lengths = [self.rng.randint(0, R.ENC_MAX) for _ in range(500)] + [0, 1, 2, 3, 4, 3071, 3072]
        units = []
        for k, L in enumerate(lengths):
            data = self.rbytes(L)
            text = base64.b64encode(data)
            assert base64.b64decode(text, validate=True) == data
            kind_e = "seg_random_enc" if k < 500 else "seg_boundary_enc"
            kind_d = "seg_random_dec" if k < 500 else "seg_boundary_dec"
            tag = f"seg{k:03d}_len{L}"
            enc_fill = lambda j: self.rng.getrandbits(8)
            dec_fill = lambda j: self.rng.choice(TEXT_TAIL)
            units.append([
                ("enc", f"BOARD_{tag}_enc", kind_e, R.MODE_ENC, data, L, enc_fill, R.OK, 0, text),
                ("dec", f"BOARD_{tag}_dec", kind_d, R.MODE_DEC, text, len(text), dec_fill, R.OK, 0, data)])
        return units

    def rfc(self):
        units = []
        for i, (data, text) in enumerate(R.RFC_VECTORS):
            name = data.decode() or "empty"
            units.append([("enc", f"BOARD_rfc{i}_{name}_enc", "rfc_enc", R.MODE_ENC, data, len(data),
                           lambda j: self.rng.getrandbits(8), R.OK, 0, text)])
            units.append([("dec", f"BOARD_rfc{i}_{name}_dec", "rfc_dec", R.MODE_DEC, text, len(text),
                           lambda j: self.rng.choice(TEXT_TAIL), R.OK, 0, data)])
        return units

    # ---- error inputs ---------------------------------------------------------------------------
    def valid_text(self, length):
        """An unpadded valid text of exactly length characters (length a multiple of 4), or its prefix."""
        nb = 3 * ((length + 3) // 4)
        return bytearray(base64.b64encode(self.rbytes(nb)))[:length]

    def pick_group(self, groups, where):
        if where == "first":
            return 0
        if where == "last":
            return groups - 1
        return self.rng.randrange(1, groups - 1) if groups > 2 else groups // 2

    def errors(self):
        units = []
        n = Counter()

        def add(kind, cls, text, pos, mode=R.MODE_DEC, in_len=None, filler=None):
            text = bytes(text)
            got = R.judge(text)
            assert got == (cls, pos), f"generator bug: {kind} {text[:40]!r}...: rule gives {got}, built as {(cls, pos)}"
            assert R.py_decode(text) is None, f"generator bug: Python accepts {text[:40]!r}"
            n[kind] += 1
            gid = f"BOARD_err_{kind}_{n[kind]:03d}"
            units.append([("dec", gid, f"err_{kind}", mode, text, len(text) if in_len is None else in_len,
                           filler or (lambda j: self.rng.choice(TEXT_TAIL)), cls, pos, b"")])

        wheres = ["first", "middle", "last"]
        # BAD_CHAR: each illegal kind at the first, a middle and the last group, every position in a group
        for i in range(48):
            L = self.rng.choice([4, 8, 12, 64, 1024, 4096, self.rng.randrange(3, 1025) * 4])
            groups = L // 4
            where = wheres[i % 3]
            gi = self.pick_group(groups, where)
            p = i % 4
            t = self.valid_text(L)
            t[4 * gi + p] = ILLEGAL[i % len(ILLEGAL)]
            if i % 5 == 4:       # a later error of another class, never reported
                j = self.rng.randrange(4 * gi + p + 1, L + 1) if 4 * gi + p + 1 < L else None
                if j is not None and j < L:
                    t[j] = R.PAD
            add("badchar", R.BAD_CHAR, t, 4 * gi + p)
        # BAD_PAD: rule 3 (p=0, p=1), rule 4 ("xx=y"), rule 2 (a padded group before the end)
        for i in range(48):
            L = self.rng.choice([8, 12, 64, 1024, 4096, self.rng.randrange(3, 1025) * 4])
            groups = L // 4
            where = wheres[i % 3]
            rule = ["p0", "p1", "rule4", "rule2_one", "rule2_two", "rule2_late"][i % 6]
            gi = self.pick_group(groups, where)
            t = self.valid_text(L)
            if rule == "p0":
                t[4 * gi] = R.PAD; pos = 4 * gi
            elif rule == "p1":
                t[4 * gi + 1] = R.PAD; pos = 4 * gi + 1
            elif rule == "rule4":
                t[4 * gi + 2] = R.PAD; pos = 4 * gi + 3
            else:
                gi = min(gi, groups - 2)
                t[4 * gi + 3] = R.PAD
                if rule == "rule2_two":
                    t[4 * gi + 2] = R.PAD
                pos = 4 * gi + 4
                if rule == "rule2_late":
                    t[pos] = R.PAD          # '=' right after a padded group: still BAD_PAD there
            if i % 7 == 6 and pos + 1 < L:  # a later illegal character, never reported
                t[self.rng.randrange(pos + 1, L)] = 0x21
            add("badpad", R.BAD_PAD, t, pos)
        # padded group then a trailing '=' (length 5): "QUJD=" / "QUI==" / "QQ==="
        for t in (b"QUJD=", b"QUI==", b"QQ===", b"QQ==Q", b"QUI=QUI="):
            add("badpad", R.BAD_PAD, t, R.judge(t)[1])
        # BAD_LEN: lengths 1, 2, 3 mod 4, short and long, some ending "xx=" (the '=' at p=2 is not yet an error)
        for i in range(36):
            r = 1 + i % 3
            L = self.rng.choice([r, 4 + r, 8 + r, 100 + r, 4092 + r, 4 * self.rng.randrange(0, 1023) + r])
            t = self.valid_text(L)
            if r == 3 and i % 2:
                t[L - 1] = R.PAD
            add("badlen", R.BAD_LEN, t, L)
        # spec section 7's table: its error rows, each in its class
        name = {R.BAD_CHAR: "badchar", R.BAD_PAD: "badpad", R.BAD_LEN: "badlen"}
        for text, cls, pos, _ in R.TABLE + R.EXTRA:
            if cls != R.OK:
                add(name[cls], cls, text, pos)
        # TOO_LONG (LEN_LIMIT): encode and decode, whole 64-bit values
        too = [(R.MODE_ENC, 3073), (R.MODE_ENC, 4096), (R.MODE_ENC, 0x10000), (R.MODE_ENC, 1 << 32),
               (R.MODE_ENC, (1 << 63) | 1), (R.MODE_ENC, R.M64), (R.MODE_ENC, 0x2000 | 0x800),
               (R.MODE_DEC, 4097), (R.MODE_DEC, 0x10000), (R.MODE_DEC, (1 << 32) | 4096),
               (R.MODE_DEC, 1 << 63), (R.MODE_DEC, R.M64), (R.MODE_DEC, 0x2000 | 0x1000)]
        for mode, L in too:
            n["toolong"] += 1
            units.append([("x", f"BOARD_err_toolong_{n['toolong']:03d}", "err_toolong", mode, b"", L,
                           None, R.TOO_LONG, 0, b"")])
        return units, n

    def table_ok(self):
        units = []
        for i, (text, cls, pos, out) in enumerate(R.TABLE + R.EXTRA):
            if cls == R.OK and text:
                units.append([("dec", f"BOARD_table_ok_{i:02d}", "table_ok", R.MODE_DEC, text, len(text),
                               lambda j: self.rng.choice(TEXT_TAIL), R.OK, 0, out)])
        return units

    def build(self):
        seg = self.segments()
        rfc = self.rfc()
        err, ncls = self.errors()
        ok = self.table_ok()
        units = seg + rfc + err + ok
        # spread the RFC, error and table groups among the segments (each group stands on its own)
        head, rest = units[:1], units[1:]
        self.rng.shuffle(rest)
        units = head + rest
        first = True
        for unit in units:
            for (_, gid, kind, mode, stream, in_len, filler, cls, pos, out) in unit:
                extra = [(R.ID, R.ID_VALUE)] if first else ()
                first = False
                self.group(gid, kind, mode, stream, in_len, filler, cls, pos, out, extra)
        return ncls


def verify(gen, doc):
    """Replay the file through the register model, RUNS times, as the board tool applies it."""
    ids = [g["id"] for g in doc["groups"]]
    assert len(ids) == len(set(ids)), "duplicate group ids"
    m = R.Model()
    m.st.in_len = 0
    seen = {}
    for run in range(RUNS):
        for kind, g, exp in gen.groups:
            # self-contained: the group's own writes are all its operation reads
            fresh = R.Model()
            fresh.st = m.st.copy()
            before = m.st.op_count
            for model in (m, fresh):
                for a, v in g["writes"]:
                    model.write(a, int(v, 16))
                assert model.pending, f"{g['id']}: no start"
                model.settle()
            assert (fresh.st.cls, fresh.st.err_pos, fresh.st.out) == (m.st.cls, m.st.err_pos, m.st.out)
            st = m.st
            assert (st.mode, st.cls, st.err_pos, st.out) == (exp["mode"], exp["cls"], exp["pos"], exp["out"]), \
                f"{g['id']}: model {(st.mode, st.cls, st.err_pos, st.out[:16])} vs built {exp}"
            assert (m.read(R.STATUS) & 0x3) == 0x2
            vals = []
            for a, v in g["reads"]:
                got = m.read(a)
                assert got == int(v, 16), f"{g['id']} run {run}: {R.reg_name(a)} model {got:#x}, file {v}"
                vals.append(got)
            assert (m.st.op_count - before) & R.M64 == 1
            if run == 0:
                seen[g["id"]] = vals
            else:
                assert seen[g["id"]] == vals
            # independent check of the expectation against Python, separate from the model
            inp = bytes(b for b in fresh.in_buf[:min(exp["in_len"], 4096)]) if exp["cls"] != R.TOO_LONG else b""
            if exp["mode"] == R.MODE_ENC and exp["cls"] == R.OK:
                assert exp["out"] == base64.b64encode(inp)
            elif exp["mode"] == R.MODE_DEC and exp["cls"] == R.OK:
                assert exp["out"] == base64.b64decode(inp, validate=True)
            elif exp["cls"] in (R.BAD_CHAR, R.BAD_PAD, R.BAD_LEN):
                assert R.py_decode(inp) is None


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "tests/board_vectors.json"
    n_self = R.selfcheck()
    gen = Gen()
    ncls = gen.build()
    doc = {"runs": RUNS,
           "groups": [g for _, g, _ in gen.groups],
           "status": {"STATUS": R.STATUS, "OUT_LEN": R.OUT_LEN, "ERR_POS": R.ERR_POS, "OP_COUNT": R.OP_COUNT}}
    k = gen.kinds
    # the contract's composition (BOARD_SCALE), asserted
    assert k["seg_random_enc"] == 500 and k["seg_random_dec"] == 500, k
    assert k["seg_boundary_enc"] == 7 and k["seg_boundary_dec"] == 7, k
    seg_lens = sorted(int(g["id"].split("_len")[1].split("_")[0]) for kind, g, _ in gen.groups
                      if kind == "seg_boundary_enc")
    assert seg_lens == [0, 1, 2, 3, 4, 3071, 3072], seg_lens
    rnd_lens = [int(g["id"].split("_len")[1].split("_")[0]) for kind, g, _ in gen.groups if kind == "seg_random_enc"]
    assert all(0 <= L <= 3072 for L in rnd_lens)
    assert k["rfc_enc"] == 7 and k["rfc_dec"] == 7, k
    n_err = sum(v for kk, v in k.items() if kk.startswith("err_"))
    assert n_err >= 100, n_err
    for c in ("err_badchar", "err_badpad", "err_badlen"):
        assert k[c] >= 20, (c, k[c])
    verify(gen, doc)
    total = len(doc["groups"])
    assert total >= 1128, total
    with open(out, "w") as f:
        json.dump(doc, f, separators=(",", ":"))
    acc = sum(len(g["writes"]) + len(g["reads"]) + 2 + 4 for g in doc["groups"])
    print(f"selfcheck {n_self} inputs; groups {total}; kinds {dict(sorted(k.items()))}; errors {n_err}")
    print(f"random lengths: min {min(rnd_lens)} max {max(rnd_lens)} mean {sum(rnd_lens) / len(rnd_lens):.0f}")
    print(f"accesses per run without polls ~{acc}")


if __name__ == "__main__":
    main()
