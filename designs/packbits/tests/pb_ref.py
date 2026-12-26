"""PackBits 参考模型（Verifier 按合同和 spec/architecture.md §3–§6 独立写，不看 RTL）。

- encode(data)            : spec §5 的贪心编码器，逐行照伪代码写
- decode(stream, out_max) : spec §6 的解码和判错模型，返回 (result, out_bytes)
                            result 为 "ok" / "trunc" / "over"
- RegModel                : 寄存器级模型（§3、§4）：主机写、启动、完成后的读出值
- selfcheck()             : spec 的固定向量 E1–E18、D1–D15、拒收向量和随机往返

仿真测试（test_*.py）和板测向量生成器（gen_board_vectors.py）共用本文件。
"""

# ---------------------------------------------------------------- 寄存器表（spec §3）
ID_VALUE = 0x5041434B42495453          # ASCII "PACKBITS"
R_ID, R_CTRL, R_IN_LEN, R_OUT_MAX, R_STATUS, R_OUT_LEN, R_OP_COUNT = range(7)
IN_BUF0 = 0x400                        # IN_BUF[0..1023]
OUT_BUF0 = 0x800                       # OUT_BUF[0..1023]，只用 0..515
IN_WORDS = 1024
OUT_WORDS = 1024
OUT_USED_WORDS = 516

ST_BUSY, ST_DONE, ST_TRUNC, ST_OVER, ST_LEN, ST_DEC = 0x1, 0x2, 0x4, 0x8, 0x10, 0x100

ENC_MAX_IN = 4096
ENC_MAX_OUT = 4128
DEC_MAX_IN = 8192
DEC_MAX_OUT = 4096
MASK64 = (1 << 64) - 1


# ---------------------------------------------------------------- 编码（spec §5）
def run_at(d, i, cap=128):
    """从 i 开始与 d[i] 相同的连续字节数，最多数到 cap。"""
    r = 1
    while i + r < len(d) and r < cap and d[i + r] == d[i]:
        r += 1
    return r


def encode(d):
    d = bytes(d)
    out = bytearray()
    lit = bytearray()
    i = 0
    L = len(d)
    while i < L:
        r = run_at(d, i, 128)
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


# ---------------------------------------------------------------- 解码和判错（spec §6）
def decode(s, out_max):
    """返回 (result, out)：result 为 "ok"、"trunc" 或 "over"；out 为出错之前各完整段的输出。"""
    s = bytes(s)
    L = len(s)
    M = out_max
    p = 0
    out = bytearray()
    while p < L:
        c = s[p]
        if c == 0x80:
            p += 1
            continue
        if c <= 0x7F:
            n = c + 1
            need = n
        else:
            n = 257 - c
            need = 1
        if len(out) + n > M:
            return "over", bytes(out)
        if L - p - 1 < need:
            return "trunc", bytes(out)
        if c <= 0x7F:
            out += s[p + 1:p + 1 + n]
            p += 1 + n
        else:
            out += bytes([s[p + 1]]) * n
            p += 2
    return "ok", bytes(out)


def dec_status(result):
    return {"ok": ST_DONE | ST_DEC, "trunc": ST_DONE | ST_DEC | ST_TRUNC,
            "over": ST_DONE | ST_DEC | ST_OVER}[result]


# ---------------------------------------------------------------- 字打包（合同：小端）
def words_of(b, nwords=None):
    """字节流 -> 64 位字列表（流的第 k 个字节在第 k/8 个字的 bits [8(k%8)+7:8(k%8)]）。"""
    b = bytes(b)
    if nwords is None:
        nwords = (len(b) + 7) // 8
    w = []
    for j in range(nwords):
        chunk = b[8 * j:8 * j + 8]
        chunk = chunk + bytes(8 - len(chunk))
        w.append(int.from_bytes(chunk, "little"))
    return w


def bound_cycles(op, in_len, out_len):
    """spec §4 的完成拍数上限 d − s。"""
    if op == "enc":
        return 8 * in_len + 64
    return 8 * (in_len + out_len) + 64


# ---------------------------------------------------------------- 寄存器级模型（spec §3、§4）
class RegModel:
    """单元的寄存器级模型。操作在 start() 里一次算完（完成态）；忙态读出值由 busy_value() 给出。

    in_buf 里没写过的字节记为 None：模型用到它就报错（测试自己保证写过）。
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.in_len = 0
        self.out_max = 0
        self.status = 0
        self.out_len = 0
        self.op_count = 0
        self.out = bytes()
        self.in_buf = [None] * (IN_WORDS * 8)
        self.last_op = None   # 最近一次启动的 (kind, accepted, in_len, out_len)

    # 主机写（只在不忙时调用：忙时的写由测试自己按“忽略”处理）
    def write(self, addr, data):
        data &= MASK64
        if addr == R_IN_LEN:
            self.in_len = data
        elif addr == R_OUT_MAX:
            self.out_max = data
        elif IN_BUF0 <= addr < IN_BUF0 + IN_WORDS:
            j = addr - IN_BUF0
            for i in range(8):
                self.in_buf[8 * j + i] = (data >> (8 * i)) & 0xFF
        elif addr == R_CTRL:
            return self.start(data)
        return None

    def _bytes(self, n):
        b = self.in_buf[:n]
        if any(x is None for x in b):
            raise AssertionError("模型：操作读到了没写过的 IN_BUF 字节（测试自身的错）")
        return bytes(b)

    def start(self, ctrl):
        """CTRL 写（不忙时）。返回 None（被忽略）、"reject" 或 "accept"。"""
        cmd = ctrl & 0x3
        if cmd in (0, 3):
            return None
        dec = cmd == 2
        B = ST_DEC if dec else 0
        if (not dec and self.in_len > ENC_MAX_IN) or \
           (dec and (self.in_len > DEC_MAX_IN or self.out_max > DEC_MAX_OUT)):
            self.status = ST_DONE | ST_LEN | B
            self.out_len = 0
            self.out = bytes()
            self.op_count = (self.op_count + 1) & MASK64
            self.last_op = ("dec" if dec else "enc", False, self.in_len, 0)
            return "reject"
        src = self._bytes(self.in_len)
        if dec:
            res, out = decode(src, self.out_max)
            self.status = dec_status(res)
        else:
            out = encode(src)
            self.status = ST_DONE
        self.out = out
        self.out_len = len(out)
        self.op_count = (self.op_count + 1) & MASK64
        self.last_op = ("dec" if dec else "enc", True, self.in_len, len(out))
        return "accept"

    # 不忙时的读出值
    def read(self, addr):
        if addr == R_ID:
            return ID_VALUE
        if addr == R_IN_LEN:
            return self.in_len
        if addr == R_OUT_MAX:
            return self.out_max
        if addr == R_STATUS:
            return self.status
        if addr == R_OUT_LEN:
            return self.out_len
        if addr == R_OP_COUNT:
            return self.op_count
        if OUT_BUF0 <= addr < OUT_BUF0 + OUT_WORDS:
            w = addr - OUT_BUF0
            if w >= OUT_USED_WORDS:
                return 0
            return words_of(self.out[:self.out_len], w + 1)[w] if 8 * w < self.out_len else 0
        return 0      # CTRL、IN_BUF、未列出的索引

    # 被接受的操作忙时（沿 s+1 .. d−1）的读出值；op_count_before 为启动前的计数
    def busy_value(self, addr, dec, op_count_before):
        if addr == R_STATUS:
            return ST_BUSY | (ST_DEC if dec else 0)
        if addr == R_OUT_LEN:
            return 0
        if addr == R_OP_COUNT:
            return op_count_before
        if OUT_BUF0 <= addr < OUT_BUF0 + OUT_WORDS:
            return 0
        return self.read(addr)


# ---------------------------------------------------------------- spec 的固定向量
def _h(s):
    return bytes.fromhex(s.replace(" ", ""))


def _alt(a, b, n):
    return bytes([a, b]) * n


ENC_VECTORS = [
    ("E1", _h("41 41"), _h("01 41 41")),
    ("E2", _h("41 41 42 42 42"), _h("01 41 41 FE 42")),
    ("E3", _h("41 42 42 42"), _h("00 41 FE 42")),
    ("E4", b"\x41" * 130, _h("81 41 01 41 41")),
    ("E5", b"\x41" * 129 + b"\x42", _h("81 41 01 41 42")),
    ("E6", _h("41 42 41 41 41 43"), _h("01 41 42 FE 41 00 43")),
    ("E7", b"", b""),
    ("E8", _h("41"), _h("00 41")),
    ("E9", _alt(0x10, 0x11, 63) + _h("10 FF FF 01"),
     _h("7F") + _alt(0x10, 0x11, 63) + _h("10 FF") + _h("01 FF 01")),
    ("E10", _alt(0x10, 0x11, 64) + _h("22 22 22"), _h("7F") + _alt(0x10, 0x11, 64) + _h("FE 22")),
    ("E11", _alt(0x10, 0x11, 63) + _h("33 33 44"), _h("7F") + _alt(0x10, 0x11, 63) + _h("33 33") + _h("00 44")),
    ("E12", b"\x41" * 131, _h("81 41 FE 41")),
    ("E13", b"\x41" * 256, _h("81 41 81 41")),
    ("E14", _h("41 41 42 42 43 43"), _h("05 41 41 42 42 43 43")),
    ("E15", _alt(0x10, 0x11, 64) + _h("55"), _h("7F") + _alt(0x10, 0x11, 64) + _h("00 55")),
    ("E16", _h("41 41 41"), _h("FE 41")),
    ("E17", b"\x07" * 4096, _h("81 07") * 32),
    ("E18", _alt(0x00, 0x01, 2048), (_h("7F") + _alt(0x00, 0x01, 64)) * 32),
]
# 补充表里写的输出长度
ENC_VECTOR_LENGTHS = {"E9": 132, "E10": 131, "E11": 131, "E12": 4, "E13": 4, "E14": 7, "E15": 131,
                      "E16": 2, "E17": 64, "E18": 4128}

DEC_VECTORS = [   # (id, stream, OUT_MAX, result, STATUS, out)
    ("D1", _h("02 41 42"), 4096, "trunc", 0x106, b""),
    ("D2", _h("00 41 FF"), 4096, "trunc", 0x106, _h("41")),
    ("D3", _h("FD 41"), 3, "over", 0x10A, b""),
    ("D4", _h("FD 41"), 4, "ok", 0x102, _h("41 41 41 41")),
    ("D5", _h("02 41 42"), 2, "over", 0x10A, b""),
    ("D6", b"", 0, "ok", 0x102, b""),
    ("D7", _h("80"), 0, "ok", 0x102, b""),
    ("D8", _h("00 41"), 0, "over", 0x10A, b""),
    ("D9", _h("80 00 41 80"), 1, "ok", 0x102, _h("41")),
    ("D10", _h("FF"), 4096, "trunc", 0x106, b""),
    ("D11", _h("7F"), 4096, "trunc", 0x106, b""),
    ("D12", _h("81 41"), 128, "ok", 0x102, b"\x41" * 128),
    ("D13", _h("81 41"), 127, "over", 0x10A, b""),
    ("D14", _h("FE 41 FE"), 4, "over", 0x10A, _h("41 41 41")),
    ("D15", _h("FE 41 FE"), 4096, "trunc", 0x106, _h("41 41 41")),
]

# 拒收固定向量（spec §6.1 末尾）：(id, op, IN_LEN, OUT_MAX, 期望 STATUS 或 None=接受)
LIMIT_VECTORS = [
    ("L_enc_4097", "enc", 4097, 0, 0x012),
    ("L_enc_2p32", "enc", 0x1_0000_0000, 0, 0x012),
    ("L_dec_in_8193", "dec", 8193, 0, 0x112),
    ("L_dec_om_4097", "dec", 0, 4097, 0x112),
    ("L_dec_om_2p63", "dec", 0, 0x8000_0000_0000_0000, 0x112),
]


def selfcheck():
    for vid, inp, want in ENC_VECTORS:
        got = encode(inp)
        assert got == want, f"{vid}: encode {got.hex()} != {want.hex()}"
        if vid in ENC_VECTOR_LENGTHS:
            assert len(got) == ENC_VECTOR_LENGTHS[vid], f"{vid}: len {len(got)}"
        res, back = decode(got, len(inp))
        assert res == "ok" and back == inp, f"{vid}: round trip {res}"
    for vid, s, om, res, st, out in DEC_VECTORS:
        r, o = decode(s, om)
        assert (r, o) == (res, out), f"{vid}: decode {r} {o.hex()} != {res} {out.hex()}"
        assert dec_status(r) == st, f"{vid}: status"
    m = RegModel()
    for vid, op, il, om, st in LIMIT_VECTORS:
        m.write(R_IN_LEN, il)
        m.write(R_OUT_MAX, om)
        r = m.start(1 if op == "enc" else 2)
        assert r == "reject" and m.status == st and m.out_len == 0, vid
    # 边界上被接受
    for j in range(IN_WORDS):
        m.write(IN_BUF0 + j, 0x8080808080808080)
    m.write(R_IN_LEN, 4096)
    assert m.start(1) == "accept"
    m.write(R_IN_LEN, 8192)
    m.write(R_OUT_MAX, 4096)
    assert m.start(2) == "accept" and m.status == 0x102 and m.out_len == 0
    # 随机往返、编码器从不出 0x80（作为控制字节）、最长 4128
    import random
    rng = random.Random(12345)
    for _ in range(3000):
        L = rng.choice([rng.randint(0, 300), rng.randint(0, 4096)])
        k = rng.choice([1, 2, 3, 4, 256])
        d = bytes(rng.randrange(k) for _ in range(L))
        e = encode(d)
        assert len(e) <= ENC_MAX_OUT
        r, back = decode(e, L)
        assert r == "ok" and back == d
        # 控制字节位置上没有 0x80
        p = 0
        while p < len(e):
            c = e[p]
            assert c != 0x80
            p += 2 + c if c <= 0x7F else 2
    return True


if __name__ == "__main__":
    selfcheck()
    print("selfcheck ok")
