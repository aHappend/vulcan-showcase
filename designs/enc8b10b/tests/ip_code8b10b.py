"""The 8b/10b code as IEEE 802.3 clause 36 defines it: table 36-1's 5b/6b and 3b/4b sub-blocks (RD- column; the RD+
column the complement of an unbalanced sub-block and of 111000 / 1100, D.x.A7 for x = 17, 18, 20 at RD- and 11, 13,
14 at RD+), table 36-2's twelve special groups in both columns, and the running-disparity rules of 36.2.4.4. A group
is a string abcdeifghj, a first on the line. Checked at import against rows the standard prints and against the
properties it states: every group's disparity 0 or +-2 as its column allows, one byte per group, no run longer than
5 and the comma 0011111 / 1100000 only at the start of K28.1, K28.5 and K28.7 in any two groups in a row (but after
K28.7, which clause 36 therefore keeps out of 1000BASE-X)."""

from __future__ import annotations

T6 = ["100111", "011101", "101101", "110001", "110101", "101001", "011001", "111000",
      "111001", "100101", "010101", "110100", "001101", "101100", "011100", "010111",
      "011011", "100011", "010011", "110010", "001011", "101010", "011010", "111010",
      "110011", "100110", "010110", "110110", "001110", "101110", "011110", "101011"]
T4 = ["1011", "1001", "0101", "1100", "1101", "1010", "0110", "1110"]
A7 = "0111"
K = {0x1C: ("0011110100", "1100001011"), 0x3C: ("0011111001", "1100000110"), 0x5C: ("0011110101", "1100001010"),
     0x7C: ("0011110011", "1100001100"), 0x9C: ("0011110010", "1100001101"), 0xBC: ("0011111010", "1100000101"),
     0xDC: ("0011110110", "1100001001"), 0xFC: ("0011111000", "1100000111"), 0xF7: ("1110101000", "0001010111"),
     0xFB: ("1101101000", "0010010111"), 0xFD: ("1011101000", "0100010111"), 0xFE: ("0111101000", "1000010111")}
ALL = [(b, 0) for b in range(256)] + [(b, 1) for b in K]


def disp(s):
    return s.count("1") - s.count("0")


def comp(s):
    return "".join("1" if c == "0" else "0" for c in s)


def rd_sub(s, rd):
    if disp(s) > 0 or s in ("000111", "0011"):
        return 1
    if disp(s) < 0 or s in ("111000", "1100"):
        return 0
    return rd


def rd_after(g, rd):
    return rd_sub(g[6:], rd_sub(g[:6], rd))


def sets_rd(g):
    return any(disp(s) or s in ("000111", "111000", "0011", "1100") for s in (g[:6], g[6:]))


def data_group(b, rd):
    x, y = b & 31, b >> 5
    s6 = T6[x]
    if rd and (disp(s6) or s6 == "111000"):
        s6 = comp(s6)
    rd4 = rd_sub(s6, rd)
    s4 = A7 if y == 7 and ((not rd4 and x in (17, 18, 20)) or (rd4 and x in (11, 13, 14))) else T4[y]
    if rd4 and (disp(s4) or s4 == "1100"):
        s4 = comp(s4)
    return s6 + s4


def group(b, k, rd):
    return K[b][rd] if k else data_group(b, rd)


def to_int(g):
    return sum(int(c) << i for i, c in enumerate(g))


def to_str(v):
    return "".join(str((v >> i) & 1) for i in range(10))


DECODE = {}  # group -> (byte, k, columns)
for _b, _k in ALL:
    for _rd in (0, 1):
        _g = group(_b, _k, _rd)
        _prev = DECODE.get(_g)
        assert _prev is None or _prev[:2] == (_b, _k), f"{_g} is two bytes"
        DECODE[_g] = (_b, _k, (_prev[2] if _prev else set()) | {_rd})


class Encoder:
    def __init__(self, rd=0):
        self.rd = rd

    def lane(self, b, k):
        """(code, kerr) for one lane: s_k with a byte not in table 36-2 sends the data group."""
        kv = bool(k) and b in K
        g = group(b, int(kv), self.rd)
        self.rd = rd_after(g, self.rd)
        return to_int(g), int(bool(k) and not kv)


class Decoder:
    def __init__(self):
        self.rd, self.known = 0, False

    def lane(self, code):
        """(byte, k, cerr, derr) for one received group; the running disparity by the rules on what was received."""
        g = to_str(code)
        hit = DECODE.get(g)
        cerr = hit is None
        derr = (not cerr) and self.known and self.rd not in hit[2]
        self.rd = rd_after(g, self.rd)
        self.known = self.known or sets_rd(g)
        return (0, 0, 1, 0) if cerr else (hit[0], hit[1], 0, int(derr))


def _check():
    rows = [(0xBC, 1, 0, "0011111010"), (0xBC, 1, 1, "1100000101"), (0xB5, 0, 0, "1010101010"),
            (0xB5, 0, 1, "1010101010"), (0x4A, 0, 0, "0101010101"), (0x00, 0, 0, "1001110100"),
            (0xFF, 0, 0, "1010110001"), (0xF1, 0, 0, "1000110111"), (0xEB, 0, 1, "1101001000")]
    for b, k, rd, want in rows:
        assert group(b, k, rd) == want, f"model: {b:#04x} k {k} RD{'+-'[rd == 0]} {group(b, k, rd)}, table {want}"
    for b, k in ALL:
        for rd in (0, 1):
            d = disp(group(b, k, rd))
            assert d in ((0, 2) if rd == 0 else (0, -2)), f"model: {b:#04x} k {k} disparity {d} at RD {rd}"
    for rd in (0, 1):
        for b1, k1 in ALL:
            g1 = group(b1, k1, rd)
            r1 = rd_after(g1, rd)
            for b2, k2 in ALL:
                w = g1 + group(b2, k2, r1)
                assert "111111" not in w and "000000" not in w, f"model: a run over 5 in {w}"
                if (b1, k1) != (0xFC, 1):
                    for off in (1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13):
                        assert w[off:off + 7] not in ("0011111", "1100000"), f"model: a comma at {off} of {w}"
    commas = {(b, k) for b, k in ALL for rd in (0, 1) if group(b, k, rd)[:7] in ("0011111", "1100000")}
    assert commas == {(0x3C, 1), (0xBC, 1), (0xFC, 1)}, f"model: commas in {commas}"


_check()
