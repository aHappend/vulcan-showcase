"""Builder's bench model of spec/architecture.md §4..§6 (per-edge), order 20261226-896c3a.

Proves nothing (bench/); the Verifier's own model lives in tests/.
"""
from fractions import Fraction
import math


def frame_bits(data):
    return [1] + [(b >> i) & 1 for b in data for i in range(8)]


def tx_halves(data, D):
    """[(level, length)] of every half-bit of a frame (§4)."""
    H0 = D // 2
    H1 = D - H0
    out = []
    for v in frame_bits(data):
        out.append((1 - v, H0))
        out.append((v, H1))
    return out


def tx_cycles(data, D):
    """[(line, half)] for the cycles after edges S .. S + B*D - 1."""
    out = []
    for h, (lv, ln) in enumerate(tx_halves(data, D)):
        out += [(lv, h)] * ln
    return out


def loop_samples(data, D, flips):
    """the loopback line of a frame, one value per cycle from S (§6): flips = [(en, pos)] x 8"""
    fl = {p for en, p in flips if en}
    s = []
    for h, (lv, ln) in enumerate(tx_halves(data, D)):
        s += [lv ^ (1 if h in fl else 0)] * ln
    return s


def peer_samples(frames, D, eps, phase, gap_bits=3):
    """§5.1 peer: frames [bytes], P = D/(1+eps); returns x(e) for e = 0.. (integer sampling, left-closed)."""
    P = Fraction(D) / (1 + Fraction(eps))
    t0 = Fraction(phase) + 2
    segs = []          # (t_start, t_end, frame bits)
    for data in frames:
        bits = frame_bits(data)
        segs.append((t0, bits))
        t0 = t0 + len(bits) * P + gap_bits * P
    end = int(math.ceil(t0)) + 4 * D + 20
    x = [0] * end
    for (ts, bits) in segs:
        for k, v in enumerate(bits):
            a = ts + k * P
            m = a + P / 2
            b = a + P
            # cycles e with a <= e < m  -> not v ; m <= e < b -> v
            for e in range(int(math.ceil(a)), int(math.ceil(m))):
                x[e] = 1 - v
            for e in range(int(math.ceil(m)), int(math.ceil(b))):
                x[e] = v
    return x


class Rx:
    """§5.3, edge by edge.  edge(e, x, div) -> (byte or None, invalid count, (n, r) or None, started)"""

    def __init__(self):
        self.fr = False
        self.prev = 0

    def _commit(self, bit):
        self.sr |= bit << self.r
        self.r += 1
        if self.r == 8:
            self.out_byte = self.sr
            self.n += 1
            self.sr = 0
            self.r = 0

    def edge(self, e, x, div):
        tr = x != self.prev
        self.prev = x
        self.out_byte = None
        inv = 0
        end = None
        started = False
        if self.fr and e - self.L == self.E:
            end = (self.n, self.r)
            self.fr = False
        if self.fr:
            if e - self.A == self.TI:
                if self.P == 2:
                    self._commit(0)
                    inv += 1
                else:
                    self.P += 1
                self.A += self.D
            if tr:
                self.L = e
                d = e - self.A
                if d >= self.T:
                    inv += self.P
                    for _ in range(self.P):
                        self._commit(0)
                    self._commit(x)
                    self.A = e
                    self.P = 0
        elif tr and x == 1:
            self.fr = True
            self.A = self.L = e
            self.P = 0
            self.sr = 0
            self.r = 0
            self.n = 0
            self.D = div
            self.T = (3 * div + 3) >> 2
            self.TI = (5 * div + 3) >> 2
            self.E = (5 * div) >> 1
            started = True
        return self.out_byte, inv, end, started


def rx_run(x, div):
    """run the receiver over samples x; returns (events {e: (byte, inv, end)}, frames [(bytes, n, r)], invalid)"""
    rx = Rx()
    ev = {}
    frames = []
    cur = []
    invalid = 0
    for e, v in enumerate(x):
        b, inv, end, st = rx.edge(e, v, div)
        if end is not None:
            frames.append((cur, end[0], end[1]))
            cur = []
        if b is not None:
            cur.append(b)
        invalid += inv
        if b is not None or inv or end is not None:
            ev[e] = (b, inv, end)
    assert not rx.fr, "samples end inside a frame"
    return ev, frames, invalid


def loop_frame(data, D, flips):
    """expected receiver result of one loopback frame (receiver idle before it)."""
    x = [0] * 4 + loop_samples(data, D, flips) + [0] * (4 * D + 16)
    _, frames, invalid = rx_run(x, D)
    return frames, invalid
