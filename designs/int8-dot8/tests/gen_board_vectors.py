#!/usr/bin/env python3
"""Writes tests/board_vectors.json: the board test of int8_dot8 (contract BOARD, BOARD_SIZE; spec section 6).

Every group writes (A = 0, B = 1, CLEAR = 5 only), then reads DOT (2), ACC (3) and COUNT (4) once each, with
absolute values from a sequential Python reference model (on the board every launch has long completed when the
group's reads come: writes and reads are microseconds apart, the launch latency is 60 ns). The board host reads
`status` (STATUS 6, COUNT 4, ACC 3) after every group.

The generator then re-reads the file it wrote and asserts the contract's board vector rules on it.
Run: python3 tests/gen_board_vectors.py   (deterministic: seed below)
"""
import json
import os
import random
import sys

SEED = 20261225
RUNS = 3
N_GROUPS = 2500
N_B2B = 320
N_CLEAR = 32
N_ALL_EXTREME = 240
M64 = (1 << 64) - 1
M32 = (1 << 32) - 1
A, B, DOT, ACC, COUNT, CLEAR, STATUS = range(7)
STATUS_REGS = {"STATUS": STATUS, "COUNT": COUNT, "ACC": ACC}
EXTREME_PAIRS = [(-128, -128), (-128, 127), (127, -128), (127, 127)]
SPECIAL = [-128, -127, -1, 0, 1, 126, 127]
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "board_vectors.json")


def pack(vals):
    w = 0
    for i, v in enumerate(vals):
        assert -128 <= v <= 127
        w |= (v & 0xFF) << (8 * i)
    return w


def lanes(w):
    return [((w >> (8 * i)) & 0xFF) - (256 if (w >> (8 * i + 7)) & 1 else 0) for i in range(8)]


def dot(a, b):
    return sum(x * y for x, y in zip(lanes(a), lanes(b))) & M64


def rlane(rng):
    return rng.choice(SPECIAL) if rng.random() < 0.35 else rng.randint(-128, 127)


def rword(rng):
    return pack([rlane(rng) for _ in range(8)])


class Seq:
    """Sequential reference: the board's view after each group (every launch completed)."""

    def __init__(self):
        self.a = self.dot = self.acc = self.count = 0

    def apply(self, writes):
        for idx, v in writes:
            if idx == A:
                self.a = v
            elif idx == B:
                self.dot = dot(self.a, v)
                self.acc = (self.acc + self.dot) & M64
                self.count = (self.count + 1) & M32
            elif idx == CLEAR:
                self.acc = 0
                self.count = 0
            else:
                raise AssertionError(f"write to {idx}")
        return self.dot, self.acc, self.count


# ---------------------------------------------------------------- group makers: each returns (kind, writes)
def g_random(rng):
    w = [(A, rword(rng))] if rng.random() < 0.7 else []
    return "rand", w + [(B, rword(rng))]


def g_lane_extreme(lane, combo):
    def make(rng):
        av, bv = [rlane(rng) for _ in range(8)], [rlane(rng) for _ in range(8)]
        av[lane], bv[lane] = EXTREME_PAIRS[combo]
        return f"lane{lane}_c{combo}", [(A, pack(av)), (B, pack(bv))]
    return make


def g_all_lanes(combo):
    def make(rng):
        a, b = EXTREME_PAIRS[combo]
        return f"all_c{combo}", [(A, pack([a] * 8)), (B, pack([b] * 8))]
    return make


def g_every_lane_extreme(rng):
    pairs = [EXTREME_PAIRS[rng.randrange(4)] for _ in range(8)]
    return "xlanes", [(A, pack([p[0] for p in pairs])), (B, pack([p[1] for p in pairs]))]


def g_b2b(rewrite_a):
    def make(rng):
        k = rng.randint(2, 16)
        w = [(A, rword(rng))] if rng.random() < 0.8 else []
        for j in range(k):
            if j and rewrite_a and rng.random() < 0.5:
                w.append((A, rword(rng)))
            w.append((B, rword(rng) if rng.random() < 0.85 else g_every_lane_extreme(rng)[1][1][1]))
        return ("b2b_a" if rewrite_a else "b2b"), w
    return make


def g_clear(rng):
    w = [(CLEAR, rng.getrandbits(64))]
    if rng.random() < 0.8:
        w.append((A, rword(rng)))
    for _ in range(rng.randint(1, 4)):
        w.append((B, rword(rng)))
    return "clear", w


def can_fail(vals, last):
    """vals = (dot, acc, count); last = what DOT and ACC last read before this group."""
    d, acc, _ = vals
    return (d not in (0, M64, last[DOT])) and (acc not in (0, M64, last[ACC]))


def generate():
    rng = random.Random(SEED)
    makers = []
    for lane in range(8):
        for combo in range(4):
            makers.append(g_lane_extreme(lane, combo))
    for combo in range(4):
        makers.append(g_all_lanes(combo))
    makers += [g_every_lane_extreme] * N_ALL_EXTREME
    makers += [g_b2b(i % 2 == 0) for i in range(N_B2B)]
    makers += [g_clear] * N_CLEAR
    while len(makers) < N_GROUPS - 1:
        makers.append(g_random)
    rng.shuffle(makers)

    def g_first(r):
        return "first_clear", [(CLEAR, r.getrandbits(64)), (A, rword(r)), (B, rword(r))]

    seq = Seq()
    last = {DOT: 0, ACC: 0, COUNT: 0}  # the reset state
    groups = []
    queue = [g_first] + makers
    i = 0
    while i < len(queue):
        mk = queue[i]
        for attempt in range(200):
            kind, w = mk(rng)
            trial = Seq()
            trial.__dict__.update(seq.__dict__)
            vals = trial.apply(w)
            if can_fail(vals, last):
                break
        else:
            # a fixed-value group that cannot follow the one before: put a random group in front of it
            queue.insert(i, g_random)
            continue
        seq = trial
        groups.append((kind, w, vals))
        last = {DOT: vals[0], ACC: vals[1], COUNT: vals[2]}
        i += 1
    # the run wraps: the last group against group 1 of the next run
    while True:
        first_vals = groups[0][2]
        lv = groups[-1][2]
        if first_vals[0] != lv[0] and first_vals[1] != lv[1]:
            break
        groups.pop()
        seq = Seq()
        for _, w, _ in groups:
            seq.apply(w)
        kind, w = g_random(rng)
        trial = Seq()
        trial.__dict__.update(seq.__dict__)
        vals = trial.apply(w)
        if can_fail(vals, {DOT: groups[-1][2][0], ACC: groups[-1][2][1]}):
            groups.append((kind, w, vals))
    return groups


def h(v):
    return f"0x{v:016x}"


def write_file(groups):
    out = {"runs": RUNS, "status": STATUS_REGS, "groups": []}
    for n, (kind, w, vals) in enumerate(groups, 1):
        out["groups"].append({
            "id": f"g{n:04d}_{kind}",
            "writes": [[idx, h(v)] for idx, v in w],
            "reads": [[DOT, h(vals[0])], [ACC, h(vals[1])], [COUNT, h(vals[2])]],
        })
    with open(OUT, "w") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    return out


def check_file(path):
    """Re-read the file and assert every board vector rule of the contract on it, by its own replay."""
    with open(path) as f:
        vec = json.load(f)
    gs = vec["groups"]
    assert vec["status"] == {"STATUS": 6, "COUNT": 4, "ACC": 3}
    assert len(gs) >= 2000, f"{len(gs)} groups, want >= 2000"
    ids = [g["id"] for g in gs]
    assert len(set(ids)) == len(ids), "group ids not unique"
    a = d = acc = count = 0
    launches = b2b = b2b_a = clears_mid = 0
    combos = set()
    all_m128 = False
    accesses = 0
    neg_acc = 0
    last = {DOT: 0, ACC: 0, COUNT: 0, STATUS: 0}
    reads_seq = []
    for n, g in enumerate(gs):
        assert set(g) <= {"id", "writes", "reads"}, g.keys()
        w = [(i, int(v, 16)) for i, v in g["writes"]]
        nb = sum(1 for i, _ in w if i == B)
        assert nb >= 1, f"{g['id']}: no launch"
        assert all(i in (A, B, CLEAR) for i, _ in w), f"{g['id']}: writes outside A, B, CLEAR"
        if n == 0:
            assert w[0][0] == CLEAR, "group 1 must write CLEAR before its launches"
        first_b = next(j for j, (i, _) in enumerate(w) if i == B)
        if n > 0 and any(i == CLEAR for i, _ in w[:first_b]):
            clears_mid += 1
        assert not any(i == CLEAR for i, _ in w[first_b:]), f"{g['id']}: CLEAR after a launch"
        if 2 <= nb <= 16:
            b2b += 1
            bpos = [j for j, (i, _) in enumerate(w) if i == B]
            if any(w[j][0] == A for j in range(bpos[0], bpos[-1])):
                b2b_a += 1
        for i, v in w:
            if i == A:
                a = v
            elif i == B:
                launches += 1
                d = dot(a, v)
                acc = (acc + d) & M64
                count = (count + 1) & M32
                for ln, (x, y) in enumerate(zip(lanes(a), lanes(v))):
                    if (x, y) in EXTREME_PAIRS:
                        combos.add((ln, x, y))
            else:
                acc = count = 0
        rd = [(i, int(v, 16)) for i, v in g["reads"]]
        idxs = [i for i, _ in rd]
        assert len(idxs) == len(set(idxs)), f"{g['id']}: an index read twice"
        assert sorted(idxs) == [DOT, ACC, COUNT], f"{g['id']}: reads {idxs}"
        want = {DOT: d, ACC: acc, COUNT: count}
        for i, v in rd:
            assert v == want[i], f"{g['id']}: read {i} expects {v:#x}, replay gives {want[i]:#x}"
        if d == 0x20000 and a == pack([-128] * 8) and w[-1] == (B, pack([-128] * 8)):
            all_m128 = True
        if acc >> 63:
            neg_acc += 1
        reads_seq.append((d, acc, count))
        accesses += len(w) + len(rd) + len(STATUS_REGS)
    # can-fail: every group's DOT and ACC differ from what those registers last read, and from 0 / all ones
    prev = (0, 0, 0)  # reset state before group 1 of run 1
    for run in range(RUNS):
        for n, vals in enumerate(reads_seq):
            p = prev if (run == 0 or n > 0) else reads_seq[-1]
            if run == 0 and n == 0:
                p = (0, 0, 0)
            assert vals[0] not in (0, M64, p[0]), f"group {n + 1} (run {run + 1}): DOT {vals[0]:#x} cannot fail"
            assert vals[1] not in (0, M64, p[1]), f"group {n + 1} (run {run + 1}): ACC {vals[1]:#x} cannot fail"
            prev = vals
    assert launches >= 3000, f"{launches} launches per run, want >= 3000"
    assert b2b >= 200, f"{b2b} back-to-back groups, want >= 200"
    assert b2b_a >= 50, f"{b2b_a} back-to-back groups with A rewritten between launches"
    assert clears_mid >= 20, f"{clears_mid} mid-file CLEAR groups, want >= 20"
    missing = [(ln, x, y) for ln in range(8) for x, y in EXTREME_PAIRS if (ln, x, y) not in combos]
    assert not missing, f"lane extreme combinations never launched: {missing}"
    assert all_m128, "no group with all eight lanes -128 x -128 reading DOT 0x20000"
    assert neg_acc >= 100, f"ACC negative in only {neg_acc} groups"
    return {"groups": len(gs), "launches_per_run": launches, "b2b_groups": b2b, "b2b_with_a_rewrite": b2b_a,
            "mid_clear_groups": clears_mid, "accesses_per_run": accesses, "negative_acc_groups": neg_acc,
            "lane_extreme_combos": len(combos)}


if __name__ == "__main__":
    groups = generate()
    write_file(groups)
    print(json.dumps(check_file(OUT), indent=1))
    sys.exit(0)
