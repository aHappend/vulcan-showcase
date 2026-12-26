#!/usr/bin/env python3
"""对生成器的位级网络做数值核对（Builder 的快速检查，不是证据）。"""
import sys
import numpy as np
sys.path.insert(0, "bench")
from gen_mul16s import build, prune

def check(prefix, preenc=False, n=1_000_000, seed=1):
    g, outs, LMAX, stats = build(prefix, preenc)
    prune(g, outs)
    rng = np.random.default_rng(seed)
    edges = np.array([-32768, 32767, 0, 1, -1, -2, 2, 16384, -16384, 21845, -21846], dtype=np.int64)
    A = np.concatenate([np.repeat(edges, len(edges)), rng.integers(-32768, 32768, n)])
    B = np.concatenate([np.tile(edges, len(edges)), rng.integers(-32768, 32768, n)])
    env = {}
    for i in range(16):
        env[f"a{i}"] = ((A >> i) & 1).astype(bool)
        env[f"b{i}"] = ((B >> i) & 1).astype(bool)
    bit = lambda i: ((B >> i) & 1).astype(bool) if i >= 0 else np.zeros(len(B), bool)
    for j in range(8):
        b1, b0, bm = bit(2*j+1), bit(2*j), bit(2*j-1)
        env[f"eo{j}"] = b0 ^ bm
        env[f"et{j}"] = (b1 & ~b0 & ~bm) | (~b1 & b0 & bm)
        env[f"en{j}"] = b1
    T = np.ones(len(A), bool); F = np.zeros(len(A), bool)
    def val(x):
        if x == "1'b1": return T
        if x == "1'b0": return F
        return env[x]
    for (lvl, name, tmpl, ops) in g.defs:
        names = [f"_o{k}" for k in range(len(ops))]
        loc = {nm: val(o) for nm, o in zip(names, ops)}
        env[name] = eval(tmpl.format(*names), {}, loc)
    P = np.zeros(len(A), np.int64)
    for c, o in enumerate(outs):
        P |= val(o).astype(np.int64) << c
    want = (A * B) & 0xFFFFFFFF
    bad = np.nonzero(P != want)[0]
    print(prefix, preenc, "vectors", len(A), "mismatches", len(bad))
    if len(bad):
        k = bad[0]; print(" first", A[k], B[k], hex(P[k]), hex(want[k]))
    return len(bad) == 0

ok = all([check(p, e) for p in ("sklansky", "kogge-stone") for e in (False, True)])
sys.exit(0 if ok else 1)
