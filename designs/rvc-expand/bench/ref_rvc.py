"""The RISC-V "C" extension's expansion of a 16-bit instruction into its 32-bit equivalent (Unprivileged ISA 20191213,
chapter 16, tables 16.5 - 16.7 and the immediate layouts the chapter's format figures give), assembled from the base
formats of chapter 2.

expand(h, xlen, f_ext, d_ext) -> (insn32, illegal). HINTs expand literally. Illegal, with insn32 = 0: the reserved
encodings (C.ADDI4SPN / C.ADDI16SP / C.LUI with a zero immediate, C.LWSP / C.LDSP with rd = x0, C.JR with rs1 = x0,
C.ADDIW with rd = x0, quadrant 0 funct3 100, the reserved quadrant 1 arithmetic slots), the F / D slots without that
extension (F: C.FLW / C.FSW / C.FLWSP / C.FSWSP, RV32 only), RV32 shift amounts with bit 5 set, RV32's C.SUBW / C.ADDW,
and a halfword with bits [1:0] = 11 (not a compressed encoding)."""

from __future__ import annotations

# immediate layouts, as the chapter writes them: (instruction bit hi, "imm bits, most significant first")
LAYOUT = {
    "addi4spn": [(12, "5:4|9:6|2|3")],
    "mem_d": [(12, "5:3"), (6, "7:6")],             # C.FLD C.LD C.FSD C.SD
    "mem_w": [(12, "5:3"), (6, "2|6")],             # C.LW C.FLW C.SW C.FSW
    "ci": [(12, "5"), (6, "4:0")],                  # C.ADDI C.LI C.ADDIW C.ANDI, shift amounts
    "cj": [(12, "11|4|9:8|10|6|7|3:1|5")],          # C.JAL C.J
    "addi16sp": [(12, "9"), (6, "4|6|8:7|5")],
    "lui": [(12, "17"), (6, "16:12")],
    "cb": [(12, "8|4:3"), (6, "7:6|2:1|5")],        # C.BEQZ C.BNEZ
    "lwsp": [(12, "5"), (6, "4:2|7:6")],            # C.LWSP C.FLWSP
    "ldsp": [(12, "5"), (6, "4:3|8:6")],            # C.LDSP C.FLDSP
    "swsp": [(12, "5:2|7:6")],                      # C.SWSP C.FSWSP
    "sdsp": [(12, "5:3|8:6")],                      # C.SDSP C.FSDSP
}
SIGN_BIT = {"ci": 5, "cj": 11, "addi16sp": 9, "lui": 17, "cb": 8}


def imm(h: int, layout: str) -> int:
    value = 0
    for pos, spec in LAYOUT[layout]:
        for piece in spec.split("|"):
            hi, _, lo = piece.partition(":")
            for bit in range(int(hi), int(lo or hi) - 1, -1):
                value |= ((h >> pos) & 1) << bit
                pos -= 1
    s = SIGN_BIT.get(layout)
    if s is not None and value >> s & 1:
        value -= 1 << (s + 1)
    return value


def i_type(im, rs1, f3, rd, opc):
    return ((im & 0xFFF) << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | opc


def s_type(im, rs2, rs1, f3, opc):
    im &= 0xFFF
    return ((im >> 5) << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | ((im & 31) << 7) | opc


def r_type(f7, rs2, rs1, f3, rd, opc):
    return (f7 << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | opc


def b_type(im, rs1, f3):
    im &= 0x1FFF
    return ((im >> 12) << 31) | (((im >> 5) & 63) << 25) | (rs1 << 15) | (f3 << 12) | (((im >> 1) & 15) << 8) | \
        (((im >> 11) & 1) << 7) | 0x63


def j_type(im, rd):
    im &= 0x1FFFFF
    return ((im >> 20) << 31) | (((im >> 1) & 0x3FF) << 21) | (((im >> 11) & 1) << 20) | (((im >> 12) & 0xFF) << 12) | \
        (rd << 7) | 0x6F


OP_IMM, OP_IMM_32, OP, OP_32, LOAD, STORE, LOAD_FP, STORE_FP, LUI, JALR = (
    0x13, 0x1B, 0x33, 0x3B, 0x03, 0x23, 0x07, 0x27, 0x37, 0x67)
ILLEGAL = (0, True)


def ok(insn: int) -> tuple[int, bool]:
    return insn, False


def expand(h: int, xlen: int, f_ext: bool, d_ext: bool) -> tuple[int, bool]:
    quadrant, f3 = h & 3, (h >> 13) & 7
    rd, rs2 = (h >> 7) & 31, (h >> 2) & 31          # full register fields (rd / rs1, rs2)
    rdp, rs1p = 8 + ((h >> 2) & 7), 8 + ((h >> 7) & 7)   # rd' / rs2', rs1' / rd'
    b12 = (h >> 12) & 1
    rv64 = xlen == 64
    if quadrant == 3:
        return ILLEGAL
    if quadrant == 0:
        if f3 == 0:                                                         # C.ADDI4SPN
            v = imm(h, "addi4spn")
            return ok(i_type(v, 2, 0, rdp, OP_IMM)) if v else ILLEGAL
        if f3 == 1:                                                         # C.FLD
            return ok(i_type(imm(h, "mem_d"), rs1p, 3, rdp, LOAD_FP)) if d_ext else ILLEGAL
        if f3 == 2:                                                         # C.LW
            return ok(i_type(imm(h, "mem_w"), rs1p, 2, rdp, LOAD))
        if f3 == 3:                                                         # C.LD / C.FLW
            if rv64:
                return ok(i_type(imm(h, "mem_d"), rs1p, 3, rdp, LOAD))
            return ok(i_type(imm(h, "mem_w"), rs1p, 2, rdp, LOAD_FP)) if f_ext else ILLEGAL
        if f3 == 4:
            return ILLEGAL
        if f3 == 5:                                                         # C.FSD
            return ok(s_type(imm(h, "mem_d"), rdp, rs1p, 3, STORE_FP)) if d_ext else ILLEGAL
        if f3 == 6:                                                         # C.SW
            return ok(s_type(imm(h, "mem_w"), rdp, rs1p, 2, STORE))
        if rv64:                                                            # C.SD / C.FSW
            return ok(s_type(imm(h, "mem_d"), rdp, rs1p, 3, STORE))
        return ok(s_type(imm(h, "mem_w"), rdp, rs1p, 2, STORE_FP)) if f_ext else ILLEGAL
    if quadrant == 1:
        if f3 == 0:                                                         # C.ADDI / C.NOP
            return ok(i_type(imm(h, "ci"), rd, 0, rd, OP_IMM))
        if f3 == 1:                                                         # C.ADDIW / C.JAL
            if rv64:
                return ok(i_type(imm(h, "ci"), rd, 0, rd, OP_IMM_32)) if rd else ILLEGAL
            return ok(j_type(imm(h, "cj"), 1))
        if f3 == 2:                                                         # C.LI
            return ok(i_type(imm(h, "ci"), 0, 0, rd, OP_IMM))
        if f3 == 3:
            if rd == 2:                                                     # C.ADDI16SP
                v = imm(h, "addi16sp")
                return ok(i_type(v, 2, 0, 2, OP_IMM)) if v else ILLEGAL
            v = imm(h, "lui")                                               # C.LUI
            return ok((((v >> 12) & 0xFFFFF) << 12) | (rd << 7) | LUI) if v else ILLEGAL
        if f3 == 4:
            sub = (h >> 10) & 3
            if sub < 2:                                                     # C.SRLI / C.SRAI
                sh = imm(h, "ci") & 63
                if not rv64 and sh >= 32:
                    return ILLEGAL
                return ok(i_type((0x400 if sub else 0) | sh, rs1p, 5, rs1p, OP_IMM))
            if sub == 2:                                                    # C.ANDI
                return ok(i_type(imm(h, "ci"), rs1p, 7, rs1p, OP_IMM))
            f2 = (h >> 5) & 3
            if not b12:                                                     # C.SUB C.XOR C.OR C.AND
                f3x, f7 = [(0, 0x20), (4, 0), (6, 0), (7, 0)][f2]
                return ok(r_type(f7, rdp, rs1p, f3x, rs1p, OP))
            if f2 >= 2 or not rv64:                                         # reserved; RV32: C.SUBW / C.ADDW
                return ILLEGAL
            return ok(r_type(0x20 if f2 == 0 else 0, rdp, rs1p, 0, rs1p, OP_32))   # C.SUBW / C.ADDW
        if f3 == 5:                                                         # C.J
            return ok(j_type(imm(h, "cj"), 0))
        return ok(b_type(imm(h, "cb"), rs1p, 0 if f3 == 6 else 1))          # C.BEQZ / C.BNEZ
    if f3 == 0:                                                             # C.SLLI
        sh = imm(h, "ci") & 63
        if not rv64 and sh >= 32:
            return ILLEGAL
        return ok(i_type(sh, rd, 1, rd, OP_IMM))
    if f3 == 1:                                                             # C.FLDSP
        return ok(i_type(imm(h, "ldsp"), 2, 3, rd, LOAD_FP)) if d_ext else ILLEGAL
    if f3 == 2:                                                             # C.LWSP
        return ok(i_type(imm(h, "lwsp"), 2, 2, rd, LOAD)) if rd else ILLEGAL
    if f3 == 3:                                                             # C.LDSP / C.FLWSP
        if rv64:
            return ok(i_type(imm(h, "ldsp"), 2, 3, rd, LOAD)) if rd else ILLEGAL
        return ok(i_type(imm(h, "lwsp"), 2, 2, rd, LOAD_FP)) if f_ext else ILLEGAL
    if f3 == 4:
        if not b12:
            if rs2 == 0:                                                    # C.JR
                return ok(i_type(0, rd, 0, 0, JALR)) if rd else ILLEGAL
            return ok(r_type(0, rs2, 0, 0, rd, OP))                         # C.MV
        if rs2 == 0:                                                        # C.EBREAK / C.JALR
            return ok(0x00100073) if rd == 0 else ok(i_type(0, rd, 0, 1, JALR))
        return ok(r_type(0, rs2, rd, 0, rd, OP))                            # C.ADD
    if f3 == 5:                                                             # C.FSDSP
        return ok(s_type(imm(h, "sdsp"), rs2, 2, 3, STORE_FP)) if d_ext else ILLEGAL
    if f3 == 6:                                                             # C.SWSP
        return ok(s_type(imm(h, "swsp"), rs2, 2, 2, STORE))
    if rv64:                                                                # C.SDSP / C.FSWSP
        return ok(s_type(imm(h, "sdsp"), rs2, 2, 3, STORE))
    return ok(s_type(imm(h, "swsp"), rs2, 2, 2, STORE_FP)) if f_ext else ILLEGAL


# Encodings from the chapter's examples and the standard assembler's output, as a check of the model itself:
# (halfword, xlen, expansion): c.addi4spn s0,sp,16 / c.lw a0,4(a1) / c.li a0,-1 / c.j -2 / c.lui a5,0xfffff /
# c.addi16sp sp,-64 / c.ld a5,8(a0) / c.sdsp ra,8(sp) / c.mv a0,a1 / c.ebreak
_KNOWN = [(0x0800, 32, 0x01010413), (0x41C8, 32, 0x0045A503), (0x557D, 32, 0xFFF00513), (0xBFFD, 32, 0xFFFFF06F),
          (0x77FD, 32, 0xFFFFF7B7), (0x7139, 32, 0xFC010113), (0x651C, 64, 0x00853783), (0xE406, 64, 0x00113423),
          (0x852E, 32, 0x00B00533), (0x9002, 32, 0x00100073)]
for _h, _x, _w in _KNOWN:
    assert expand(_h, _x, False, False) == (_w, False), f"model: {_h:#06x} -> {expand(_h, _x, False, False)}"
