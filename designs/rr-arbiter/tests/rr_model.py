"""Reference model of rr_arbiter, written from spec/architecture.md sections 2..6 and the contract's register map.

Shared by the cocotb tests (tests/test_rr_arbiter.py) and the board vector generator (tests/gen_board_vectors.py).
Pure Python, no simulator imports.

State (spec section 3): REQ[7:0], PTR[2:0] (where the next search starts), GRANT[8:0] (valid + one-hot),
LAST[2:0], COUNT0..7[31:0].

Bus timing (spec section 2) is the caller's: a read at edge t returns `read()` of the state as every write of edges
< t left it (R2); a write applies at its edge (W1); reset wins over a write at the same edge.
"""

ADDR_BITS = 18
ADDR_MASK = (1 << ADDR_BITS) - 1
MASK64 = (1 << 64) - 1
MASK32 = (1 << 32) - 1

REQ = 0
STEP = 1
CLEAR = 2
GRANT = 3
LAST = 4
COUNT0 = 8
NREQ = 8

NAMES = {REQ: "REQ", STEP: "STEP", CLEAR: "CLEAR", GRANT: "GRANT", LAST: "LAST"}
NAMES.update({COUNT0 + i: f"COUNT{i}" for i in range(NREQ)})


def reg_name(addr: int) -> str:
    return NAMES.get(addr, f"unused[{addr:#07x}]")


def arbitrate(req: int, ptr: int):
    """Spec section 4: the first index in PTR, PTR+1, ..., PTR+7 (mod 8) whose REQ bit is 1; None if REQ == 0."""
    req &= 0xFF
    for k in range(NREQ):
        g = (ptr + k) % NREQ
        if (req >> g) & 1:
            return g
    return None


def _arbitrate_rotate(req: int, ptr: int):
    """The same pick written another way (rotate right by PTR, lowest set bit, rotate back): a cross-check only."""
    req &= 0xFF
    if req == 0:
        return None
    rot = ((req >> ptr) | (req << (NREQ - ptr))) & 0xFF
    low = (rot & -rot).bit_length() - 1
    return (low + ptr) % NREQ


class RRModel:
    def __init__(self):
        self.reset()

    # --- state changes -------------------------------------------------------------------------------------------
    def reset(self):
        """Spec section 6: every edge with rst_n = 0."""
        self.req = 0
        self.ptr = 0
        self.grant = 0
        self.last = 0
        self.counts = [0] * NREQ

    def clear(self):
        """Spec section 5: PTR, counters, GRANT, LAST to 0; REQ unchanged."""
        self.ptr = 0
        self.counts = [0] * NREQ
        self.grant = 0
        self.last = 0

    def step(self):
        """Spec section 4. Returns the granted index, or None for an idle step (REQ == 0)."""
        g = arbitrate(self.req, self.ptr)
        if g is None:
            self.grant = 0
            return None
        self.grant = (1 << 8) | (1 << g)
        self.last = g
        self.ptr = (g + 1) % NREQ
        self.counts[g] = (self.counts[g] + 1) & MASK32
        return g

    def write(self, addr: int, data: int):
        """One accepted register write (W1), decoded at all 18 bits (R6). Returns a short description."""
        assert 0 <= addr <= ADDR_MASK, f"index {addr:#x} outside the 18-bit range"
        data &= MASK64
        if addr == REQ:
            self.req = data & 0xFF
            return f"REQ<={self.req:#04x}"
        if addr == STEP:
            g = self.step()
            return f"STEP->{'idle' if g is None else g}"
        if addr == CLEAR:
            self.clear()
            return "CLEAR"
        return f"ignored write to {reg_name(addr)}"

    # --- reads -----------------------------------------------------------------------------------------------------
    def read(self, addr: int) -> int:
        """The 64-bit value a read of `addr` returns now (R2: the caller calls it before the edge's write applies)."""
        assert 0 <= addr <= ADDR_MASK, f"index {addr:#x} outside the 18-bit range"
        if addr == REQ:
            return self.req
        if addr == GRANT:
            return self.grant
        if addr == LAST:
            return self.last
        if COUNT0 <= addr < COUNT0 + NREQ:
            return self.counts[addr - COUNT0]
        return 0  # STEP, CLEAR, 5..7, 16..0x3FFFF

    def snapshot(self) -> dict:
        return {"req": self.req, "ptr": self.ptr, "grant": self.grant, "last": self.last,
                "counts": list(self.counts)}

    def describe(self) -> str:
        return (f"REQ={self.req:#04x} PTR={self.ptr} GRANT={self.grant:#05x} LAST={self.last} "
                f"COUNT={self.counts}")


def self_test():
    """Checks of the model against the contract's words; raises AssertionError on any break."""
    # The pick, two ways, every REQ and PTR.
    for ptr in range(NREQ):
        for req in range(256):
            a, b = arbitrate(req, ptr), _arbitrate_rotate(req, ptr)
            assert a == b, f"arbitrate({req:#x},{ptr})={a} rotate={b}"
            if req:
                assert (req >> a) & 1, "grant not among the requesters"
                # nothing set strictly between ptr and a (round-robin)
                for k in range((a - ptr) % NREQ):
                    assert not (req >> ((ptr + k) % NREQ)) & 1
    # All 8 requesting: 8 consecutive steps grant each exactly once, from any pointer.
    for start in range(NREQ):
        m = RRModel()
        m.write(REQ, 0xFF)
        if start:
            m.write(REQ, 1 << (start - 1))
            m.write(STEP, 0)
            m.write(REQ, 0xFF)
        assert m.ptr == start
        before = list(m.counts)
        got = [m.step() for _ in range(NREQ)]
        assert got == [(start + k) % NREQ for k in range(NREQ)], got
        assert [c - b for c, b in zip(m.counts, before)] == [1] * NREQ
    # Idle step: GRANT 0, the rest unchanged.
    m = RRModel()
    m.write(REQ, 0x01)
    m.write(STEP, 0)
    assert m.read(GRANT) == 0x101
    m.write(REQ, 0)
    s = m.snapshot()
    m.write(STEP, 0)
    assert m.read(GRANT) == 0 and m.ptr == s["ptr"] and m.last == s["last"] and m.counts == s["counts"]
    # CLEAR keeps REQ, next search from 0.
    m.write(REQ, 0xFF)
    m.write(STEP, 0)
    m.write(STEP, 0)
    m.write(CLEAR, 0)
    assert m.read(REQ) == 0xFF and m.read(GRANT) == 0 and m.read(LAST) == 0 and m.counts == [0] * 8
    assert m.step() == 0
    # Aliases are unused.
    m = RRModel()
    for a in (0x10000, 0x10001, 0x10002, 0x20003, 0x3FFFF):
        m.write(a, MASK64)
        assert m.read(a) == 0
    assert m.snapshot() == RRModel().snapshot()
    return True


if __name__ == "__main__":
    self_test()
    print("rr_model self_test ok")
