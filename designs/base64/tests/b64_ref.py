"""base64 role: reference and register-level model (shared by the cocotb tests and the board generator).

Written from the contract and spec/architecture.md (sections 3-7), never from the RTL.
The reference is Python 3's base64 module (b64encode, b64decode(validate=True)); the error class
and position come from spec section 7's left-to-right rule (judge()), which selfcheck() holds
against the running Python's b64decode(validate=True) before anything uses it.
"""
import base64
import binascii
import itertools

M64 = (1 << 64) - 1

# register indices (spec section 3)
ID, CONTROL, STATUS, IN_LEN, OUT_LEN, ERR_POS, OP_COUNT = range(7)
IN_BUF = 0x400
OUT_BUF = 0x600
NWORDS = 512
ID_VALUE = 0x0000000042363401

ENC_MAX = 3072
DEC_MAX = 4096
MODE_ENC, MODE_DEC = 1, 2
OK, BAD_CHAR, BAD_PAD, BAD_LEN, TOO_LONG = 0, 1, 2, 3, 4
CLASS_NAME = {0: "OK", 1: "BAD_CHAR", 2: "BAD_PAD", 3: "BAD_LEN", 4: "TOO_LONG"}

ALPHABET = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
ALPHA_SET = frozenset(ALPHABET)
PAD = ord("=")

REG_NAMES = {ID: "ID", CONTROL: "CONTROL", STATUS: "STATUS", IN_LEN: "IN_LEN",
             OUT_LEN: "OUT_LEN", ERR_POS: "ERR_POS", OP_COUNT: "OP_COUNT"}


def reg_name(addr):
    if addr in REG_NAMES:
        return REG_NAMES[addr]
    if IN_BUF <= addr < IN_BUF + NWORDS:
        return f"IN_BUF[{addr - IN_BUF}]"
    if OUT_BUF <= addr < OUT_BUF + NWORDS:
        return f"OUT_BUF[{addr - OUT_BUF}]"
    return f"unmapped {addr:#x}"


def judge(text):
    """Spec section 7's rule: (class, position) of the first error, or (OK, 0)."""
    padded_done = False
    n = len(text)
    for i, c in enumerate(text):
        p = i % 4
        if c not in ALPHA_SET and c != PAD:
            return BAD_CHAR, i                      # rule 1, judged first
        if padded_done:
            return BAD_PAD, i                       # rule 2
        if c == PAD and p in (0, 1):
            return BAD_PAD, i                       # rule 3
        if p == 3 and text[i - 1] == PAD and c != PAD:
            return BAD_PAD, i                       # rule 4
        if p == 3 and c == PAD:
            padded_done = True                      # a group ending in padding
    if n % 4:
        return BAD_LEN, n                           # rule 5
    return OK, 0


def py_decode(text):
    """Python's strict decode: bytes, or None when it refuses the text."""
    try:
        return base64.b64decode(bytes(text), validate=True)
    except (binascii.Error, ValueError):
        return None


# spec section 7's table, every row: (text, class, position, output when OK)
TABLE = [
    (b"", OK, 0, b""),
    (b"QQ==", OK, 0, b"\x41"),
    (b"QR==", OK, 0, b"\x41"),
    (b"QUI=", OK, 0, b"\x41\x42"),
    (b"QQ=A", BAD_PAD, 3, None),
    (b"Q!", BAD_CHAR, 1, None),
    (b"QQ=", BAD_LEN, 3, None),
    (b"QQ=!", BAD_CHAR, 3, None),
    (b"QQ==!", BAD_CHAR, 4, None),
    (b"QQ==A", BAD_PAD, 4, None),
    (b"A=AA", BAD_PAD, 1, None),
    (b"QQQ==", BAD_PAD, 4, None),
    (b"QUJD=", BAD_PAD, 4, None),
    (b"=", BAD_PAD, 0, None),
    (b"QUI==", BAD_PAD, 4, None),
    (b"QQ==QQ==", BAD_PAD, 4, None),
    (b"QUJD\n", BAD_CHAR, 4, None),
    (b"QUJDR", BAD_LEN, 5, None),
]
# the table's note: space, bytes >= 0x80 and 0x00 are illegal characters too
EXTRA = [
    (b"QUJD ", BAD_CHAR, 4, None),
    (b"QUJD\x80", BAD_CHAR, 4, None),
    (b"QUJD\xff", BAD_CHAR, 4, None),
    (b"QUJD\x00", BAD_CHAR, 4, None),
    (b"QUJD", OK, 0, b"ABC"),
]

RFC_VECTORS = [(b"", b""), (b"f", b"Zg=="), (b"fo", b"Zm8="), (b"foo", b"Zm9v"),
               (b"foob", b"Zm9vYg=="), (b"fooba", b"Zm9vYmE="), (b"foobar", b"Zm9vYmFy")]


def selfcheck():
    """Assert the rule and the running Python agree, before any expectation is made from them."""
    for text, cls, pos, out in TABLE + EXTRA:
        got = judge(text)
        assert got == (cls, pos), f"rule on {text!r}: {got}, spec table says {(cls, pos)}"
        py = py_decode(text)
        assert (py is None) == (cls != OK), f"Python b64decode(validate=True) on {text!r}: {py!r}, rule says {CLASS_NAME[cls]}"
        if out is not None:
            assert py == out, f"Python decodes {text!r} to {py!r}, spec says {out!r}"
    for data, text in RFC_VECTORS:
        assert base64.b64encode(data) == text, f"b64encode({data!r}) = {base64.b64encode(data)!r}, RFC 4648 says {text!r}"
        assert py_decode(text) == data and judge(text) == (OK, 0)
    # exhaustive over a small alphabet that holds every kind of character
    n = 0
    for length in range(0, 7):
        for t in itertools.product(b"AQ=!/", repeat=length):
            text = bytes(t)
            cls, _ = judge(text)
            py = py_decode(text)
            assert (py is None) == (cls != OK), f"rule {CLASS_NAME[cls]} vs Python {py!r} on {text!r}"
            n += 1
    # every byte value at each position of a group
    for b in range(256):
        for p in range(8):
            text = bytearray(b"QUJDQUJD")
            text[p] = b
            cls, _ = judge(bytes(text))
            assert (py_decode(bytes(text)) is None) == (cls != OK), f"byte {b:#x} at {p}"
    return n


def compute(mode, in_len, buf):
    """Result of an operation started with IN_LEN=in_len on input buffer bytes buf (a list, None = never written).

    Returns (err_class, err_pos, output bytes)."""
    if mode == MODE_ENC:
        if in_len > ENC_MAX:
            return TOO_LONG, 0, b""
        data = buf[:in_len]
        assert None not in data, "test bug: encode input holds bytes never written"
        return OK, 0, base64.b64encode(bytes(data))
    if in_len > DEC_MAX:
        return TOO_LONG, 0, b""
    text = buf[:in_len]
    assert None not in text, "test bug: decode input holds bytes never written"
    text = bytes(text)
    cls, pos = judge(text)
    py = py_decode(text)
    assert (py is None) == (cls != OK), f"rule and Python disagree on {text!r}"
    if cls != OK:
        return cls, pos, b""
    return OK, 0, py


def word_of(stream, w, length=None):
    """64-bit little-endian word w of a byte stream; bytes at or past length read 0 (spec section 5)."""
    if length is None:
        length = len(stream)
    v = 0
    for k in range(8):
        j = 8 * w + k
        if j < length:
            v |= stream[j] << (8 * k)
    return v


def words_of(stream, filler=None):
    """The words that hold stream; the last word's bytes past its end are filler(k) (default 0)."""
    out = []
    for w in range((len(stream) + 7) // 8):
        v = 0
        for k in range(8):
            j = 8 * w + k
            b = stream[j] if j < len(stream) else (filler(j) if filler else 0)
            v |= (b & 0xFF) << (8 * k)
        out.append(v)
    return out


class State:
    """What the registers show (everything but IN_BUF)."""
    __slots__ = ("busy", "done", "error", "cls", "mode", "in_len", "out", "err_pos", "op_count")

    def __init__(self):
        self.busy = self.done = self.error = False
        self.cls = self.mode = self.in_len = self.err_pos = self.op_count = 0
        self.out = b""

    def copy(self):
        s = State()
        for k in self.__slots__:
            setattr(s, k, getattr(self, k))
        return s

    def status(self):
        return (int(self.busy) | int(self.done) << 1 | int(self.error) << 2
                | self.cls << 4 | self.mode << 8)

    def read(self, addr):
        if addr == ID:
            return ID_VALUE
        if addr == STATUS:
            return self.status()
        if addr == IN_LEN:
            return self.in_len
        if addr == OUT_LEN:
            return len(self.out)
        if addr == ERR_POS:
            return self.err_pos
        if addr == OP_COUNT:
            return self.op_count
        if OUT_BUF <= addr < OUT_BUF + NWORDS:
            return word_of(self.out, addr - OUT_BUF)
        return 0        # CONTROL, IN_BUF (write-only) and every unmapped index read 0


class Model:
    """Register-level model of spec sections 3-6.

    After an accepted start the model is pending: the design may finish on any edge s+1..s+16384,
    so a read then may show the busy state or the finished one (candidates()); the first read
    that shows the finished state settles it (settle())."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.in_buf = [None] * (NWORDS * 8)
        self.st = State()
        self.final = None           # the finished state while pending
        self.op = None              # description of the running/last op

    @property
    def pending(self):
        return self.final is not None

    def write(self, addr, val):
        """Apply a write sampled while the design's BUSY is what the model says.

        While pending, the caller must know the design is still busy at this edge (or settle later)."""
        val &= M64
        if self.pending:
            return "ignored_busy"
        if addr == IN_LEN:
            self.st.in_len = val
        elif IN_BUF <= addr < IN_BUF + NWORDS:
            w = addr - IN_BUF
            for k in range(8):
                self.in_buf[8 * w + k] = (val >> (8 * k)) & 0xFF
        elif addr == CONTROL:
            if val in (MODE_ENC, MODE_DEC):
                self._start(val)
                return "started"
            return "refused"
        return "written"

    def _start(self, mode):
        st = self.st
        st.busy, st.done, st.error, st.cls = True, False, False, 0
        st.err_pos, st.out, st.mode = 0, b"", mode
        st.op_count = (st.op_count + 1) & M64
        cls, pos, out = compute(mode, st.in_len, self.in_buf)
        fin = st.copy()
        fin.busy, fin.done = False, True
        fin.error, fin.cls, fin.err_pos, fin.out = cls != OK, cls, pos, out
        self.final = fin
        inp = bytes(b if b is not None else 0 for b in self.in_buf[:min(st.in_len, len(self.in_buf))])
        self.op = {"mode": "encode" if mode == MODE_ENC else "decode", "in_len": st.in_len,
                   "class": CLASS_NAME[cls], "pos": pos, "out_len": len(out), "input": inp}

    def settle(self):
        """The design has finished: the model takes the finished state."""
        if self.pending:
            self.st = self.final
            self.final = None

    def finish(self):
        self.settle()

    def read(self, addr):
        return self.st.read(addr)

    def candidates(self, addr):
        """(value if still busy, value if finished); one value when not pending."""
        if not self.pending:
            v = self.st.read(addr)
            return v, v
        return self.st.read(addr), self.final.read(addr)

    def describe(self):
        if not self.op:
            return "no operation since reset"
        o = self.op
        inp = o["input"]
        shown = inp[:24] + (b"..." if len(inp) > 24 else b"")
        tail = inp[-12:] if len(inp) > 24 else b""
        s = (f"{o['mode']} IN_LEN={o['in_len']} input[:24]={shown!r}"
             + (f" input[-12:]={tail!r}" if tail else "")
             + f" -> expected {o['class']}" + (f" at {o['pos']}" if o['class'] != "OK" else f", OUT_LEN {o['out_len']}"))
        return s


def status_word(mode, cls=OK, busy=False, done=True):
    return int(busy) | int(done) << 1 | int(cls != OK) << 2 | cls << 4 | mode << 8
