"""rv32_exu 的 Python 参考模型（Verifier 独立编写，依据 RISC-V 非特权规范 RV32I/M 与 spec/architecture.md §5）。

不读任何 RTL。仿真测试和板测向量生成器都用它算期望值。
"""

M32 = 0xFFFFFFFF

OP = 0b0110011
OP_IMM = 0b0010011

# OP: (funct7, funct3) -> name
R_TYPE = {
    (0x00, 0): "ADD", (0x20, 0): "SUB", (0x00, 1): "SLL", (0x00, 2): "SLT",
    (0x00, 3): "SLTU", (0x00, 4): "XOR", (0x00, 5): "SRL", (0x20, 5): "SRA",
    (0x00, 6): "OR", (0x00, 7): "AND",
    (0x01, 0): "MUL", (0x01, 1): "MULH", (0x01, 2): "MULHSU", (0x01, 3): "MULHU",
    (0x01, 4): "DIV", (0x01, 5): "DIVU", (0x01, 6): "REM", (0x01, 7): "REMU",
}
R_ENC = {v: k for k, v in R_TYPE.items()}
# OP-IMM: funct3 -> name（移位另按 imm[11:5] 判定）
I_ARITH = {0: "ADDI", 2: "SLTI", 3: "SLTIU", 4: "XORI", 6: "ORI", 7: "ANDI"}
I_ENC = {v: k for k, v in I_ARITH.items()}
SHIFT_IMM = {"SLLI": (1, 0x00), "SRLI": (5, 0x00), "SRAI": (5, 0x20)}

R_NAMES = list(R_ENC)                       # 18 条
BASE_R = [n for n in R_NAMES if R_ENC[n][0] != 0x01]   # 10 条 RV32I OP
M_NAMES = [n for n in R_NAMES if R_ENC[n][0] == 0x01]  # 8 条 M
I_NAMES = list(I_ENC)                       # 6 条
SH_NAMES = list(SHIFT_IMM)                  # 3 条
ALL_NAMES = R_NAMES + I_NAMES + SH_NAMES    # 27 条
assert len(ALL_NAMES) == 27
MUL_NAMES = ["MUL", "MULH", "MULHSU", "MULHU"]
DIV_NAMES = ["DIV", "DIVU", "REM", "REMU"]


def s32(x):
    x &= M32
    return x - (1 << 32) if x & 0x80000000 else x


def sext12(x):
    x &= 0xFFF
    return x - 0x1000 if x & 0x800 else x


# ---------------------------------------------------------------- 编码
def enc_r(name, rd, rs1, rs2):
    f7, f3 = R_ENC[name]
    return (f7 << 25) | ((rs2 & 31) << 20) | ((rs1 & 31) << 15) | (f3 << 12) | ((rd & 31) << 7) | OP


def enc_i(name, rd, rs1, imm):
    """imm: -2048..2047 或 0..4095 的 12 位立即数；移位指令的 imm 是 shamt 0..31。"""
    if name in SHIFT_IMM:
        f3, f7 = SHIFT_IMM[name]
        assert 0 <= imm <= 31
        field = (f7 << 5) | imm
    else:
        f3 = I_ENC[name]
        field = imm & 0xFFF
    return (field << 20) | ((rs1 & 31) << 15) | (f3 << 12) | ((rd & 31) << 7) | OP_IMM


def enc(name, rd, rs1, x):
    """x: R 型为 rs2，I 型为立即数 / shamt。"""
    return enc_r(name, rd, rs1, x) if name in R_ENC else enc_i(name, rd, rs1, x)


# ---------------------------------------------------------------- 译码（spec §5）
def decode(ins):
    """合法则返回 (name, rd, rs1, rs2_or_None, imm_or_None)，非法返回 None。只按 32 位字判定。"""
    ins &= M32
    opcode = ins & 0x7F
    rd = (ins >> 7) & 31
    f3 = (ins >> 12) & 7
    rs1 = (ins >> 15) & 31
    rs2 = (ins >> 20) & 31
    f7 = ins >> 25
    if opcode == OP:
        name = R_TYPE.get((f7, f3))
        if name is None:
            return None
        return (name, rd, rs1, rs2, None)
    if opcode == OP_IMM:
        if f3 in I_ARITH:
            return (I_ARITH[f3], rd, rs1, None, sext12(ins >> 20))
        if f3 == 1:
            return ("SLLI", rd, rs1, None, rs2) if f7 == 0x00 else None
        if f3 == 5:
            if f7 == 0x00:
                return ("SRLI", rd, rs1, None, rs2)
            if f7 == 0x20:
                return ("SRAI", rd, rs1, None, rs2)
            return None
    return None


# ---------------------------------------------------------------- 语义
def alu(name, a, b):
    """a = x[rs1]，b = x[rs2]（R 型）或符号扩展立即数 / shamt（I 型），都按 32 位无符号给出或为 Python int。"""
    a &= M32
    b &= M32
    sa, sb = s32(a), s32(b)
    if name in ("ADD", "ADDI"):
        return (a + b) & M32
    if name == "SUB":
        return (a - b) & M32
    if name in ("SLL", "SLLI"):
        return (a << (b & 31)) & M32
    if name in ("SLT", "SLTI"):
        return 1 if sa < sb else 0
    if name in ("SLTU", "SLTIU"):
        return 1 if a < b else 0
    if name in ("XOR", "XORI"):
        return a ^ b
    if name in ("SRL", "SRLI"):
        return a >> (b & 31)
    if name in ("SRA", "SRAI"):
        return (sa >> (b & 31)) & M32
    if name in ("OR", "ORI"):
        return a | b
    if name in ("AND", "ANDI"):
        return a & b
    if name == "MUL":
        return (sa * sb) & M32
    if name == "MULH":
        return ((sa * sb) >> 32) & M32
    if name == "MULHSU":
        return ((sa * b) >> 32) & M32
    if name == "MULHU":
        return ((a * b) >> 32) & M32
    if name == "DIV":
        if b == 0:
            return M32
        if a == 0x80000000 and b == M32:
            return 0x80000000
        q = abs(sa) // abs(sb)
        if (sa < 0) != (sb < 0):
            q = -q
        return q & M32
    if name == "DIVU":
        return M32 if b == 0 else a // b
    if name == "REM":
        if b == 0:
            return a
        if a == 0x80000000 and b == M32:
            return 0
        r = abs(sa) % abs(sb)
        if sa < 0:
            r = -r
        return r & M32
    if name == "REMU":
        return a if b == 0 else a % b
    raise ValueError(name)


def execute(regs, ins):
    """regs: 长 32 的列表（regs[0] 必须为 0）。返回 (legal, rd, result)；非法时 rd 为字段值、result 为 None。
    不修改 regs。"""
    d = decode(ins)
    if d is None:
        return (False, (ins >> 7) & 31, None)
    name, rd, rs1, rs2, imm = d
    a = regs[rs1]
    b = regs[rs2] if rs2 is not None else (imm & M32)
    return (True, rd, alu(name, a, b))


def disasm(ins):
    d = decode(ins)
    if d is None:
        return f"ILLEGAL(0x{ins & M32:08x})"
    name, rd, rs1, rs2, imm = d
    if rs2 is not None:
        return f"{name} x{rd},x{rs1},x{rs2} (0x{ins:08x})"
    return f"{name} x{rd},x{rs1},{imm} (0x{ins:08x})"


# ---------------------------------------------------------------- 非法字的各类（spec §5）
# 低两位为 11 的 opcode（ins[6:0]），除 OP 与 OP-IMM 外全部非法；这些有名字的单列一类。
NAMED_OPCODES = {
    "LUI": 0b0110111, "AUIPC": 0b0010111, "JAL": 0b1101111, "JALR": 0b1100111,
    "BRANCH": 0b1100011, "LOAD": 0b0000011, "STORE": 0b0100011, "MISC_MEM": 0b0001111,
    "SYSTEM": 0b1110011, "OP_32": 0b0111011, "OP_IMM_32": 0b0011011, "AMO": 0b0101111,
}
OTHER_OPCODES = [(i << 2) | 3 for i in range(32)
                 if ((i << 2) | 3) not in (OP, OP_IMM) and ((i << 2) | 3) not in NAMED_OPCODES.values()]
ILLEGAL_CLASSES = (
    [f"OPC_{n}" for n in NAMED_OPCODES]
    + ["OPC_OTHER", "LOW2_NOT_11", "OP_BAD_FUNCT7", "OP_SUBSRA_BAD_FUNCT3",
       "SLLI_BAD_IMM", "SRXI_BAD_IMM", "SPECIAL_WORD"]
)
# 一些具体的系统/特殊字
SPECIAL_WORDS = [0x00000000, 0xFFFFFFFF, 0x00000073, 0x00100073, 0x10500073, 0x30200073,
                 0x0000000F, 0x0FF0000F, 0x0000100F, 0x00000013 ^ 0x3, 0x00000033 ^ 0x1,
                 0x8000000F, 0x34011173]


def rand_illegal(rng, cls):
    """按类 cls 随机给出一个非法字（rng: random.Random）。"""
    r = rng.getrandbits(32)
    if cls.startswith("OPC_") and cls != "OPC_OTHER":
        op = NAMED_OPCODES[cls[4:]]
        w = (r & ~0x7F) | op
    elif cls == "OPC_OTHER":
        w = (r & ~0x7F) | rng.choice(OTHER_OPCODES)
    elif cls == "LOW2_NOT_11":
        # 一半取看上去合法的 OP/OP-IMM 编码只改低两位，一半随机
        if rng.random() < 0.5:
            base = rng.choice([OP, OP_IMM])
            w = (r & ~0x7F) | (base & ~3)
        else:
            w = r & ~3
        w |= rng.choice([0, 1, 2])
    elif cls == "OP_BAD_FUNCT7":
        f7 = rng.choice([f for f in range(128) if f not in (0x00, 0x20, 0x01)])
        w = (f7 << 25) | (r & 0x01FFFF80) | OP
    elif cls == "OP_SUBSRA_BAD_FUNCT3":
        f3 = rng.choice([1, 2, 3, 4, 6, 7])
        w = (0x20 << 25) | (r & 0x01F00000) | (r & 0x000F8000) | (f3 << 12) | (r & 0xF80) | OP
    elif cls == "SLLI_BAD_IMM":
        hi = rng.randrange(1, 128)
        w = (hi << 25) | (r & 0x01FF8000) | (1 << 12) | (r & 0xF80) | OP_IMM
    elif cls == "SRXI_BAD_IMM":
        hi = rng.choice([f for f in range(128) if f not in (0x00, 0x20)])
        w = (hi << 25) | (r & 0x01FF8000) | (5 << 12) | (r & 0xF80) | OP_IMM
    elif cls == "SPECIAL_WORD":
        w = rng.choice(SPECIAL_WORDS)
    else:
        raise ValueError(cls)
    w &= M32
    assert decode(w) is None, (cls, hex(w))
    return w


def all_illegal_directed(rng):
    """test_illegal 用的定向集合：每类都按字段穷举，返回 [(cls, word)]。"""
    out = []
    # 每个低两位为 11 的非法 opcode（30 个），每个 8 个随机字段 + 字段全 0 + 字段全 1
    for i in range(32):
        op = (i << 2) | 3
        if op in (OP, OP_IMM):
            continue
        name = next((n for n, v in NAMED_OPCODES.items() if v == op), f"OTHER_{op:07b}")
        words = [op, (M32 & ~0x7F) | op]
        # 看上去像合法 funct3/funct7 的字段
        words += [(enc_r("ADD", 5, 6, 7) & ~0x7F) | op, (enc_r("MUL", 5, 6, 7) & ~0x7F) | op,
                  (enc_i("ADDI", 5, 6, -1) & ~0x7F) | op, (enc_i("SRAI", 5, 6, 3) & ~0x7F) | op]
        words += [(rng.getrandbits(32) & ~0x7F) | op for _ in range(6)]
        out += [(f"OPC_{name}", w) for w in words]
    # 低两位不是 11：每条合法指令的编码改低两位（00/01/10），外加随机
    for n in ALL_NAMES:
        w = enc(n, 5, 6, 7 if n in R_ENC else (3 if n in SHIFT_IMM else -5))
        for low in (0, 1, 2):
            out.append(("LOW2_NOT_11", (w & ~3) | low))
    out += [("LOW2_NOT_11", (rng.getrandbits(32) & ~3) | rng.choice([0, 1, 2])) for _ in range(30)]
    # OP 的每个非法 funct7（125 个），funct3 轮换 + 每个再随机一个
    for f7 in range(128):
        if f7 in (0x00, 0x20, 0x01):
            continue
        for f3 in (f7 % 8, (f7 + 3) % 8):
            out.append(("OP_BAD_FUNCT7", (f7 << 25) | (9 << 20) | (10 << 15) | (f3 << 12) | (11 << 7) | OP))
    # funct7=0100000 的 6 个非法 funct3
    for f3 in (1, 2, 3, 4, 6, 7):
        for rdv in (0, 12):
            out.append(("OP_SUBSRA_BAD_FUNCT3", (0x20 << 25) | (13 << 20) | (14 << 15) | (f3 << 12) | (rdv << 7) | OP))
    # SLLI 的 imm[11:5] 非 0（127 个）
    for hi in range(1, 128):
        out.append(("SLLI_BAD_IMM", (hi << 25) | ((hi % 32) << 20) | (15 << 15) | (1 << 12) | (16 << 7) | OP_IMM))
    # SRLI/SRAI 的 imm[11:5] 非 0、非 0100000（126 个）
    for hi in range(128):
        if hi in (0x00, 0x20):
            continue
        out.append(("SRXI_BAD_IMM", (hi << 25) | ((hi % 32) << 20) | (17 << 15) | (5 << 12) | (18 << 7) | OP_IMM))
    out += [("SPECIAL_WORD", w) for w in SPECIAL_WORDS]
    for cls, w in out:
        assert decode(w) is None, (cls, hex(w))
    return out


# ---------------------------------------------------------------- 随机合法指令（寄存器间有依赖）
BOUNDARY = [0, 1, M32, 0x7FFFFFFF, 0x80000000]
IMM_BOUNDARY = [0, 1, -1, 2047, -2048, 2, -2, 0x555, -0x556]


def rand_imm(rng, name):
    if name in SHIFT_IMM:
        return rng.choice([0, 31, rng.randrange(32), rng.randrange(32)])
    if rng.random() < 0.35:
        return rng.choice(IMM_BOUNDARY)
    return rng.randrange(-2048, 2048)


def pick_src(rng, recent, p_dep=0.75):
    """依赖规则：概率 p_dep 取最近几条（≤4）合法指令的 rd 之一，否则在 x0..x31 中均匀取。"""
    if recent and rng.random() < p_dep:
        return rng.choice(recent)
    return rng.randrange(32)


def rand_legal(rng, recent, names=ALL_NAMES):
    """返回指令字。recent: 最近几条合法指令的 rd（不含 x0）。"""
    name = rng.choice(names)
    u = rng.random()
    if u < 0.03:
        rd = 0
    elif u < 0.08 and recent:
        rd = recent[-1]
    else:
        rd = rng.randrange(1, 32)
    rs1 = pick_src(rng, recent)
    if rng.random() < 0.04:
        rs1 = rd  # rs1 = rd（含 rs1=rs2=rd）
    if name in R_ENC:
        rs2 = pick_src(rng, recent)
        if rng.random() < 0.04:
            rs2 = rs1
        return enc_r(name, rd, rs1, rs2)
    return enc_i(name, rd, rs1, rand_imm(rng, name))


TRIVIAL = (0, 1, M32, 0xFFFFFFFE)


class Stream:
    """寄存器间有依赖的随机合法指令流（仿真 test_func 与板测共用）。

    - 依赖：候选表 = 最近 DEPTH=8 条合法指令的 rd（不含 x0）；其中值为 0/1/−1/−2 的只以 KEEP=0.1 的概率留在候选表里
      （否则结果迅速退化成 0/1，见 notes/test-plan.md）。rs1/rs2 以 0.75 的概率取候选表之一，否则在 x0..x31 均匀取。
    - 注入：R 型且 rs2≠0、rs2≠rs1 时以 P2=0.3 的概率由主机先给 rs2 写一个新值；否则 rs1≠0 时以 P1=0.1 给 rs1 写新值。
      新值 75% 为随机 32 位，25% 为边界值。
    next() 返回 (主机写 [(reg, val)], 指令字)；调用者执行写和指令后调 commit(ins)。
    """
    DEPTH, KEEP, P2, P1 = 8, 0.1, 0.3, 0.1

    def __init__(self, rng, regs):
        from collections import deque
        self.rng = rng
        self.regs = regs          # 与调用者共享的寄存器模型（列表）
        self.recent = deque(maxlen=self.DEPTH)
        self.n = self.dep = self.writes = self.trivial_ops = self.ops = 0

    def fresh(self):
        r = self.rng
        return r.getrandbits(32) if r.random() < 0.75 else r.choice(BOUNDARY + [2, 0xFFFFFFFE])

    def next(self, names=ALL_NAMES):
        rng, regs = self.rng, self.regs
        cand = [x for x in self.recent if regs[x] not in TRIVIAL or rng.random() < self.KEEP]
        ins = rand_legal(rng, cand, names)
        _, rd, rs1, rs2, _ = decode(ins)
        hw = []
        if rs2 is not None and rs2 and rs2 != rs1 and rng.random() < self.P2:
            hw.append((rs2, self.fresh()))
        elif rs1 and rng.random() < self.P1:
            hw.append((rs1, self.fresh()))
        srcs = [rs1] + ([rs2] if rs2 is not None else [])
        hws = {r for r, _ in hw}
        self.n += 1
        self.writes += len(hw)
        if any(s in self.recent and s not in hws for s in srcs):
            self.dep += 1
        after = list(regs)
        for r, v in hw:
            after[r] = v
        for s in srcs:
            self.ops += 1
            self.trivial_ops += after[s] in TRIVIAL
        return hw, ins

    def commit(self, ins):
        rd = (ins >> 7) & 31
        if decode(ins) is not None and rd:
            self.recent.append(rd)

    def stats(self):
        return {"instructions": self.n, "dependent": self.dep, "host_writes": self.writes,
                "trivial_operand_share": round(self.trivial_ops / max(1, self.ops), 4)}


def selftest():
    """模型自检：手算的已知答案。"""
    K = [
        ("ADD", 0x7FFFFFFF, 1, 0x80000000), ("SUB", 0, 1, M32), ("SLL", 1, 31, 0x80000000),
        ("SLL", 1, 32, 1), ("SLT", 0x80000000, 0, 1), ("SLTU", 0x80000000, 0, 0),
        ("SRL", 0x80000000, 31, 1), ("SRA", 0x80000000, 31, M32), ("SRA", 0x80000000, 33, 0xC0000000),
        ("SLTIU", 5, M32, 1),  # imm=-1 先符号扩展 → 0xFFFFFFFF
        ("SLTI", M32, 0, 1), ("XORI", 0x0F0F0F0F, M32, 0xF0F0F0F0),
        ("MUL", 0x80000000, M32, 0x80000000), ("MULH", 0x80000000, 0x80000000, 0x40000000),
        ("MULH", M32, 1, M32), ("MULH", M32, M32, 0), ("MULHU", M32, M32, 0xFFFFFFFE),
        ("MULHSU", M32, M32, M32), ("MULHSU", 0x80000000, M32, 0x80000000), ("MULHSU", 1, M32, 0),
        ("MULHSU", 0x80000000, 0x80000000, 0xC0000000),
        ("DIV", 7, s32(-2) & M32, s32(-3) & M32), ("REM", 7, s32(-2) & M32, 1),
        ("DIV", s32(-7) & M32, 2, s32(-3) & M32), ("REM", s32(-7) & M32, 2, M32),
        ("DIV", 5, 0, M32), ("DIVU", 5, 0, M32), ("REM", 5, 0, 5), ("REMU", 5, 0, 5),
        ("DIV", 0x80000000, M32, 0x80000000), ("REM", 0x80000000, M32, 0),
        ("DIVU", 0x80000000, M32, 0), ("REMU", 0x80000000, M32, 0x80000000),
        ("DIVU", M32, 2, 0x7FFFFFFF), ("REMU", M32, 2, 1),
    ]
    for name, a, b, want in K:
        got = alu(name, a, b)
        assert got == want, (name, hex(a), hex(b), hex(got), hex(want))
    # 编码往返
    for n in ALL_NAMES:
        w = enc(n, 3, 4, 5 if n in R_ENC else (31 if n in SHIFT_IMM else -7))
        d = decode(w)
        assert d is not None and d[0] == n, (n, hex(w), d)
    assert enc_r("ADD", 1, 2, 3) == 0x003100B3
    assert enc_i("ADDI", 1, 0, -1) == 0xFFF00093
    assert enc_i("SRAI", 5, 6, 3) == 0x40335293
    assert enc_r("MUL", 10, 11, 12) == 0x02C58533
    return True


if __name__ == "__main__":
    selftest()
    print("model selftest ok")
