"""The Builder's own PackBits model, written from spec/architecture.md §5 and §6 (not evidence)."""


def encode(d: bytes) -> bytes:
    out = bytearray()
    lit = bytearray()
    i, L = 0, len(d)
    while i < L:
        r = 1
        while i + r < L and d[i + r] == d[i] and r < 128:
            r += 1
        if r >= 3:
            if lit:
                out.append(len(lit) - 1)
                out += lit
                lit = bytearray()
            out.append((257 - r) % 256)
            out.append(d[i])
            i += r
        else:
            lit.append(d[i])
            i += 1
            if len(lit) == 128:
                out.append(0x7F)
                out += lit
                lit = bytearray()
    if lit:
        out.append(len(lit) - 1)
        out += lit
    return bytes(out)


OK, TRUNC, OVER = "ok", "trunc", "over"


def decode(s: bytes, m: int):
    """Returns (result, output bytes)."""
    p, out, L = 0, bytearray(), len(s)
    while p < L:
        c = s[p]
        if c == 0x80:
            p += 1
            continue
        if c <= 0x7F:
            n, need = c + 1, c + 1
        else:
            n, need = 257 - c, 1
        if len(out) + n > m:
            return OVER, bytes(out)
        if L - p - 1 < need:
            return TRUNC, bytes(out)
        if c <= 0x7F:
            out += s[p + 1:p + 1 + n]
            p += 1 + n
        else:
            out += bytes([s[p + 1]]) * n
            p += 2
    return OK, bytes(out)
