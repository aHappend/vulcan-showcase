#!/usr/bin/env python3
"""Generate tests/board_vectors.json, the board test of sync_fifo (spec/architecture.md §7).

Usage (from the workspace): PYTHONDONTWRITEBYTECODE=1 python3 tests/gen_board_vectors.py [out.json]

Fixed seed SEED, recorded in every group id (s5f1f0_eEE_gGGG_kind); the vectors format takes no other key.
Rerunning reproduces the file byte for byte; the sha256 is printed.

Each run (the board repeats the list `runs` = 3 times, no reset between) holds EPISODES episodes:
  start     CLEAR (random data), AE, AF (R-8 edge values across episodes); reads LEVEL, STATUS, AE, AF
  fill      groups of 1..24 pushes, then a POP in 40% of them, LEVEL, STATUS, to LEVEL 512 - j (j 0..3)
            (end levels clipped onto AE, AE+1, AF-1, AF where those lie inside)
  overflow  j accepted pushes + 1..3 dropped pushes; reads LEVEL (512), STATUS (full, OVERFLOW newly set)
  head      POP (the head, unchanged by the dropped pushes), LEVEL, STATUS
  drain     one POP a group (a push before it in 15% of them), LEVEL, STATUS, to exactly LEVEL 0: every level
            and so every threshold edge is read on the way down
  underflow POP on empty (0), LEVEL, STATUS (UNDERFLOW newly set)
  after     push one word; POP it, LEVEL, STATUS (UNDERFLOW removed nothing, flags kept)
The board tools read each register index once per group (a second read of an index in one group is compared with
the first's value: [engine job]), so every group reads each index at most once: at most one POP.
Every expected value comes from fifo_model.FifoModel. Before writing, the generator checks that every group has a
read whose expected value differs from all zeros, from all ones and from what that register last read before the
group (the host's LEVEL/STATUS reads after every group included; power-up before run 1, the end of the previous
run before runs 2 and 3), and replays the whole file (3 runs from power-up) through a fresh model.
"""
import hashlib
import json
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fifo_model import AE, AF, CLEAR, DEPTH, LEVEL, MASK64, POP, PUSH, STATUS, THR_MASK, FifoModel  # noqa: E402

SEED = 0x5F1F0
RUNS = 3
EPISODES = 10
STATUS_REGS = {"LEVEL": LEVEL, "STATUS": STATUS}
POWER_UP = {LEVEL: 0, STATUS: 0x5, AE: 0, AF: 0x200, POP: 0}


EDGES = [1, 2, 510, 511, 512, 513, 1023, 1024, MASK64]   # R-8 edge values (1024 stored 0, all ones stored 1023)


def random_thr(rng):
    """A random threshold as written: mostly inside the levels, sometimes anywhere in 10 bits, sometimes a raw
    64-bit word (only bits [9:0] are stored)."""
    r = rng.random()
    if r < 0.7:
        return rng.randrange(1, 512)
    if r < 0.85:
        return rng.randrange(1024)
    return rng.getrandbits(64)


def thresholds(rng):
    """Written (AE, AF) per episode, drawn at random. Episode 0: AE random over 1..511 with random bits above
    bit 9 (the R-8 'upper bits ignored' case), AF = 0, so its STATUS (almost_full set) and AE/AF differ from
    power-up. Episodes 1..9: each takes one R-8 edge value (shuffled) on a random side, the other at random.
    Stored values differ from the episode before on both sides (the last episode against the first: the runs
    repeat)."""
    while True:
        edges = EDGES[:]
        rng.shuffle(edges)
        out = [((rng.getrandbits(54) << 10) | rng.randrange(1, 512), 0)]
        for e in edges:
            t = [random_thr(rng), e] if rng.random() < 0.5 else [e, random_thr(rng)]
            out.append(tuple(t))
        if all(out[i][k] & THR_MASK != out[i - 1][k] & THR_MASK for i in range(len(out)) for k in (0, 1)):
            return out


def word(rng):
    r = rng.random()
    if r < 0.03:
        return 0
    if r < 0.06:
        return MASK64
    return rng.getrandbits(64)


class Gen:
    def __init__(self):
        self.rng = random.Random(SEED)
        self.m = FifoModel()
        self.groups = []
        self.ep = 0

    def group(self, kind, writes, reads):
        """writes: [(addr, data)]; reads: [addr]. Applies them to the model, records the expected values."""
        m = self.m
        assert len(set(reads)) == len(reads), f"a group reads an index twice: {reads}"
        for a, d in writes:
            m.write(a, d)
        exp = [(a, m.read(a)) for a in reads]
        g = {"id": f"s{SEED:x}_e{self.ep:02d}_g{len(self.groups):04d}_{kind}"}
        if writes:
            g["writes"] = [[a, f"{d:#x}"] for a, d in writes]
        g["reads"] = [[a, f"{v:#x}"] for a, v in exp]
        self.groups.append(g)

    def boundaries(self):
        m = self.m
        return sorted({b for b in (m.ae, m.ae + 1, m.af - 1, m.af) if 0 < b < DEPTH})

    def episode(self, ae_w, af_w):
        """The board tools read each register index once per group ([engine job]: a second POP of one
        group compared with the first read), so a group reads every index at most once: at most one POP."""
        rng, m = self.rng, self.m
        self.group("start", [(CLEAR, rng.getrandbits(64)), (AE, ae_w), (AF, af_w)], [LEVEL, STATUS, AE, AF])
        j = rng.randrange(4)
        top = DEPTH - j
        # fill to `top`: 1..24 pushes, then a POP in 40% of the groups
        while m.level < top:
            lv = m.level
            k = rng.randint(1, 24)
            p = 1 if rng.random() < 0.4 else 0
            k = max(k, p + 1)
            end = lv + k - p
            if end >= top or lv + k > top:
                k, p, end = top - lv, 0, top
            else:
                inside = [b for b in self.boundaries() if lv < b < end]
                if inside:
                    end = inside[0]
                    k = end - lv + p
            assert lv + k <= DEPTH and k >= 1 and end > lv
            self.group("fill", [(PUSH, word(rng)) for _ in range(k)], [POP] * p + [LEVEL, STATUS])
        # overflow: j accepted pushes to 512, then 1..3 dropped; LEVEL 512, STATUS full with OVERFLOW newly set
        self.group("overflow", [(PUSH, word(rng)) for _ in range(j + rng.randint(1, 3))], [LEVEL, STATUS])
        assert m.of == 1 and m.level == DEPTH
        # the head pops out unchanged by the dropped pushes
        self.group("head", [], [POP, LEVEL, STATUS])
        # drain to 0: one POP a group, a push before it in 15% of the groups (back to 512 at the full edge)
        while m.level > 0:
            # a push keeps LEVEL as it was: only where the popped head (not 0, not all ones) shows the group's work
            k = 1 if rng.random() < 0.15 and m.level < DEPTH and m.q[0] not in (0, MASK64) else 0
            self.group("drain", [(PUSH, word(rng)) for _ in range(k)], [POP, LEVEL, STATUS])
        assert m.level == 0 and m.uf == 0
        # the empty POP that first sets UNDERFLOW
        self.group("underflow", [], [POP, LEVEL, STATUS])
        assert m.uf == 1
        # UNDERFLOW removed nothing: a word pushed after it pops out; flags stay
        self.group("after", [(PUSH, rng.getrandbits(64) | 1)], [POP, LEVEL, STATUS])

    def build(self):
        for self.ep, (a, b) in enumerate(thresholds(self.rng)):
            self.episode(a, b)
        return {"runs": RUNS, "groups": self.groups, "status": dict(STATUS_REGS)}


def check(vec):
    """Replay from power-up through a fresh model (3 runs); check every group can fail."""
    m = FifoModel()
    last = dict(POWER_UP)
    can_fail = 0
    acc = 0
    for run in range(vec["runs"]):
        for g in vec["groups"]:
            for a, d in g.get("writes", []):
                m.write(a, int(d, 16))
                acc += 1
            ok = False
            for a, v in g["reads"]:
                v = int(v, 16)
                got = m.read(a)
                assert got == v, f"run {run} group {g['id']}: model replay reads {got:#x} at {a}, file {v:#x}"
                if v not in (0, MASK64) and v != last.get(a, 0):
                    ok = True
                last[a] = v
                acc += 1
            assert ok, f"run {run} group {g['id']}: every read is what a do-nothing board would read"
            can_fail += 1
            for a in STATUS_REGS.values():
                last[a] = m.read(a)
                acc += 1
    return can_fail, acc // vec["runs"]


def dump(vec):
    lines = ["{", f' "runs": {vec["runs"]},', ' "status": ' + json.dumps(vec["status"]) + ",", ' "groups": [']
    gs = vec["groups"]
    for i, g in enumerate(gs):
        lines.append("  " + json.dumps(g, separators=(",", ":")) + ("," if i + 1 < len(gs) else ""))
    lines += [" ]", "}", ""]
    return "\n".join(lines)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "board_vectors.json")
    vec = Gen().build()
    can_fail, acc = check(vec)
    text = dump(vec)
    assert json.loads(text) == vec
    with open(out, "w") as f:
        f.write(text)
    gs = vec["groups"]
    kinds = {}
    for g in gs:
        k = g["id"].rsplit("_", 1)[1]
        kinds[k] = kinds.get(k, 0) + 1
    pops = sum(1 for g in gs for a, _ in g["reads"] if a == POP)
    pushes = sum(1 for g in gs for a, _ in g.get("writes", []) if a == PUSH)
    print(f"seed {SEED:#x}: {len(gs)} groups per run ({kinds}), {pushes} pushes, {pops} pops, "
          f"{acc} accesses per run incl. the host's status reads; {can_fail // RUNS} groups can fail per run")
    print(f"{out}: sha256 {hashlib.sha256(text.encode()).hexdigest()}")


if __name__ == "__main__":
    main()
