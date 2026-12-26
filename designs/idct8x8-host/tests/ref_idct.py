"""IEEE 1180-1990's accuracy test of an 8 x 8 inverse DCT: its random block generator, the double-precision forward
and inverse transforms, and the limits on the errors of the integer IDCT under test against the double-precision one
(each rounded to an integer and clipped to -256 .. 255)."""

from __future__ import annotations

import math

# C[x][u] = c(u) cos((2 x + 1) u pi / 16) / 2: the orthonormal 1-D transform, c(0) = 1 / sqrt 2
C = [[(math.sqrt(0.5) if u == 0 else 1.0) * math.cos((2 * x + 1) * u * math.pi / 16) / 2 for u in range(8)]
     for x in range(8)]
CT = [list(r) for r in zip(*C)]

LIMITS = {"peak": 1, "pmse": 0.06, "omse": 0.02, "pme": 0.015, "ome": 0.0015}


class Rand:
    """The standard's generator: randx = randx * 1103515245 + 12345 (32 bits), a value in -L .. H from its bits
    1 .. 30."""

    def __init__(self, seed: int = 1):
        self.x = seed

    def __call__(self, lo: int, hi: int) -> int:
        self.x = (self.x * 1103515245 + 12345) & 0xFFFFFFFF
        v = (self.x & 0x7FFFFFFE) / float(0x7FFFFFFF)
        return int(v * (lo + hi + 1)) - lo


def _rows(m, a):
    """Each row r of the 8 x 8 block a through the matrix m: out[r][i] = sum_k m[i][k] a[r][k]."""
    return [[sum(mi[k] * ar[k] for k in range(8)) for mi in m] for ar in a]


def _t(a):
    return [list(r) for r in zip(*a)]


def fdct(f):
    """F[v][u] of the pixels f[y][x]."""
    return _t(_rows(CT, _t(_rows(CT, f))))


def idct(F):
    """f[y][x] of the coefficients F[v][u]."""
    return _t(_rows(C, _t(_rows(C, F))))


def rnd(x: float) -> int:
    return math.floor(x + 0.5)


def clip(x: int, lo: int, hi: int) -> int:
    return lo if x < lo else hi if x > hi else x


def block(rand: Rand, lo: int, hi: int, sign: int):
    """One test block: pixels in -lo .. hi (times sign), their DCT rounded and clipped to -2048 .. 2047, and the
    reference output (the double-precision IDCT of those coefficients rounded and clipped to -256 .. 255)."""
    f = [[sign * rand(lo, hi) for _ in range(8)] for _ in range(8)]
    F = [[clip(rnd(v), -2048, 2047) for v in r] for r in fdct(f)]
    return F, reference(F)


def reference(F):
    return [[clip(rnd(v), -256, 255) for v in r] for r in idct(F)]


class Stats:
    def __init__(self):
        self.n = 0
        self.peak = 0
        self.se = [0.0] * 64
        self.e = [0.0] * 64

    def add(self, got, ref):
        self.n += 1
        for y in range(8):
            for x in range(8):
                d = got[y][x] - ref[y][x]
                self.peak = max(self.peak, abs(d))
                self.se[8 * y + x] += d * d
                self.e[8 * y + x] += d

    def result(self):
        n = self.n
        return {"peak": self.peak, "pmse": max(s / n for s in self.se), "omse": sum(self.se) / (64 * n),
                "pme": max(abs(s) / n for s in self.e), "ome": abs(sum(self.e)) / (64 * n)}

    def failures(self):
        r = self.result()
        return {k: v for k, v in r.items() if v > LIMITS[k]}
