"""Board vectors of ddr_dot_role (BOARD, BOARD_RUNS, BANDWIDTH): random int16 vectors and their Python reference.

usage: python tests/gen_board.py {results} {out} {job} [small]

Each group: the parameter registers 32..35 written, a job (expect done) whose mailbox words 0..2 are the exact
(dot product, sum(A), elements consumed), reads of DDR_A_BEATS (12) and DDR_B_BEATS (13) exact, JOB_CYCLES (7)
observed, and a readback of the 64 bytes at R (24 result bytes + 40 poison bytes the role must not touch). The data
(every beat the vectors touch, with nonzero filler before the first and after the last element) is uploaded once
before run 1; each group's result block is poisoned by an upload in the group (every run) and before run 1.
The large case (N = 8,388,608, A and B from DIMM A page starts) has label "large".
Placements, lengths and values follow the contract's board assumptions. The status registers are spec §2's.
"""

import hashlib
import json
import os
import sys

import numpy as np

M64 = (1 << 64) - 1
FLAT = 1 << 32

results_path, out_dir, job_dir = sys.argv[1], sys.argv[2], sys.argv[3]
small = len(sys.argv) > 4 and sys.argv[4] == "small"
os.makedirs(out_dir, exist_ok=True)
rng = np.random.default_rng(914420)


def beats(x, n):
    return x // 128, (x + 2 * n - 1) // 128


def dimm_beats(x, n):
    bf, bl = beats(x, n)
    b = np.arange(bf, bl + 1, dtype=np.int64)
    d = (b >> 5) & 1
    return int((d == 0).sum()), int((d == 1).sum())


def values(n, kind):
    if kind == "min":
        return np.full(n, -32768, dtype=np.int16)
    if kind == "max":
        return np.full(n, 32767, dtype=np.int16)
    if kind == "ext":
        return rng.choice(np.array([-32768, 32767, -32767, -1, 0, 1], dtype=np.int16), n)
    v = rng.integers(-32768, 32768, n, dtype=np.int64).astype(np.int16)
    if n >= 4:
        k = max(2, n // 64)
        idx = rng.integers(0, n, k)
        v[idx] = rng.choice(np.array([-32768, 32767], dtype=np.int16), k)
        v[idx[0]], v[idx[1 % k]] = -32768, 32767
    return v


# (id, N, placement, value kind)
CASES = [
    ("n1_same", 1, "same", "rand"), ("n2_diff", 2, "diff", "ext"), ("n3_half", 3, "half", "rand"),
    ("n63_offs", 63, "offs", "rand"), ("n64_eq", 64, "eq", "ext"), ("n65_halfa", 65, "halfA", "rand"),
    ("n127_diff", 127, "diff", "rand"), ("n129_same", 129, "same", "ext"), ("n2047_half", 2047, "half", "rand"),
    ("n2048_diff", 2048, "diff", "rand"), ("n2049_offs", 2049, "offs", "rand"), ("n777_eq", 777, "eq", "rand"),
    ("n5000_halfa", 5000, "halfA", "rand"), ("n40961_same", 40961, "same", "rand"),
    ("n123457_diff", 123457, "diff", "rand"), ("min_n100000", 100000, "same", "min"),
    ("max_n65535_half", 65535, "half", "max"), ("ext_n33333_diff", 33333, "diff", "ext"),
    ("n1184_top", 1184, "top", "rand"), ("min_n4096_eq", 4096, "eq", "min"),
    ("large", 8388608, "large", "rand"),
]
if small:
    CASES = [c for c in CASES if c[0] in ("n1_same", "n65_halfa", "n2049_offs", "n64_eq", "n1184_top")]


def place(k, n, kind):
    base = 0x4000_0000 + k * 0x0200_0000            # 32 MiB a case (small cases), DIMM A page start
    span = ((2 * n + 8191) // 8192 + 1) * 8192
    if kind == "same":
        return base, base + span
    if kind == "diff":
        return base, base + span + 4096
    if kind == "half":
        return base + 64, base + span + 4096 + 64 + 128 * int(rng.integers(0, 31))
    if kind == "halfA":
        return base + 4096 + 64 + 128 * int(rng.integers(0, 31)), base + span + 128 * 7
    if kind == "offs":
        return base + 64 * int(rng.integers(0, 64)), base + span + 64 * int(rng.integers(0, 128))
    if kind == "eq":
        x = base + 64 * int(rng.integers(0, 2)) + 128 * int(rng.integers(0, 32))
        return x, x
    if kind == "top":                                # A ends exactly at 2^32
        return FLAT - 2 * n, base + 4096 + 64
    if kind == "large":                              # both from DIMM A page starts
        return 0x1000_0000, 0x2000_0000
    raise ValueError(kind)


data_chunks, uploads, groups = [], [], []
data_off = 0
poison_chunks, poison_off = [], 0
summary = []
spans = []


def add_data(x, raw):
    global data_off
    data_chunks.append(raw)
    uploads.append({"file": None, "addr": hex(x), "offset": data_off, "bytes": len(raw)})
    data_off += len(raw)


for k, (gid, n, kind, vk) in enumerate(CASES):
    a, b = place(k, n, kind)
    va = values(n, vk)
    vb = va if a == b else values(n, vk)
    regions = [(a, va)] if a == b else [(a, va), (b, vb)]
    for x, v in regions:
        bf, bl = beats(x, n)
        img = rng.integers(1, 256, (bl - bf + 1) * 128, dtype=np.int64).astype(np.uint8)   # nonzero filler
        o = x - bf * 128
        img[o:o + 2 * n] = np.frombuffer(v.astype("<i2").tobytes(), dtype=np.uint8)
        add_data(bf * 128, img.tobytes())
        spans.append((bf * 128, (bl + 1) * 128, gid))
    dot = int(np.dot(va.astype(np.int64), vb.astype(np.int64)))
    sa = int(va.astype(np.int64).sum())
    # a cross-check of numpy's int64 sums with Python integers on the smaller vectors
    if n <= 200000:
        assert dot == sum(int(p) * int(q) for p, q in zip(va.tolist(), vb.tolist())) and sa == sum(va.tolist())
    want = [dot & M64, sa & M64, n]
    ab = [x + y for x, y in zip(dimm_beats(a, n), dimm_beats(b, n))]
    r = 0xC000_0000 + 0x2000 * k + 0x1000 * (k % 2) + 64 * ((k // 2) % 2)
    spans.append((r - r % 128, r - r % 128 + 128, gid + "_result"))
    poison = rng.integers(1, 256, 64, dtype=np.int64).astype(np.uint8).tobytes()
    expect = b"".join(w.to_bytes(8, "little") for w in want) + poison[24:]
    exp_name = f"expect_{gid}.bin"
    with open(os.path.join(out_dir, exp_name), "wb") as f:
        f.write(expect)
    poison_chunks.append(poison)
    group = {
        "id": f"BOARD_{gid}",
        "uploads": [{"file": None, "addr": hex(r), "offset": poison_off, "bytes": 64}],
        "writes": [[32, hex(a)], [33, hex(b)], [34, hex(n)], [35, hex(r)]],
        "job": {"expect": "done", "mailbox": [hex(w) for w in want]},
        "reads": [[12, hex(ab[0])], [13, hex(ab[1])]],
        "observe": [7],
        "readback": [{"addr": hex(r), "bytes": 64, "file": os.path.join(out_dir, exp_name), "offset": 0}],
    }
    if gid == "large":
        group["label"] = "large"
    groups.append(group)
    poison_off += 64
    summary.append({"id": gid, "n": n, "a": hex(a), "b": hex(b), "r": hex(r), "kind": kind, "values": vk,
                    "dot": dot, "sum_a": sa, "beats_a": ab[0], "beats_b": ab[1]})

# no two regions overlap (results apart from vectors)
spans.sort()
for (s0, e0, g0), (s1, e1, g1) in zip(spans, spans[1:]):
    assert e0 <= s1 or (g0 == g1), f"regions overlap: {g0} [{s0:#x},{e0:#x}) and {g1} [{s1:#x},{e1:#x})"
    assert all(0 <= s and e <= FLAT for s, e, _ in ((s0, e0, 0), (s1, e1, 0)))

data_path = os.path.join(out_dir, "data.bin")
with open(data_path, "wb") as f:
    for c in data_chunks:
        f.write(c)
poison_path = os.path.join(out_dir, "poison.bin")
with open(poison_path, "wb") as f:
    f.write(b"".join(poison_chunks))


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


dsha, psha = sha(data_path), sha(poison_path)
for u in uploads:
    u["file"], u["sha256"] = data_path, dsha
top_uploads = list(uploads)
for g in groups:
    u = g["uploads"][0]
    u["file"], u["sha256"] = poison_path, psha
    top_uploads.append(dict(u))         # poison before run 1 too
    rb = g["readback"][0]
vectors = {
    "runs": 3,
    "uploads": top_uploads,
    "groups": groups,
    "status": {"STATUS": 3, "REJECT_CAUSE": 36, "JOBS_DONE": 37, "STARTS_REJECTED": 38,
               "DIAG_RD_WAIT_A": 40, "DIAG_RD_WAIT_B": 41, "DIAG_IDLE_A": 42, "DIAG_IDLE_B": 43,
               "DIAG_WAIT_A": 44, "DIAG_WAIT_B": 45, "DIAG_CREDIT_A": 46, "DIAG_CREDIT_B": 47},
}
with open(os.path.join(job_dir, "vectors.json"), "w") as f:
    json.dump(vectors, f, indent=1)
with open(os.path.join(out_dir, "cases.json"), "w") as f:
    json.dump(summary, f, indent=1)

with open(results_path, "w") as f:
    json.dump({"metrics": {"vector_groups_made": len(groups), "upload_bytes": data_off + 2 * poison_off,
                           "large_read_beats": next((s["beats_a"] + s["beats_b"] for s in summary
                                                     if s["id"] == "large"), 0)},
               "units": {"upload_bytes": "B"},
               "design": {"what": "board vectors of ddr_dot_role, not a timing",
                          "numpy": np.__version__, "seed": 914420, "small": small,
                          "reference": "numpy int64 dot/sum (exact: |dot| <= 2^53), cross-checked with Python "
                                       "integers for N <= 200000",
                          "cases": [[s["id"], s["n"], s["kind"], s["values"]] for s in summary]}}, f, indent=1)
print(f"{len(groups)} groups, {data_off} data bytes")
