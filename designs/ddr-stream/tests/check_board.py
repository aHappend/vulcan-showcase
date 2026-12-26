"""Independent check of the board vectors tests/board/board_vectors.json (ddr_dot_role).

usage: python tests/check_board.py {results} {out} tests/board/board_vectors.json

Read-only towards the test: it writes no vectors. From the vectors' uploads alone (top-level ones before run 1, then
each group's own), it rebuilds the DDR the role sees, takes each group's parameter writes (32 A, 33 B, 34 N, 35 R),
and recomputes as the contract defines it (elements little-endian int16 at X + 2i):
  - the 24 result bytes at R: dot = sum(A[i]*B[i]) (int64), sum(A[i]) (int64), N (uint64);
  - the 64 bytes each readback reads (the group's poison upload with the 24 result bytes over it): its outputs,
    which the engine compares with the readback files (same_work:<ID>);
  - the three mailbox words and DDR_A_BEATS / DDR_B_BEATS (the beats of [X//128, (X+2N-1)//128] per vector,
    DIMM = bit 12 of the beat's address): compared here with what the vectors expect, exit 1 on a difference.
Standard library only (exact Python integers).
"""

import array
import json
import os
import sys

results_path, out_dir, vec_path = sys.argv[1], sys.argv[2], sys.argv[3]
os.makedirs(out_dir, exist_ok=True)

V = json.load(open(vec_path))
num = lambda x: int(x, 0) if isinstance(x, str) else int(x)
_files: dict = {}


def fbytes(path: str) -> bytes:
    if path not in _files:
        _files[path] = open(path, "rb").read()
    return _files[path]


class Mem:
    """DDR as a list of uploads in order (a later one wins where they overlap)."""

    def __init__(self) -> None:
        self.ups: list[tuple[int, bytes]] = []

    def upload(self, u: dict) -> None:
        data = fbytes(u["file"])
        off, n = num(u.get("offset", 0)), num(u["bytes"])
        assert off + n <= len(data), f"upload {u} past the end of its file"
        self.ups.append((num(u["addr"]), data[off:off + n]))

    def write(self, addr: int, data: bytes) -> None:
        self.ups.append((addr, bytes(data)))

    def read(self, addr: int, n: int) -> bytes:
        buf, have = bytearray(n), bytearray(n)
        for a, d in self.ups:
            lo, hi = max(a, addr), min(a + len(d), addr + n)
            if lo < hi:
                buf[lo - addr:hi - addr] = d[lo - a:hi - a]
                have[lo - addr:hi - addr] = b"\x01" * (hi - lo)
        assert all(have), f"DDR [{addr:#x}, {addr + n:#x}) not wholly uploaded"
        return bytes(buf)


def beats(x: int, n: int) -> list[int]:
    c = [0, 0]
    for b in range(x // 128, (x + 2 * n - 1) // 128 + 1):
        c[(b >> 5) & 1] += 1
    return c


mem = Mem()
for u in V.get("uploads", []):
    mem.upload(u)

outputs, design_groups, bad = {}, [], []
for g in V["groups"]:
    gid = g["id"]
    for u in g.get("uploads", []):
        mem.upload(u)
    w = {num(i): num(v) for i, v in g["writes"]}
    a, b, n, r = w[32], w[33], w[34], w[35]
    va = array.array("h", mem.read(a, 2 * n))
    vb = array.array("h", mem.read(b, 2 * n))
    if sys.byteorder != "little":
        va.byteswap()
        vb.byteswap()
    dot = sum(x * y for x, y in zip(va, vb))
    sa = sum(va)
    m64 = (1 << 64) - 1
    want = [dot & m64, sa & m64, n]
    res = b"".join(v.to_bytes(8, "little") for v in want)
    mem.write(r, res)
    got_mb = [num(x) if not isinstance(x, list) else num(x[0]) for x in g["job"]["mailbox"]]
    if got_mb != want:
        bad.append(f"{gid}: mailbox expected by the vectors {[hex(x) for x in got_mb]}, recomputed "
                   f"{[hex(x) for x in want]}")
    bt = [0, 0]
    for x in (a, b):
        c = beats(x, n)
        bt = [bt[0] + c[0], bt[1] + c[1]]
    rd = {num(i): num(v) for i, v, *rest in g.get("reads", [])}
    if rd.get(12) != bt[0] or rd.get(13) != bt[1]:
        bad.append(f"{gid}: DDR_A/B_BEATS expected by the vectors {rd.get(12)}/{rd.get(13)}, recomputed {bt}")
    files = []
    for k, rb in enumerate(g.get("readback", [])):
        data = mem.read(num(rb["addr"]), num(rb["bytes"]))
        p = os.path.join(out_dir, f"{gid}_rb{k}.bin")
        with open(p, "wb") as f:
            f.write(data)
        files.append(p)
    outputs[gid] = files
    design_groups.append({"id": gid, "A": hex(a), "B": hex(b), "N": n, "R": hex(r), "dot": dot, "sum_a": sa,
                          "beats": bt})

with open(results_path, "w") as f:
    json.dump({"metrics": {"groups_checked": len(V["groups"]), "groups_differing": len(bad)},
               "design": {"what": "independent recomputation of the board vectors' expectations from their uploads "
                                  "(not a timing)", "vectors": vec_path, "arithmetic": "Python integers, exact",
                          "groups": design_groups, "differences": bad},
               "outputs": outputs}, f)
if bad:
    print("\n".join(bad))
    sys.exit(1)
