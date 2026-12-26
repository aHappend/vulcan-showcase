"""rvc_expand 的参考模型（Verifier 按规范独立编写）。

依据：RISC-V 非特权规范 20191213 版第 16 章（"C" Standard Extension for Compressed Instructions, 2.0），
表 16.5–16.7（RVC opcode map）与 16.3–16.8 节各指令的编码图；目标 RV32IMC，无 F/D，无 Zcb 等。
本订单的约定（合同 Assumptions、spec/architecture.md §5）：
  - 非法时 insn32 = 0，illegal = 1；
  - [1:0] = 11 的半字全部非法；
  - F/D 的 8 个槽非法；
  - HINT 照字面展开，illegal = 0；
  - 非法判定优先于 HINT（C.LUI nzimm=0 即使 rd=x0 也非法；C.SLLI shamt[5]=1 即使 rd=x0 也非法）；
  - RV32 中 shamt[5]=1 的 C.SLLI/C.SRLI/C.SRAI 非法；C.SUBW/C.ADDW 与 funct6=100111 的两个保留槽非法。
不依据本设计的 RTL，也不依据 IP 库自带的 ref_rvc.py。

expand(insn16) -> (insn32, illegal)；result(insn16) -> RESULT 寄存器的 64 位读数。
"""

ILLEGAL = (0, 1)


def _b(x, hi, lo=None):
    """取 x 的位段 [hi:lo]（lo 缺省时取单个位）。"""
    if lo is None:
        lo = hi
    return (x >> lo) & ((1 << (hi - lo + 1)) - 1)


def _sext(v, bits):
    """把 bits 位的 v 做符号扩展，返回 Python 整数。"""
    sign = 1 << (bits - 1)
    return (v & (sign - 1)) - (v & sign)


# ---- 32 位指令的编码器（RV32I 基本格式，第 2 章） ----
OP_LOAD, OP_STORE, OP_IMM, OP_LUI, OP_OP = 0x03, 0x23, 0x13, 0x37, 0x33
OP_BRANCH, OP_JALR, OP_JAL, OP_SYSTEM = 0x63, 0x67, 0x6F, 0x73


def enc_i(imm, rs1, f3, rd, op):
    assert -2048 <= imm < 4096
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


def enc_s(imm, rs2, rs1, f3, op):
    assert -2048 <= imm < 2048
    imm &= 0xFFF
    return (_b(imm, 11, 5) << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (_b(imm, 4, 0) << 7) | op


def enc_b(imm, rs2, rs1, f3, op=OP_BRANCH):
    assert imm % 2 == 0 and -4096 <= imm < 4096
    imm &= 0x1FFF
    return ((_b(imm, 12) << 31) | (_b(imm, 10, 5) << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12)
            | (_b(imm, 4, 1) << 8) | (_b(imm, 11) << 7) | op)


def enc_u(imm20, rd, op):
    return ((imm20 & 0xFFFFF) << 12) | (rd << 7) | op


def enc_j(imm, rd, op=OP_JAL):
    assert imm % 2 == 0 and -(1 << 20) <= imm < (1 << 20)
    imm &= 0x1FFFFF
    return ((_b(imm, 20) << 31) | (_b(imm, 10, 1) << 21) | (_b(imm, 11) << 20) | (_b(imm, 19, 12) << 12)
            | (rd << 7) | op)


def enc_r(f7, rs2, rs1, f3, rd, op=OP_OP):
    return (f7 << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | (rd << 7) | op


EBREAK = 0x00100073


# ---- 压缩指令立即数（各指令的编码图） ----
def _ci_imm6(c):          # imm[5] = c[12], imm[4:0] = c[6:2]，有符号
    return _sext((_b(c, 12) << 5) | _b(c, 6, 2), 6)


def _ci_uimm6(c):         # 移位量 shamt[5] = c[12], shamt[4:0] = c[6:2]
    return (_b(c, 12) << 5) | _b(c, 6, 2)


def _ciw_nzuimm(c):       # C.ADDI4SPN: nzuimm[5:4|9:6|2|3] = c[12:11|10:7|6|5]
    return (_b(c, 12, 11) << 4) | (_b(c, 10, 7) << 6) | (_b(c, 6) << 2) | (_b(c, 5) << 3)


def _cl_uimm_w(c):        # C.LW/C.SW: uimm[5:3] = c[12:10], uimm[2] = c[6], uimm[6] = c[5]
    return (_b(c, 12, 10) << 3) | (_b(c, 6) << 2) | (_b(c, 5) << 6)


def _cj_imm(c):           # C.J/C.JAL: imm[11|4|9:8|10|6|7|3:1|5] = c[12|11|10:9|8|7|6|5:3|2]
    v = ((_b(c, 12) << 11) | (_b(c, 11) << 4) | (_b(c, 10, 9) << 8) | (_b(c, 8) << 10)
         | (_b(c, 7) << 6) | (_b(c, 6) << 7) | (_b(c, 5, 3) << 1) | (_b(c, 2) << 5))
    return _sext(v, 12)


def _cb_imm(c):           # C.BEQZ/C.BNEZ: offset[8|4:3] = c[12|11:10], offset[7:6|2:1|5] = c[6:5|4:3|2]
    v = ((_b(c, 12) << 8) | (_b(c, 11, 10) << 3) | (_b(c, 6, 5) << 6) | (_b(c, 4, 3) << 1)
         | (_b(c, 2) << 5))
    return _sext(v, 9)


def _addi16sp_imm(c):     # nzimm[9] = c[12], nzimm[4|6|8:7|5] = c[6|5|4:3|2]
    v = ((_b(c, 12) << 9) | (_b(c, 6) << 4) | (_b(c, 5) << 6) | (_b(c, 4, 3) << 7) | (_b(c, 2) << 5))
    return _sext(v, 10)


def _lwsp_uimm(c):        # C.LWSP: uimm[5] = c[12], uimm[4:2|7:6] = c[6:4|3:2]
    return (_b(c, 12) << 5) | (_b(c, 6, 4) << 2) | (_b(c, 3, 2) << 6)


def _swsp_uimm(c):        # C.SWSP: uimm[5:2|7:6] = c[12:9|8:7]
    return (_b(c, 12, 9) << 2) | (_b(c, 8, 7) << 6)


def _q0(c):
    f3 = _b(c, 15, 13)
    rdp = 8 + _b(c, 4, 2)          # rd' / rs2'
    rs1p = 8 + _b(c, 9, 7)
    if f3 == 0b000:                 # C.ADDI4SPN
        nzuimm = _ciw_nzuimm(c)
        if nzuimm == 0:             # 保留（含 0x0000 全零非法指令）
            return ILLEGAL
        return enc_i(nzuimm, 2, 0b000, rdp, OP_IMM), 0
    if f3 == 0b010:                 # C.LW
        return enc_i(_cl_uimm_w(c), rs1p, 0b010, rdp, OP_LOAD), 0
    if f3 == 0b110:                 # C.SW
        return enc_s(_cl_uimm_w(c), rdp, rs1p, 0b010, OP_STORE), 0
    # 001 C.FLD, 011 C.FLW(RV32), 101 C.FSD, 111 C.FSW(RV32)：无 F/D，非法；100 保留
    return ILLEGAL


def _q1(c):
    f3 = _b(c, 15, 13)
    rd = _b(c, 11, 7)
    rdp = 8 + _b(c, 9, 7)
    if f3 == 0b000:                 # C.NOP / C.ADDI（HINT 照字面展开）
        return enc_i(_ci_imm6(c), rd, 0b000, rd, OP_IMM), 0
    if f3 == 0b001:                 # C.JAL（RV32）
        return enc_j(_cj_imm(c), 1), 0
    if f3 == 0b010:                 # C.LI（rd=0 为 HINT）
        return enc_i(_ci_imm6(c), 0, 0b000, rd, OP_IMM), 0
    if f3 == 0b011:
        if rd == 2:                 # C.ADDI16SP
            imm = _addi16sp_imm(c)
            if imm == 0:
                return ILLEGAL
            return enc_i(imm, 2, 0b000, 2, OP_IMM), 0
        # C.LUI：nzimm=0 保留（rd=0 也非法：非法优先于 HINT）；其余 rd=0 为 HINT
        imm6 = _ci_imm6(c)
        if imm6 == 0:
            return ILLEGAL
        return enc_u(imm6, rd, OP_LUI), 0      # nzimm[17:12] 符号扩展到 imm[31:12]
    if f3 == 0b100:
        f2 = _b(c, 11, 10)
        if f2 in (0b00, 0b01):      # C.SRLI / C.SRAI
            sh = _ci_uimm6(c)
            if sh & 0x20:           # RV32：shamt[5]=1 为 NSE，本设计非法
                return ILLEGAL
            f7 = 0x00 if f2 == 0b00 else 0x20
            return enc_i((f7 << 5) | sh, rdp, 0b101, rdp, OP_IMM), 0
        if f2 == 0b10:              # C.ANDI
            return enc_i(_ci_imm6(c), rdp, 0b111, rdp, OP_IMM), 0
        # f2 == 11
        rs2p = 8 + _b(c, 4, 2)
        if _b(c, 12) == 1:          # C.SUBW / C.ADDW（RV64）及两个保留槽
            return ILLEGAL
        op2 = _b(c, 6, 5)
        if op2 == 0b00:             # C.SUB
            return enc_r(0x20, rs2p, rdp, 0b000, rdp), 0
        if op2 == 0b01:             # C.XOR
            return enc_r(0x00, rs2p, rdp, 0b100, rdp), 0
        if op2 == 0b10:             # C.OR
            return enc_r(0x00, rs2p, rdp, 0b110, rdp), 0
        return enc_r(0x00, rs2p, rdp, 0b111, rdp), 0   # C.AND
    if f3 == 0b101:                 # C.J
        return enc_j(_cj_imm(c), 0), 0
    rs1p = 8 + _b(c, 9, 7)
    if f3 == 0b110:                 # C.BEQZ
        return enc_b(_cb_imm(c), 0, rs1p, 0b000), 0
    return enc_b(_cb_imm(c), 0, rs1p, 0b001), 0         # C.BNEZ


def _q2(c):
    f3 = _b(c, 15, 13)
    rd = _b(c, 11, 7)
    rs2 = _b(c, 6, 2)
    if f3 == 0b000:                 # C.SLLI
        sh = _ci_uimm6(c)
        if sh & 0x20:               # RV32：shamt[5]=1 非法（rd=0 也是：非法优先于 HINT）
            return ILLEGAL
        return enc_i(sh, rd, 0b001, rd, OP_IMM), 0
    if f3 == 0b010:                 # C.LWSP
        if rd == 0:
            return ILLEGAL
        return enc_i(_lwsp_uimm(c), 2, 0b010, rd, OP_LOAD), 0
    if f3 == 0b100:
        if _b(c, 12) == 0:
            if rs2 == 0:            # C.JR
                if rd == 0:
                    return ILLEGAL
                return enc_i(0, rd, 0b000, 0, OP_JALR), 0
            return enc_r(0x00, rs2, 0, 0b000, rd), 0      # C.MV → add rd, x0, rs2
        if rs2 == 0:
            if rd == 0:             # C.EBREAK
                return EBREAK, 0
            return enc_i(0, rd, 0b000, 1, OP_JALR), 0     # C.JALR → jalr x1, 0(rs1)
        return enc_r(0x00, rs2, rd, 0b000, rd), 0         # C.ADD → add rd, rd, rs2
    if f3 == 0b110:                 # C.SWSP
        return enc_s(_swsp_uimm(c), rs2, 2, 0b010, OP_STORE), 0
    # 001 C.FLDSP, 011 C.FLWSP, 101 C.FSDSP, 111 C.FSWSP：无 F/D，非法
    return ILLEGAL


def expand(insn16):
    """返回 (insn32, illegal)。"""
    c = insn16 & 0xFFFF
    op = c & 0b11
    if op == 0b00:
        r = _q0(c)
    elif op == 0b01:
        r = _q1(c)
    elif op == 0b10:
        r = _q2(c)
    else:
        r = ILLEGAL                  # [1:0]=11：不是压缩指令
    insn32, ill = r
    assert ill in (0, 1) and 0 <= insn32 < (1 << 32)
    assert not (ill and insn32), "非法时 insn32 必须为 0"
    return insn32, ill


def result(insn16):
    """RESULT 寄存器的 64 位读数：[63:48] 回显，[47:33]=0，[32] illegal，[31:0] insn32。"""
    insn32, ill = expand(insn16)
    return ((insn16 & 0xFFFF) << 48) | (ill << 32) | insn32


def check_anchors(anchors):
    """返回参考模型与锚点不一致的项（空列表即全部相同）。"""
    bad = []
    for a in anchors:
        c = int(a["insn16"], 16)
        i32, ill = expand(c)
        r = result(c)
        if (i32, ill, r) != (int(a["insn32"], 16), int(a["illegal"]), int(a["result"], 16)):
            bad.append(f"{a['insn16']} ({a['what']}): 模型 insn32={i32:#010x} illegal={ill} result={r:#018x}，"
                       f"锚点 insn32={a['insn32']} illegal={a['illegal']} result={a['result']}")
    return bad
