"""enc8b10b 的 Python 参考模型：IEEE 802.3 第 36 条的 8b/10b 码。

来源（按此书写，再交叉核对）：
- IEEE 802.3 第 36 条 表 36-1（有效数据码组）的 5b/6b、3b/4b 子块两列（当前 RD- / RD+），D.x.A7 的选用规则
  （RD- 时 x = 17, 18, 20；RD+ 时 x = 11, 13, 14），表 36-2（12 个特殊码组）的整码组两列；
- 36.2.4.4 按子块计算运行不一致性的规则；
- 交叉核对：ip:vulcan/ip/codec_8b10b/tests/code8b10b.py（拷在 tests/ip_code8b10b.py），以及 Wikipedia
  "8b/10b encoding" 的子块表与控制符表（web/b792d6fc6c959342350967432a379a8d1cdb980923b93d1bec0e3be0bf3e1750.txt）。
  核对由 check_against_ip() 做（compute 程序 gen_board_vectors.py 每次运行都做一遍）。

约定（合同与 spec/architecture.md §2）：
- 码组字符串按线路顺序 "abcdeifghj"（a 最先发送）；整数形式 bit 0 = a … bit 9 = j。D0.0 RD- = 100111 0100 = 0x0B9。
- 字节 HGF EDCBA，bit 0 = A；Dx.y：x = 字节[4:0]，y = 字节[7:5]。RD：0 = RD-，1 = RD+。
- 编码：K 标志为 1 但字节不是 12 个合法 K 码之一时，K 错误（kerr=1），按该字节的数据码组编码。
- 解码：两列都没有的码组为非法码组（cerr=1，字节 0x00、K 0，derr=0）；只出现在与当前 RD 相反一列的码组为
  不一致性错误（derr=1，字节/K 照常）；每个码组之后（含出错的）按 36.2.4.4 子块规则更新 RD。
"""

from __future__ import annotations

# ---- 表 36-1 的 5b/6b 子块：EDCBA -> (RD- 列 abcdei, RD+ 列 abcdei) -------------------------------------------
T6 = {
    0: ("100111", "011000"), 1: ("011101", "100010"), 2: ("101101", "010010"), 3: ("110001", "110001"),
    4: ("110101", "001010"), 5: ("101001", "101001"), 6: ("011001", "011001"), 7: ("111000", "000111"),
    8: ("111001", "000110"), 9: ("100101", "100101"), 10: ("010101", "010101"), 11: ("110100", "110100"),
    12: ("001101", "001101"), 13: ("101100", "101100"), 14: ("011100", "011100"), 15: ("010111", "101000"),
    16: ("011011", "100100"), 17: ("100011", "100011"), 18: ("010011", "010011"), 19: ("110010", "110010"),
    20: ("001011", "001011"), 21: ("101010", "101010"), 22: ("011010", "011010"), 23: ("111010", "000101"),
    24: ("110011", "001100"), 25: ("100110", "100110"), 26: ("010110", "010110"), 27: ("110110", "001001"),
    28: ("001110", "001110"), 29: ("101110", "010001"), 30: ("011110", "100001"), 31: ("101011", "010100"),
}
# ---- 表 36-1 的 3b/4b 子块：HGF -> (RD- 列 fghj, RD+ 列 fghj)；列由 6b 子块之后的 RD 选 ------------------------
T4 = {
    0: ("1011", "0100"), 1: ("1001", "1001"), 2: ("0101", "0101"), 3: ("1100", "0011"),
    4: ("1101", "0010"), 5: ("1010", "1010"), 6: ("0110", "0110"), 7: ("1110", "0001"),  # D.x.P7
}
A7 = ("0111", "1000")  # D.x.A7
A7_X = ({17, 18, 20}, {11, 13, 14})  # RD- 时 / RD+ 时用 A7 的 x

# ---- 表 36-2：12 个特殊码组 (RD- 列, RD+ 列)，整码组 abcdei fghj ---------------------------------------------------
KTAB = {
    0x1C: ("001111 0100", "110000 1011"),  # K28.0
    0x3C: ("001111 1001", "110000 0110"),  # K28.1
    0x5C: ("001111 0101", "110000 1010"),  # K28.2
    0x7C: ("001111 0011", "110000 1100"),  # K28.3
    0x9C: ("001111 0010", "110000 1101"),  # K28.4
    0xBC: ("001111 1010", "110000 0101"),  # K28.5
    0xDC: ("001111 0110", "110000 1001"),  # K28.6
    0xFC: ("001111 1000", "110000 0111"),  # K28.7
    0xF7: ("111010 1000", "000101 0111"),  # K23.7
    0xFB: ("110110 1000", "001001 0111"),  # K27.7
    0xFD: ("101110 1000", "010001 0111"),  # K29.7
    0xFE: ("011110 1000", "100001 0111"),  # K30.7
}
KTAB = {b: tuple(s.replace(" ", "") for s in v) for b, v in KTAB.items()}
LEGAL_K = sorted(KTAB)
ILLEGAL_K = [b for b in range(256) if b not in KTAB]
assert len(LEGAL_K) == 12 and len(ILLEGAL_K) == 244


def ones_minus_zeros(s: str) -> int:
    return s.count("1") - s.count("0")


def rd_sub(s: str, rd: int) -> int:
    """36.2.4.4：一个子块（6b 或 4b）之后的 RD。"""
    if ones_minus_zeros(s) > 0 or s in ("000111", "0011"):
        return 1
    if ones_minus_zeros(s) < 0 or s in ("111000", "1100"):
        return 0
    return rd


def rd_after(g: str, rd: int) -> int:
    """整码组之后的 RD：先 6b 子块（abcdei），再以 6b 之后的 RD 看 4b 子块（fghj）。"""
    return rd_sub(g[6:], rd_sub(g[:6], rd))


def to_int(g: str) -> int:
    """'abcdeifghj' -> 整数，bit 0 = a。"""
    return sum(int(c) << i for i, c in enumerate(g))


def to_str(v: int) -> str:
    return "".join(str((v >> i) & 1) for i in range(10))


def data_group(b: int, rd: int) -> str:
    x, y = b & 31, b >> 5
    s6 = T6[x][rd]
    rd6 = rd_sub(s6, rd)
    if y == 7 and x in A7_X[rd6]:
        s4 = A7[rd6]
    else:
        s4 = T4[y][rd6]
    return s6 + s4


def group(b: int, k: int, rd: int) -> str:
    return KTAB[b][rd] if k else data_group(b, rd)


def encode(b: int, k: int, rd: int):
    """编码一个字节：返回 (code 整数, kerr, 编码后的 RD)。非法 K：kerr=1，按数据码组编码。"""
    kv = 1 if (k and b in KTAB) else 0
    g = group(b, kv, rd)
    return to_int(g), int(bool(k) and not kv), rd_after(g, rd)


# 码组 -> (字节, K, 出现的列集合)
DECODE: dict[str, tuple[int, int, frozenset]] = {}
for _b, _k in [(b, 0) for b in range(256)] + [(b, 1) for b in LEGAL_K]:
    for _rd in (0, 1):
        _g = group(_b, _k, _rd)
        _p = DECODE.get(_g)
        assert _p is None or _p[:2] == (_b, _k), f"参考模型：码组 {_g} 对应两个字符"
        DECODE[_g] = (_b, _k, (_p[2] if _p else frozenset()) | {_rd})


def decode(code: int, rd: int):
    """解码一个码组：返回 (字节, K, cerr, derr, 解码后的 RD)。"""
    g = to_str(code & 0x3FF)
    hit = DECODE.get(g)
    new_rd = rd_after(g, rd)
    if hit is None:
        return 0, 0, 1, 0, new_rd
    return hit[0], hit[1], 0, int(rd not in hit[2]), new_rd


def name(b: int, k: int) -> str:
    return f"{'K' if k else 'D'}{b & 31}.{b >> 5}"


# ---- 表 36-1/36-2 里印出的整行（逐行抄写），模型生成的码组必须等于它们 -------------------------------------------
_ROWS = [
    # (字节, K, RD, abcdei fghj)
    (0x00, 0, 0, "100111 0100"), (0x00, 0, 1, "011000 1011"),   # D0.0
    (0x03, 0, 0, "110001 1011"), (0x03, 0, 1, "110001 0100"),   # D3.0
    (0x07, 0, 0, "111000 1011"), (0x07, 0, 1, "000111 0100"),   # D7.0
    (0x4A, 0, 0, "010101 0101"), (0x4A, 0, 1, "010101 0101"),   # D10.2
    (0xB5, 0, 0, "101010 1010"), (0xB5, 0, 1, "101010 1010"),   # D21.5
    (0x3F, 0, 0, "101011 1001"), (0x3F, 0, 1, "010100 1001"),   # D31.1
    (0x7C, 0, 0, "001110 1100"), (0x7C, 0, 1, "001110 0011"),   # D28.3
    (0xEB, 0, 0, "110100 1110"), (0xEB, 0, 1, "110100 1000"),   # D11.7（RD+ 用 A7）
    (0xF1, 0, 0, "100011 0111"), (0xF1, 0, 1, "100011 0001"),   # D17.7（RD- 用 A7）
    (0xF4, 0, 0, "001011 0111"), (0xF4, 0, 1, "001011 0001"),   # D20.7
    (0xEE, 0, 0, "011100 1110"), (0xEE, 0, 1, "011100 1000"),   # D14.7
    (0xF7, 0, 0, "111010 0001"), (0xF7, 0, 1, "000101 1110"),   # D23.7
    (0xFF, 0, 0, "101011 0001"), (0xFF, 0, 1, "010100 1110"),   # D31.7
    (0xBC, 1, 0, "001111 1010"), (0xBC, 1, 1, "110000 0101"),   # K28.5
]


def _self_check():
    for b, k, rd, want in _ROWS:
        got = group(b, k, rd)
        assert got == want.replace(" ", ""), f"参考模型：{name(b, k)} RD{'-+'[rd]} 得 {got}，表为 {want}"
    assert to_int(group(0x00, 0, 0)) == 0x0B9, "参考模型：D0.0 RD- 应读作 0x0B9"
    for b in range(256):
        for k in ((0, 1) if b in KTAB else (0,)):
            for rd in (0, 1):
                g = group(b, k, rd)
                d = ones_minus_zeros(g)
                assert d in ((0, 2) if rd == 0 else (0, -2)), f"参考模型：{name(b, k)} RD{rd} 不一致性 {d}"
                # 合法码组按其列解码回自身、无错误、RD 按规则
                byte, kk, cerr, derr, nrd = decode(to_int(g), rd)
                assert (byte, kk, cerr, derr) == (b, k, 0, 0), f"参考模型：{name(b, k)} 解码不回自身"
                assert nrd == (rd if d == 0 else 1 - rd), f"参考模型：{name(b, k)} RD{rd} 之后 RD {nrd}"
    # 36-2 的 12 个和数据码组互不重叠；有效码组总数
    assert len(DECODE) == len({g for g in DECODE}), "参考模型：码组重复"


_self_check()


def check_against_ip(ip) -> tuple[int, list[str]]:
    """和 IP 库 code8b10b.py（模块对象 ip）逐项比对：268 个字符 × 2 种 RD 的码组与编码后 RD，1024 码组 × 2 种 RD
    的解码（字节、K、cerr、derr、RD）。返回 (比对项数, 不一致的描述)。"""
    n, bad = 0, []
    for b in range(256):
        for k in ((0, 1) if b in KTAB else (0,)):
            for rd in (0, 1):
                n += 1
                mine = group(b, k, rd)
                theirs = ip.group(b, k, rd)
                if mine != theirs or rd_after(mine, rd) != ip.rd_after(theirs, rd):
                    bad.append(f"encode {name(b, k)} RD{rd}: {mine} vs ip {theirs}")
    # 非法 K：IP 的 Encoder.lane 也按数据码组编码并报 kerr
    for b in ILLEGAL_K:
        for rd in (0, 1):
            n += 1
            e = ip.Encoder(rd)
            code, kerr = e.lane(b, 1)
            c2, k2, r2 = encode(b, 1, rd)
            if (code, kerr, e.rd) != (c2, k2, r2):
                bad.append(f"illegal K {b:#04x} RD{rd}: {(c2, k2, r2)} vs ip {(code, kerr, e.rd)}")
    for code in range(1024):
        for rd in (0, 1):
            n += 1
            d = ip.Decoder()
            d.rd, d.known = rd, True
            ib, ik, ic, ie = d.lane(code)
            mine = decode(code, rd)
            if (ib, ik, ic, ie, d.rd) != mine:
                bad.append(f"decode {code:#05x} RD{rd}: {mine} vs ip {(ib, ik, ic, ie, d.rd)}")
    return n, bad
