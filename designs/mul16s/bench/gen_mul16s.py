#!/usr/bin/env python3
"""mul16s 数据通路生成器（Builder 的工具，不是设计的一部分）。

生成 rtl/mul16s.sv：radix-4 修正 Booth 部分积 -> Dadda 压缩树 -> 并行前缀加法器，
全部为显式的位级逻辑。逻辑按"层"(level) 组织，第 k 层与第 k+1 层之间是边界 k，
边界 k 是否放流水寄存器由 CUT 掩码按 LAT 选择（generate-if）。

用法: python3 gen_mul16s.py --prefix sklansky|kogge-stone --m4 3,6,9 --m3 4,8 --m2 6 -o rtl/mul16s.sv
"""
import argparse

N = 16          # 操作数位宽
W = 2 * N       # 乘积位宽


class Gen:
    def __init__(self):
        self.level = {}     # name -> level
        self.defs = []      # (level, name, template, ops, comment)
        self.cons = {}      # name -> set(consumer levels)
        self.cnt = 0
        self.vname = {}     # level-0 name -> verilog

    @staticmethod
    def const(x):
        return x in ("1'b0", "1'b1")

    def inp(self, name, vexpr):
        self.level[name] = 0
        self.vname[name] = vexpr
        return name

    def new(self, lvl, tmpl, ops, tag):
        ops = list(ops)
        for o in ops:
            assert not self.const(o)
            assert self.level[o] < lvl, (o, self.level[o], lvl)
        self.cnt += 1
        name = f"{tag}_{self.cnt}"
        self.level[name] = lvl
        self.defs.append((lvl, name, tmpl, ops))
        return name

    # ---- gates with constant folding --------------------------------
    def NOT(self, lvl, x, tag="n"):
        if x == "1'b0":
            return "1'b1"
        if x == "1'b1":
            return "1'b0"
        return self.new(lvl, "~{0}", [x], tag)

    def AND(self, lvl, x, y, tag="and"):
        if x == "1'b0" or y == "1'b0":
            return "1'b0"
        if x == "1'b1":
            return y
        if y == "1'b1":
            return x
        return self.new(lvl, "{0} & {1}", [x, y], tag)

    def OR(self, lvl, x, y, tag="or"):
        if x == "1'b1" or y == "1'b1":
            return "1'b1"
        if x == "1'b0":
            return y
        if y == "1'b0":
            return x
        return self.new(lvl, "{0} | {1}", [x, y], tag)

    def XOR(self, lvl, x, y, tag="xor"):
        if x == "1'b0":
            return y
        if y == "1'b0":
            return x
        if x == "1'b1":
            return self.NOT(lvl, y, tag)
        if y == "1'b1":
            return self.NOT(lvl, x, tag)
        return self.new(lvl, "{0} ^ {1}", [x, y], tag)

    def XNOR(self, lvl, x, y, tag="xnor"):
        if self.const(x) or self.const(y):
            return self.NOT(lvl, self.XOR(lvl, x, y, tag), tag) if False else self._xnor_c(lvl, x, y, tag)
        return self.new(lvl, "~({0} ^ {1})", [x, y], tag)

    def _xnor_c(self, lvl, x, y, tag):
        # one or both constant
        if self.const(x) and self.const(y):
            return "1'b1" if x == y else "1'b0"
        c, v = (x, y) if self.const(x) else (y, x)
        return v if c == "1'b1" else self.NOT(lvl, v, tag)

    def FA(self, lvl, x, y, z, tag):
        """returns (sum, carry)"""
        ins = [x, y, z]
        cs = [i for i in ins if self.const(i)]
        vs = [i for i in ins if not self.const(i)]
        ones = sum(1 for i in cs if i == "1'b1")
        if len(vs) == 3:
            s = self.new(lvl, "{0} ^ {1} ^ {2}", vs, tag + "s")
            c = self.new(lvl, "({0} & {1}) | ({0} & {2}) | ({1} & {2})", vs, tag + "c")
            return s, c
        if len(vs) == 2:
            if ones == 0:
                return self.HA(lvl, vs[0], vs[1], tag)
            s = self.new(lvl, "~({0} ^ {1})", vs, tag + "s")
            c = self.new(lvl, "{0} | {1}", vs, tag + "c")
            return s, c
        if len(vs) == 1:
            v = vs[0]
            if ones == 0:
                return v, "1'b0"
            if ones == 1:
                return self.NOT(lvl, v, tag + "s"), v
            return v, "1'b1"
        tot = ones
        return ("1'b1" if tot & 1 else "1'b0"), ("1'b1" if tot >> 1 else "1'b0")

    def HA(self, lvl, x, y, tag):
        return self.XOR(lvl, x, y, tag + "s"), self.AND(lvl, x, y, tag + "c")

    def AO(self, lvl, g, p, g2, tag):
        """g | (p & g2)"""
        if self.const(g) or self.const(p) or self.const(g2):
            return self.OR(lvl, g, self.AND(lvl, p, g2, tag), tag)
        return self.new(lvl, "{0} | ({1} & {2})", [g, p, g2], tag)


def build(prefix, preenc=False):
    g = Gen()
    a = [g.inp(f"a{i}", f"ar[{i}]") for i in range(N)]

    # ---- level 1: Booth 编码（preenc 时在输入寄存器之前完成，寄存的是编码结果） ----
    L = 1
    one, two, neg = [], [], []
    if preenc:
        for j in range(N // 2):
            one.append(g.inp(f"eo{j}", f"er_one[{j}]"))
            two.append(g.inp(f"et{j}", f"er_two[{j}]"))
            neg.append(g.inp(f"en{j}", f"er_neg[{j}]"))
    else:
        b = [g.inp(f"b{i}", f"br[{i}]") for i in range(N)]
        for j in range(N // 2):
            b1 = b[2 * j + 1]
            b0 = b[2 * j]
            bm = b[2 * j - 1] if j > 0 else None
            if bm is None:
                one.append(b0)                                   # one = b0 ^ 0
                two.append(g.new(L, "{0} & ~{1}", [b1, b0], f"two{j}"))
            else:
                one.append(g.new(L, "{0} ^ {1}", [b0, bm], f"one{j}"))
                two.append(g.new(L, "({0} & ~{1} & ~{2}) | (~{0} & {1} & {2})", [b1, b0, bm], f"two{j}"))
            neg.append(b1)

    # ---- level 2: 部分积位矩阵 -------------------------------------
    L = 2
    cols = [[] for _ in range(W)]

    def ppbit(j, i):
        ai = a[i] if i < N else a[N - 1]
        am = (a[i - 1] if i - 1 < N else a[N - 1]) if i > 0 else None
        if am is None:
            return g.new(L, "({0} & {1}) ^ {2}", [one[j], ai, neg[j]], f"pp{j}_{i}")
        return g.new(L, "(({0} & {1}) | ({2} & {3})) ^ {4}", [one[j], ai, two[j], am, neg[j]], f"pp{j}_{i}")

    def ppbit_n(j):
        # ~s_j: 符号位取反
        ai = a[N - 1]
        return g.new(L, "~((({0} | {1}) & {2}) ^ {3})", [one[j], two[j], ai, neg[j]], f"ns{j}")

    for j in range(N // 2):
        base = 2 * j
        for i in range(N):
            cols[base + i].append(ppbit(j, i))
        if j == 0:
            s0 = ppbit(0, N)
            cols[16].append(s0)
            cols[17].append(s0)
            cols[18].append(ppbit_n(0))
        else:
            if base + 16 < W:
                cols[base + 16].append(ppbit_n(j))
            if base + 17 < W:
                cols[base + 17].append("1'b1")
        cols[base].append(neg[j])

    # ---- levels 3..: Dadda --------------------------------------------
    def key(x):
        return -1 if g.const(x) else g.level[x]

    h = max(len(c) for c in cols)
    seq = [2]
    while seq[-1] < h:
        seq.append(seq[-1] * 3 // 2)
    targets = [d for d in reversed(seq) if d < h]
    lvl = 3
    stats = []
    for d in targets:
        carries = []
        newcols = []
        nfa = nha = 0
        for c in range(W):
            col = sorted(cols[c], key=key)
            n = len(col)
            e = n + len(carries) - d
            outc = []
            out = []
            if e > 0:
                fa, ha = e // 2, e % 2
                assert 3 * fa + 2 * ha <= n, (c, n, e)
                k = 0
                for _ in range(fa):
                    s, cy = g.FA(lvl, col[k], col[k + 1], col[k + 2], f"d{lvl}c{c}f")
                    k += 3
                    out.append(s)
                    outc.append(cy)
                    nfa += 1
                for _ in range(ha):
                    s, cy = g.HA(lvl, col[k], col[k + 1], f"d{lvl}c{c}h")
                    k += 2
                    out.append(s)
                    outc.append(cy)
                    nha += 1
                rest = col[k:]
            else:
                rest = col
            newcols.append([x for x in rest + out + carries if x != "1'b0"])
            carries = outc if c + 1 < W else []
        cols = newcols
        stats.append((lvl, d, nfa, nha))
        lvl += 1
    assert max(len(c) for c in cols) <= 2

    # ---- CPA: pg ---------------------------------------------------------
    L = lvl
    gg, pp = [], []
    for c in range(W):
        col = cols[c] + ["1'b0"] * (2 - len(cols[c]))
        x, y = col
        gg.append(g.AND(L, x, y, f"g{c}") if c < W - 1 else "1'b0")
        pp.append(g.XOR(L, x, y, f"p{c}"))
    lvl += 1

    # ---- 前缀树: G[i] = 第 i 位向第 i+1 位的进位 --------------------------
    G = list(gg)
    P = list(pp)
    nlev = (W - 1).bit_length()  # 5
    for k in range(nlev):
        d = 1 << k
        NG, NP = list(G), list(P)
        for i in range(W - 1):
            if prefix == "kogge-stone":
                if i >= d:
                    j = i - d
                else:
                    continue
            else:  # sklansky
                if (i >> k) & 1:
                    j = ((i >> k) << k) - 1
                else:
                    continue
            NG[i] = g.AO(lvl, G[i], P[i], G[j], f"G{k}_{i}")
            # P 只在后面还要用时才需要（死代码最后剪掉）
            NP[i] = g.AND(lvl, P[i], P[j], f"P{k}_{i}")
        G, P = NG, NP
        lvl += 1

    # ---- 和 ------------------------------------------------------------
    outs = []
    for c in range(W):
        if c == 0:
            outs.append(pp[0])
        else:
            outs.append(g.XOR(lvl, pp[c], G[c - 1], f"sum{c}"))
    LMAX = lvl
    return g, outs, LMAX, stats


def prune(g, outs):
    used = set(o for o in outs if not g.const(o))
    deps = {name: ops for (_, name, _, ops) in g.defs}
    stack = list(used)
    while stack:
        x = stack.pop()
        for o in deps.get(x, []):
            if o not in used:
                used.add(o)
                stack.append(o)
    g.defs = [d for d in g.defs if d[1] in used]
    cons = {}
    for (lvl, name, _, ops) in g.defs:
        for o in ops:
            cons.setdefault(o, set()).add(lvl)
    return used, cons


KEEP = set()
LAT_DEFAULT = 4


def emit(prefix, masks, path, preenc=False):
    g, outs, LMAX, stats = build(prefix, preenc)
    used, cons = prune(g, outs)
    for o in outs:
        assert not g.const(o)
        cons.setdefault(o, set()).add(LMAX + 1)

    # 边界 k (0..LMAX-1) 的活跃信号
    allsig = [n for n in g.level if n in used or n in cons]
    live = {}
    for k in range(LMAX):
        lv = [n for n in allsig if g.level[n] <= k and n in cons and max(cons[n]) > k]
        lv.sort(key=lambda n: (g.level[n], n))
        live[k] = lv
    idx = {k: {n: i for i, n in enumerate(live[k])} for k in live}

    def ref(n, L):
        """信号 n 在第 L 层的引用（经过边界 L-1）"""
        if g.const(n):
            return n
        return f"lv{L-1}_q[{idx[L-1][n]}]"

    def dref(n, k):
        """边界 k 的输入端 lv{k}_d 里信号 n 的来源"""
        if g.level[n] == k:
            return g.vname.get(n, n)
        return f"lv{k-1}_q[{idx[k-1][n]}]"

    NB = LMAX  # 可切边界 1..LMAX-1；边界 LMAX = 输出寄存器
    for lat, m in masks.items():
        assert len(m) == lat - 1, (lat, m)
        for k in m:
            assert 1 <= k < LMAX, k

    def maskstr(m):
        v = 0
        for k in m:
            v |= 1 << k
        return f"{NB}'b{v:0{NB}b}"

    o = []
    w = o.append
    w("// mul16s：16x16 有符号流水线乘法器（sky130_fd_sc_hd）")
    w("// 本文件由 bench/gen_mul16s.py 生成，请勿手改；结构说明见 notes/design.md。")
    w(f"// 结构：radix-4 修正 Booth（8 行 + neg 位）-> Dadda 压缩树 -> {prefix} 前缀加法器（32 位）。")
    w("// 逻辑按层组织：层 k 与层 k+1 之间为边界 k，CUT[k]=1 时边界 k 是一级流水寄存器，否则是直连。")
    if KEEP:
        w("// (* keep *) 标在第 " + ",".join(str(k) for k in sorted(KEEP)) + " 层的信号上：Yosys 把它们当作 abc 网表的边界，abc 不能跨层重构")
        w("// （实测不加时 abc 会把前缀加法器重构成 maj3 行波进位链，见 notes/design.md）。")
    w("// 层：0 输入寄存器输出；" + ("1 空（Booth 编码在输入寄存器之前完成）" if preenc else "1 Booth 编码") + "；2 部分积；"
      + "；".join(f"{l} Dadda 压到 {d} 行（FA {fa}，HA {ha}）" for (l, d, fa, ha) in stats)
      + f"；{stats[-1][0]+1} 进位产生/传播；{stats[-1][0]+2}..{LMAX-1} 前缀树；{LMAX} 求和。")
    w("// 各边界的活跃位数（若在此处切分，即寄存器位数）：")
    w("//   " + "  ".join(f"b{k}:{len(live[k])}" for k in range(1, LMAX)))
    w("")
    w("module mul16s #(")
    w(f"  parameter int LAT = {LAT_DEFAULT}   // 延迟 L：输入在沿 k 被采样，结果在沿 k+L 之后出现（支持 1..4；交付点 {LAT_DEFAULT}）")
    w(") (")
    w("  input  logic               clk,")
    w("  input  logic               rst,       // 高有效，同步复位")
    w("  // a、b、p 都是二进制补码。端口不写 signed 关键字：OpenSTA 读 Yosys 网表时不接受")
    w("  // 带 signed 的端口声明（STA-0164，[engine job]），位模式与有符号声明完全相同。")
    w("  input  logic        [15:0] a,")
    w("  input  logic        [15:0] b,")
    w("  input  logic               in_valid,")
    w("  output logic        [31:0] p,")
    w("  output logic               out_valid")
    w(");")
    w("")
    w("  // 非法 LAT：实例化一个不存在、以错误命名的模块，使每个工具都停在这里")
    w("  if (LAT < 1 || LAT > 4) begin : g_bad_lat")
    w("    mul16s_error_LAT_must_be_1_to_4 u_err ();")
    w("  end")
    w("")
    w("  // 各 LAT 的切分掩码（第 k 位 = 边界 k 放寄存器）")
    w(f"  localparam logic [{NB-1}:0] CUT_L4 = {maskstr(masks[4])};  // 边界 {sorted(masks[4])}")
    w(f"  localparam logic [{NB-1}:0] CUT_L3 = {maskstr(masks[3])};  // 边界 {sorted(masks[3])}")
    w(f"  localparam logic [{NB-1}:0] CUT_L2 = {maskstr(masks[2])};  // 边界 {sorted(masks[2])}")
    w(f"  localparam logic [{NB-1}:0] CUT    = (LAT == 4) ? CUT_L4 : (LAT == 3) ? CUT_L3 :")
    w(f"                                     (LAT == 2) ? CUT_L2 : '0;")
    w("")
    w("  // ---- 有效位链：LAT+1 位，只有它复位 ----")
    w("  logic [LAT:0] vld;")
    w("  always_ff @(posedge clk) begin")
    w("    if (rst) vld <= '0;")
    w("    else     vld <= {vld[LAT-1:0], in_valid};")
    w("  end")
    w("  assign out_valid = vld[LAT];")
    w("")
    if preenc:
        w("  // ---- 输入寄存器（沿 k），不复位、无使能 ----")
        w("  // b 在进入输入寄存器之前做 radix-4 Booth 编码：数字 j = -2*b[2j+1] + b[2j] + b[2j-1]（b[-1]=0），")
        w("  // 寄存 one（|d|=1）、two（|d|=2）、neg（d<0 即 b[2j+1]）三组各 8 位；a 原样寄存。")
        w("  logic [7:0] e_one, e_two, e_neg;")
        w("  logic [7:0] bm;  // bm[j] = b[2j-1]，b[-1] = 0")
        w("  assign bm = {b[13], b[11], b[9], b[7], b[5], b[3], b[1], 1'b0};")
        w("  for (genvar j = 0; j < 8; j++) begin : g_enc")
        w("    assign e_one[j] = b[2*j] ^ bm[j];")
        w("    assign e_two[j] = (b[2*j+1] & ~b[2*j] & ~bm[j]) | (~b[2*j+1] & b[2*j] & bm[j]);")
        w("    assign e_neg[j] = b[2*j+1];")
        w("  end")
        w("  logic [15:0] ar;")
        w("  logic [7:0]  er_one, er_two, er_neg;")
        w("  always_ff @(posedge clk) begin")
        w("    ar     <= a;")
        w("    er_one <= e_one;")
        w("    er_two <= e_two;")
        w("    er_neg <= e_neg;")
        w("  end")
    else:
        w("  // ---- 输入寄存器（沿 k），不复位、无使能 ----")
        w("  logic [15:0] ar, br;")
        w("  always_ff @(posedge clk) begin")
        w("    ar <= a;")
        w("    br <= b;")
        w("  end")
    w("")
    bylvl = {}
    for d in g.defs:
        bylvl.setdefault(d[0], []).append(d)
    for k in range(0, LMAX + 1):
        if k >= 1:
            w(f"  // ---- 层 {k} ----")
            for (lvl, name, tmpl, ops) in bylvl.get(k, []):
                w(f"  (* keep *) logic {name};" if lvl in KEEP else f"  logic {name};")
                w(f"  assign {name} = " + tmpl.format(*[ref(x, k) for x in ops]) + ";")
        if k == LMAX:
            break
        lv = live[k]
        n = len(lv)
        w(f"  // ---- 边界 {k}：{n} 位 ----")
        w(f"  logic [{n-1}:0] lv{k}_d, lv{k}_q;")
        for i, s in enumerate(lv):
            w(f"  assign lv{k}_d[{i}] = {dref(s, k)};")
        if k == 0:
            w(f"  assign lv0_q = lv0_d;")
        else:
            w(f"  if (CUT[{k}]) begin : g_reg{k}")
            w(f"    always_ff @(posedge clk) lv{k}_q <= lv{k}_d;")
            w(f"  end else begin : g_wire{k}")
            w(f"    assign lv{k}_q = lv{k}_d;")
            w(f"  end")
        w("")
    # 输出寄存器
    w("  // ---- 输出寄存器（沿 k+L），p 直接由寄存器驱动 ----")
    w("  logic [31:0] pd;")
    for c in range(W):
        o_ = outs[c]
        src = o_
        if g.level[o_] != LMAX:
            # 输出位在更早的层就已确定：经过边界 LMAX-1 取得
            src = f"lv{LMAX-1}_q[{idx[LMAX-1][o_]}]"
        w(f"  assign pd[{c}] = {src};")
    w("  always_ff @(posedge clk) p <= pd;")
    w("")
    w("endmodule")
    with open(path, "w") as f:
        f.write("\n".join(o) + "\n")
    print("LMAX", LMAX, "stats", stats)
    print("live widths", {k: len(live[k]) for k in range(1, LMAX)})
    print("cells(defs)", len(g.defs))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="sklansky")
    ap.add_argument("--m4", default="")
    ap.add_argument("--m3", default="")
    ap.add_argument("--m2", default="")
    ap.add_argument("-o", default="rtl/mul16s.sv")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--preenc", action="store_true")
    ap.add_argument("--lat-default", type=int, default=4)
    ap.add_argument("--keep", default="", help="层号列表：这些层的信号加 (* keep *)，abc 不跨越它们重构")
    a = ap.parse_args()
    pm = lambda s: [int(x) for x in s.split(",") if x]
    masks = {4: pm(a.m4), 3: pm(a.m3), 2: pm(a.m2)}
    KEEP.update(pm(a.keep))
    globals()["LAT_DEFAULT"] = a.lat_default
    if a.dry:
        g, outs, LMAX, stats = build(a.prefix, a.preenc)
        used, cons = prune(g, outs)
        print("LMAX", LMAX, stats, len(g.defs))
    else:
        emit(a.prefix, masks, a.o, a.preenc)
