"""Python model of sync_fifo (spec/architecture.md R-3, R-4, R-7 .. R-10).

Shared by the cocotb bench (fifo_bus.py, test_sync_fifo.py) and the board-vector generator
(gen_board_vectors.py). Pure Python, no cocotb import.
"""
from collections import deque

DEPTH = 512
MASK64 = (1 << 64) - 1
THR_MASK = 0x3FF

PUSH, POP, LEVEL, STATUS, AE, AF, CLEAR = range(7)
NAMES = {PUSH: "PUSH", POP: "POP", LEVEL: "LEVEL", STATUS: "STATUS", AE: "AE", AF: "AF", CLEAR: "CLEAR"}

# STATUS bits
ST_EMPTY, ST_FULL, ST_AE, ST_AF, ST_UF, ST_OF = 1, 2, 4, 8, 16, 32


def reg_name(addr):
    return NAMES.get(addr, f"unmapped[{addr:#x}]")


def status_of(level, ae, af, uf, of):
    """STATUS word from its inputs (R-8): every bit from its own definition."""
    s = 0
    if level == 0:
        s |= ST_EMPTY
    if level == DEPTH:
        s |= ST_FULL
    if level <= ae:
        s |= ST_AE
    if level >= af:
        s |= ST_AF
    if uf:
        s |= ST_UF
    if of:
        s |= ST_OF
    return s


class FifoModel:
    def __init__(self):
        self.reset()

    def reset(self):
        self.q = deque()
        self.uf = 0
        self.of = 0
        self.ae = 0
        self.af = DEPTH

    @property
    def level(self):
        return len(self.q)

    def status(self):
        return status_of(len(self.q), self.ae, self.af, self.uf, self.of)

    def describe(self):
        return f"LEVEL {len(self.q)} UF {self.uf} OF {self.of} AE {self.ae} AF {self.af}"

    def read(self, addr):
        """A read sampled now: returns the value and applies its side effect (POP)."""
        if addr == POP:
            if self.q:
                return self.q.popleft()
            self.uf = 1
            return 0
        if addr == LEVEL:
            return len(self.q)
        if addr == STATUS:
            return self.status()
        if addr == AE:
            return self.ae
        if addr == AF:
            return self.af
        return 0  # PUSH, CLEAR and every unmapped index read 0

    def write(self, addr, data):
        data &= MASK64
        if addr == PUSH:
            if len(self.q) < DEPTH:
                self.q.append(data)
            else:
                self.of = 1
        elif addr == AE:
            self.ae = data & THR_MASK
        elif addr == AF:
            self.af = data & THR_MASK
        elif addr == CLEAR:
            self.q.clear()
            self.uf = 0
            self.of = 0
        # POP, LEVEL, STATUS and unmapped: ignored (R-9)

    def access(self, rd, wr, addr, data):
        """One edge's access (R-4: read and write at the same edge = the read alone).
        Returns the read's value, or None if no read."""
        if rd:
            return self.read(addr)
        if wr:
            self.write(addr, data)
        return None
