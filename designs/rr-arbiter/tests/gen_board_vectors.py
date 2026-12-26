"""Generate tests/board_vectors.json, the board test of rr_arbiter, from tests/rr_model.py.

Deterministic: a fixed seed (SEED below), no other input. Regenerate with
    python3 tests/gen_board_vectors.py            (from the workspace root; writes tests/board_vectors.json)
    python3 tests/gen_board_vectors.py OUT.json   (writes elsewhere, e.g. to compare the sha256)

Layout (spec/architecture.md section 10, the contract's board-vector assumption, the Lead's decision #17010):
- runs 3; N_GROUPS groups, each exactly one STEP;
- per group, writes: [2 CLEAR] (only in CLEAR groups, first), [0 REQ], [1 STEP]; then reads REQ (0), GRANT (3),
  LAST (4), COUNT0..7 (8..15), each with its absolute expected value from the model;
- group 1 holds a CLEAR (each run starts from it); CLEARs spread through the file, each in a granting group;
- at least MIN_CLASS groups each of a single requester, REQ = 0xFF and REQ = 0, the rest random masks of 2..7 bits;
- no two adjacent idle groups; no group a do-nothing board passes (see check()); no `status` (the Lead's decision).
The generator checks every rule (check()) and exits non-zero if one breaks.
"""

import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rr_model as rm  # noqa: E402
from rr_model import CLEAR, COUNT0, GRANT, LAST, MASK64, REQ, STEP, RRModel  # noqa: E402

SEED = 20261225
RUNS = 3
N_GROUPS = 3200
N_SINGLE = 400
N_ALL = 400
N_IDLE = 400
CLEAR_EVERY = 100  # one CLEAR in each window of this many groups (window 0: group 1)
MIN_GROUPS = 3000
MIN_CLASS = 300
READS = [REQ, GRANT, LAST] + [COUNT0 + i for i in range(8)]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "board_vectors.json")


def hx(v):
    return f"0x{v:016x}"


def data_word(rng):
    """STEP / CLEAR data (ignored by the role): 0, all ones or random."""
    k = rng.randrange(3)
    return 0 if k == 0 else MASK64 if k == 1 else rng.getrandbits(64)


def random_mask(rng):
    while True:
        m = rng.randrange(1, 255)
        if 2 <= bin(m).count("1") <= 7:
            return m


def plan(rng):
    """The class of each group and which groups hold a CLEAR."""
    n_rand = N_GROUPS - N_SINGLE - N_ALL - N_IDLE
    busy = ["single"] * N_SINGLE + ["all"] * N_ALL + ["rand"] * n_rand
    rng.shuffle(busy)
    # idle groups go into distinct gaps after busy groups: never first, never two adjacent
    gaps = sorted(rng.sample(range(len(busy)), N_IDLE))
    classes = []
    gi = 0
    for i, c in enumerate(busy):
        classes.append(c)
        if gi < len(gaps) and gaps[gi] == i:
            classes.append("idle")
            gi += 1
    assert len(classes) == N_GROUPS
    # CLEARs: group 0, then one granting group in each window, never adjacent to another CLEAR
    clears = [0]
    for w in range(CLEAR_EVERY, N_GROUPS, CLEAR_EVERY):
        cand = [i for i in range(w, min(w + CLEAR_EVERY, N_GROUPS))
                if classes[i] != "idle" and i - clears[-1] > 1 and i != N_GROUPS - 1]
        clears.append(rng.choice(cand))
    return classes, set(clears)


def build():
    rng = random.Random(SEED)
    classes, clears = plan(rng)
    m = RRModel()  # the role as the image loads it: reset once
    groups = []
    meta = []
    prev = None  # (REQ, grant) of the group before
    first = None  # (REQ, grant) of group 1, which follows the last group in the next run
    for i, c in enumerate(classes):
        ptr = 0 if i in clears else m.ptr
        for _ in range(1000):
            if c == "single":
                req = 1 << rng.randrange(8)
            elif c == "all":
                req = 0xFF
            elif c == "idle":
                req = 0
            else:
                req = random_mask(rng)
            key = (req, rm.arbitrate(req, ptr))
            # two adjacent groups never read the same REQ and GRANT (the wrap to group 1 included)
            if key != prev and not (i == N_GROUPS - 1 and key == first):
                break
        else:
            raise AssertionError(f"group {i}: no REQ of class {c} differs from the group before")
        prev = key
        if i == 0:
            first = key
        req_data = req | ((rng.getrandbits(56) << 8) if rng.random() < 0.25 else 0)
        writes = []
        if i in clears:
            d = data_word(rng)
            writes.append([CLEAR, hx(d)])
            m.write(CLEAR, d)
        writes.append([REQ, hx(req_data)])
        m.write(REQ, req_data)
        d = data_word(rng)
        writes.append([STEP, hx(d)])
        g = m.step()
        reads = [[a, hx(m.read(a))] for a in READS]
        groups.append({"id": f"g{i:04d}", "writes": writes, "reads": reads})
        meta.append({"cls": c, "req": req, "clear": i in clears, "grant": g})
    return {"runs": RUNS, "groups": groups}, meta


def check(vec, meta):
    """Every rule of the file; raises AssertionError naming the first that breaks."""
    groups = vec["groups"]
    n = len(groups)
    assert vec["runs"] == RUNS == 3, "runs must be 3"
    assert set(vec) == {"runs", "groups"}, f"unexpected top-level keys {sorted(vec)} (no status: the Lead's decision)"
    assert n >= MIN_GROUPS, f"{n} groups < {MIN_GROUPS}"
    assert len({g["id"] for g in groups}) == n, "group ids not unique"
    # one STEP per group; write order [CLEAR] REQ STEP; reads exactly REQ GRANT LAST COUNT0..7
    for g, mt in zip(groups, meta):
        idx = [w[0] for w in g["writes"]]
        assert idx.count(STEP) == 1, f"{g['id']}: {idx.count(STEP)} STEP writes"
        want = ([CLEAR] if mt["clear"] else []) + [REQ, STEP]
        assert idx == want, f"{g['id']}: writes {idx}, want {want}"
        assert [r[0] for r in g["reads"]] == READS, f"{g['id']}: reads {[r[0] for r in g['reads']]}"
        assert set(g) == {"id", "writes", "reads"}, f"{g['id']}: keys {sorted(g)}"
    # classes, by the REQ value each group writes
    cnt = {"single": 0, "all": 0, "idle": 0, "rand": 0}
    for g in groups:
        req = int(g["writes"][-2][1], 16) & 0xFF
        cnt["idle" if req == 0 else "all" if req == 0xFF else "single" if bin(req).count("1") == 1 else "rand"] += 1
    for k in ("single", "all", "idle"):
        assert cnt[k] >= MIN_CLASS, f"class {k}: {cnt[k]} < {MIN_CLASS}"
    # CLEARs: the first group; spread; each in a granting group; none adjacent
    cl = [i for i, mt in enumerate(meta) if mt["clear"]]
    assert cl and cl[0] == 0, "group 1 must hold a CLEAR"
    assert len(cl) >= 10, f"only {len(cl)} CLEARs"
    gaps = [b - a for a, b in zip(cl, cl[1:])] + [n - cl[-1]]
    assert max(gaps) <= 2 * CLEAR_EVERY, f"CLEARs not spread: largest gap {max(gaps)}"
    assert min(gaps) >= 2, "two CLEAR groups adjacent"
    for i in cl:
        assert meta[i]["grant"] is not None, f"CLEAR group {i} does not grant"
    # no two adjacent idle groups, the wrap from the last group to group 1 of the next run included
    for i in range(n):
        j = (i + 1) % n
        assert not (meta[i]["cls"] == "idle" and meta[j]["cls"] == "idle"), f"idle groups {i},{j} adjacent"
    # independent replay: the file's writes applied to a fresh model for every run read what the file expects
    m = RRModel()
    for run in range(RUNS):
        for g in groups:
            for a, d in g["writes"]:
                m.write(a, int(d, 16))
            for a, e in g["reads"]:
                assert m.read(a) == int(e, 16), f"run {run + 1} {g['id']}: model reads {m.read(a):#x} at {a}, file {e}"
    # do-nothing boards: all zeros, all ones, still at the previous group's values (the previous group of the file;
    # for group 1 the last group of the previous run and the reset state the image loads with)
    vals = [[int(e, 16) for _, e in g["reads"]] for g in groups]
    reset_vals = [RRModel().read(a) for a in READS]
    for i, v in enumerate(vals):
        gid = groups[i]["id"]
        assert any(x != 0 for x in v), f"{gid}: every read expects 0 (an all-zero board passes)"
        assert any(x != MASK64 for x in v), f"{gid}: every read expects all ones"
        prev = vals[i - 1]  # i = 0: the last group (run k -> k+1)
        assert v != prev, f"{gid}: reads the same as the group before it ({groups[i - 1]['id']})"
        assert (v[0], v[1]) != (prev[0], prev[1]), f"{gid}: REQ and GRANT the same as the group before it"
        if i == 0:
            assert v != reset_vals, f"{gid}: reads the reset state"
    # the arbitration itself, from the contract's words, against the meta (a second look at the model's picks)
    m = RRModel()
    ptr = 0
    for g, mt in zip(groups, meta):
        if mt["clear"]:
            ptr = 0
        want = rm._arbitrate_rotate(mt["req"], ptr)
        assert want == mt["grant"], f"{g['id']}: grant {mt['grant']}, rotate pick {want}"
        if want is not None:
            ptr = (want + 1) % 8
    return cnt, cl


def main():
    rm.self_test()
    vec, meta = build()
    cnt, cl = check(vec, meta)
    out = sys.argv[1] if len(sys.argv) > 1 else OUT
    text = json.dumps(vec, separators=(",", ":"), indent=None)
    with open(out, "w", newline="\n") as f:
        f.write(text + "\n")
    n_acc = sum(len(g["writes"]) + len(g["reads"]) for g in vec["groups"])
    print(f"wrote {out}: {len(vec['groups'])} groups, runs {vec['runs']}, classes {cnt}, {len(cl)} CLEARs, "
          f"{n_acc} accesses per run")


if __name__ == "__main__":
    main()
