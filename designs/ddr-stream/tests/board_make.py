"""Make the board test of dotprod_role (the Verifier's): random int16 vectors A and B (extremes included), the
uploads, the expected result beats and the vectors file, in the board tool's format.

    python3 tests/board_make.py board|replay {out} {job} {results}

board: the groups of the contract's BOARD requirement, the last one `large` (N = 8,388,608, A and B starting on the
same DIMM, label "large", BANDWIDTH's). replay: the same groups with `large` replaced by `medium` (N = 100,000, same
DIMM) so board_replay takes minutes (spec/architecture.md section 9).

Layout (flat DDR addresses, DIMM = address bit 12): each vector 128-byte aligned, uploaded before run 1 with one
nonzero beat before it and two after it (none past 4 GiB), its last beat filled past N with nonzero int16 (half of
them -32768 or 32767), so a reader that sums past the end fails. Every result beat is poisoned in the uploads before
run 1 and again by an upload inside its group (every run), so a board that does nothing fails its readback in every
run. Per group: A, B, N, R into registers 32..35 (JOB_A_ADDR .. JOB_R_ADDR, aliases of mailbox words 0..3: the
board tools drive STAGE_ADDR/STAGE_DATA themselves); the job (expect done) with the 7 mailbox words A, B, N, R, DOT,
SUMA, COUNT compared exactly; DDR_A_BEATS / DDR_B_BEATS exact; STATUS = done | ddr_online; JOBS_STARTED and JOBS_DONE
+1, STARTS_REFUSED +0; JOB_CYCLES and the diagnostics observed; the 128-byte result beat read back byte for byte
(24 result bytes, then the group's poison).
"""

import hashlib
import json
import sys

import numpy as np

mode, out, job, results = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
assert mode in ("board", "replay"), mode
FLAT = 1 << 32
MAXN = 8 * 1024 * 1024
M64 = (1 << 64) - 1
BEAT = 128
rng = np.random.default_rng(20261225)


def nbeats(n):
    return (n + 63) // 64


def rand_vals(n, kind):
    if kind == "minmin":
        return np.full(n, -32768, np.int16)
    if kind == "maxmin":
        return np.full(n, 32767, np.int16)
    if kind == "min":
        return np.full(n, -32768, np.int16)
    v = rng.integers(-32768, 32768, n, dtype=np.int32).astype(np.int16)
    k = max(1, n // 8)
    idx = rng.integers(0, n, k)
    v[idx] = rng.choice(np.array([-32768, 32767, -1, 1], np.int16), k)
    return v


def nonzero(n):
    v = rng.integers(1, 32768, n, dtype=np.int32) * rng.choice(np.array([-1, 1], np.int32), n)
    ext = rng.random(n) < 0.5
    v[ext] = rng.choice(np.array([-32768, 32767], np.int32), int(ext.sum()))
    return v.astype(np.int16)


# (id, A, B, N, R, kind of A, kind of B)
GROUPS = [
    ("n1", 0x0010_0000, 0x0020_1000, 1, 0x0030_0000, "minmin", "minmin"),
    ("n1_max", 0x0040_1080, 0x0050_0100, 1, 0x0060_1000, "maxmin", "min"),
    ("n3", 0x0070_0000, 0x0080_0000, 3, 0x0090_1000, "rand", "rand"),
    ("n7", 0x00A0_1000, 0x00B0_1F80, 7, 0x00C0_0000, "rand", "rand"),
    ("n63", 0x00D0_0000, 0x00E0_1000, 63, 0x00F0_0000, "rand", "rand"),
    ("n65", 0x0100_0F80, 0x0110_1F80, 65, 0x0120_0000, "rand", "rand"),          # each spans two DIMMs
    ("n100", 0x0130_0480, 0x0140_1000, 100, 0x0150_1F80, "rand", "rand"),
    ("n2047", 0x0160_0000, 0x0170_1000, 2047, 0x0180_0000, "rand", "rand"),
    ("n2049", 0x0190_0000, 0x01A0_0000, 2049, 0x01B0_1000, "rand", "rand"),     # same DIMM
    ("n6001_same", 0x01C0_0800, 0x01D0_0800, 6001, 0x01E0_0000, "rand", "rand"),
    ("n6001_opp", 0x01F0_0000, 0x0200_1480, 6001, 0x0210_0000, "rand", "rand"),
    ("allmin", 0x0220_0000, 0x0230_0000, 4133, 0x0240_1000, "minmin", "minmin"),
    ("high", 0x9000_0F80, FLAT - BEAT * nbeats(2500), 2500, 0xC000_1F80, "rand", "rand"),
]
if mode == "board":
    GROUPS.append(("large", 0x1000_0000, 0x2000_0000, MAXN, 0x3000_0000, "rand", "rand"))
else:
    GROUPS.append(("medium", 0x1000_0000, 0x2000_0000, 100_000, 0x3000_0000, "rand", "rand"))

data = bytearray()
uploads = []
regions = []            # (start, end) of everything uploaded, to prove no overlap


def add_region(addr, raw):
    assert addr % 64 == 0 and len(raw) % 64 == 0 and addr + len(raw) <= FLAT
    for s, e in regions:
        assert addr + len(raw) <= s or e <= addr, f"overlap at {addr:#x}"
    regions.append((addr, addr + len(raw)))
    uploads.append({"file": f"{out}/data.bin", "sha256": None, "addr": hex(addr), "offset": len(data),
                    "bytes": len(raw)})
    data.extend(raw)


poison = bytearray()
groups = []
expected = {}
for gid, A, B, N, R, ka, kb in GROUPS:
    nb = nbeats(N)
    a = rand_vals(N, ka)
    b = rand_vals(N, kb)
    for addr, v in ((A, a), (B, b)):
        assert addr % BEAT == 0 and addr + BEAT * nb <= FLAT
        after = min(2, (FLAT - (addr + BEAT * nb)) // BEAT)
        body = np.concatenate([nonzero(64), v, nonzero(64 * nb - N), nonzero(64 * after)])
        add_region(addr - BEAT, body.astype("<i2").tobytes())
    dot = int(np.dot(a.astype(np.int64), b.astype(np.int64)))
    suma = int(a.astype(np.int64).sum())
    if N <= 200_000:                                   # a second reference in Python integers
        assert dot == sum(int(x) * int(y) for x, y in zip(a, b)) and suma == sum(int(x) for x in a)
    p = rng.integers(1, 256, BEAT, dtype=np.int32).astype(np.uint8).tobytes()
    res = (dot & M64).to_bytes(8, "little") + (suma & M64).to_bytes(8, "little") + N.to_bytes(8, "little")
    assert p[:24] != res
    poff = len(poison)
    poison.extend(p)
    exp = res + p[24:]
    expected[gid] = f"{out}/expect_{gid}.bin"
    with open(expected[gid], "wb") as f:
        f.write(exp)
    beats = [((x + BEAT * i) >> 12) & 1 for x in (A, B) for i in range(nb)]
    a_beats, b_beats = beats.count(0), beats.count(1)
    g = {"id": gid,
         "about": f"N {N}, A {A:#x}, B {B:#x}, R {R:#x}; dot {dot}, sum(A) {suma}; beats A {a_beats} B {b_beats}",
         "uploads": [{"file": f"{out}/poison.bin", "sha256": None, "addr": hex(R), "offset": poff, "bytes": BEAT}],
         "writes": [[32, hex(A)], [33, hex(B)], [34, hex(N)], [35, hex(R)]],     # JOB_A_ADDR .. JOB_R_ADDR
         "job": {"expect": "done",
                 "mailbox": [hex(A), hex(B), hex(N), hex(R), hex(dot & M64), hex(suma & M64), hex(N)]},
         "reads": [[12, hex(a_beats)], [13, hex(b_beats)], [3, "0x12"]],
         "deltas": [[9, 1], [10, 1], [14, 0]],
         "observe": [7, 24, 25, 26, 27, 28, 29],
         "readback": [{"addr": hex(R), "bytes": BEAT, "file": expected[gid], "offset": 0}]}
    if gid == "large":
        g["label"] = "large"
    groups.append(g)
    for s, e in regions:
        assert R + BEAT <= s or e <= R, f"result beat {R:#x} overlaps a vector region"
    regions.append((R, R + BEAT))
groups[0]["reads"] = [[0, "0xd0710016"], [1, "0x2"]] + groups[0]["reads"]

with open(f"{out}/data.bin", "wb") as f:
    f.write(data)
with open(f"{out}/poison.bin", "wb") as f:
    f.write(poison)
sha_d = hashlib.sha256(bytes(data)).hexdigest()
sha_p = hashlib.sha256(bytes(poison)).hexdigest()
for u in uploads:
    u["sha256"] = sha_d
pre_poison = []
for g in groups:
    u = g["uploads"][0]
    u["sha256"] = sha_p
    pre_poison.append(dict(u))
vectors = {
    "runs": 3,
    "uploads": uploads + pre_poison,
    "groups": groups,
    "status": {"STATUS": 3, "REJECT_CAUSE": 8, "JOBS_STARTED": 9, "JOBS_DONE": 10, "STARTS_REFUSED": 14,
               "JOB_CYCLES": 7, "DDR_A_BEATS": 12, "DDR_B_BEATS": 13, "DIAG_A_RD_WAIT": 24, "DIAG_B_RD_WAIT": 25,
               "DIAG_A_IDLE": 26, "DIAG_B_IDLE": 27, "DIAG_WAIT_A": 28, "DIAG_WAIT_B": 29},
}
with open(f"{job}/vectors.json", "w") as f:
    json.dump(vectors, f, indent=1)
with open(results, "w") as f:
    json.dump({"design": {"mode": mode, "seed": 20261225, "numpy": np.__version__,
                          "groups": [g["about"] for g in groups],
                          "upload_bytes": len(data) + len(poison),
                          "reference": "numpy int64 dot and sum (exact: |dot| <= 8 Mi x 2^30 = 2^53)"}}, f, indent=1)
