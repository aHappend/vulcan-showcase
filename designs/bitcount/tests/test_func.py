"""FUNC：bitcount 顶层的仿真测试，只经端口（spec/architecture.md §2–§6）。

唯一以 test_func 命名的测试 test_func：
  - 开头用 spec §5 的 7 个锚点自检参考模型（tests/bitcount_ref.py）。
  - 事先生成整条逐拍激励（固定种子），并用按 spec §3/§4 写的逐拍模型算出每一拍 reg_rvalid 和 reg_rdata 的期望；
    仿真时每个下降沿比较一次（该拍 rvalid 必须与期望相同，rvalid=1 时 rdata 逐位相同），再驱动下一拍的输入。
    每拍工作量固定，不依赖输出值；没有任何等待输出的地方，所以 null 设计上也有界。
  - 覆盖：复位（复位沿上的读无应答、写被忽略、rst_n 拉低当拍 rvalid 立即为低）、复位值、未定义索引读 0、
    只读/未定义/高位别名索引写无效、WR_COUNT 计数、ID、读延迟恰好 1 拍、背靠背读、无读无 rvalid、
    r=w 同沿读写、r=w+1（OPERAND 已新、结果仍旧）、r≥w+2（含 w+16）读到新结果、中途再复位；
    操作数：0、全 1、64 个单 1、64 个单 0、20,100 个固定种子随机数（1 的密度变化，POPCNT/CLZ/CTZ 0..64 全出现）。
  - METRICS["operands_checked"]：本测试在仿真中逐位比对过六个结果（r≥w+2 读回、等于参考模型）的操作数个数。
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer

import bitcount_ref as ref

TOP = "bitcount"
METRICS = {}

SEED = 20261225
N_RANDOM = 20_100
M64 = ref.M64

# 未定义索引：低位与 0..8 别名的高位索引（18 位全译码），以及若干零散索引
ALIASES = [(1 << j) | k for j in range(4, 18) for k in range(9)]
UNDEF_FIXED = [9, 10, 11, 15, 0x10, 0xFF, 0x100, 0x1FF00, 0x1FF05, 0x20000, 0x20008, 0x2FFFF,
               0x3FFF8, 0x3FFFF, 0x12345] + ALIASES


def _name(a):
    return ref.NAMES[a] if a < 9 else "未定义"


class Schedule:
    """逐拍激励：第 c 项在第 c 个 clk 上升沿（edge c）被采样。"""

    def __init__(self):
        self.rst, self.rd, self.wr, self.addr, self.wdata = [], [], [], [], []
        self.tag, self.phase = [], []
        self.phases = []
        self.cur = 0
        self.blocks = 0  # 需要六个结果全部 r≥w+2 读回的操作数个数

    def set_phase(self, name):
        self.phases.append(name)
        self.cur = len(self.phases) - 1

    def cyc(self, rst=1, rd=0, wr=0, addr=0, wdata=0, tag=None):
        self.rst.append(rst)
        self.rd.append(rd)
        self.wr.append(wr)
        self.addr.append(addr)
        self.wdata.append(wdata & M64)
        self.tag.append(tag)
        self.phase.append(self.cur)

    def idle(self, n=1):
        for _ in range(n):
            self.cyc()

    def read(self, a, tag=None):
        self.cyc(rd=1, addr=a, tag=tag)

    def write(self, a, d):
        self.cyc(wr=1, addr=a, wdata=d)


class Model:
    """spec §3/§4 的逐拍模型：edge() 在一个上升沿上更新，返回该沿之后到下一沿之间 rvalid/rdata 的期望。"""

    def __init__(self):
        self.operand = 0
        self.wr = 0
        self.res = ref.results(0)
        self.lw_edge = None  # 最近一次被接受的 OPERAND 写所在的沿
        self.lw_val = 0

    def value(self, a):
        if a == 0:
            return self.operand
        if 1 <= a <= 6:
            return self.res[a - 1]
        if a == 7:
            return ref.ID_VALUE
        if a == 8:
            return self.wr
        return 0

    def edge(self, c, rst, rd, wr, a, d):
        if not rst:
            self.operand, self.wr, self.res = 0, 0, ref.results(0)
            self.lw_edge, self.lw_val = None, 0
            return 0, None
        rv, rdata = (1, self.value(a)) if rd else (0, None)
        new_res = ref.results(self.operand)  # R-2：结果由沿前的 OPERAND 算
        if wr and a == 0:
            self.operand = d
            self.wr = (self.wr + 1) & M64
            self.lw_edge, self.lw_val = c, d
        self.res = new_res
        return rv, rdata


def operand_block(s, rng, x, idx, pending_rw):
    """写一个操作数并读回：返回下一块是否要与本块最后的 OPERAND 读同沿写（R-6）。"""
    if pending_rw or rng.random() < 0.05:
        s.cyc(rd=1, wr=1, addr=0, wdata=x)  # r=w：读到旧 OPERAND
    else:
        s.write(0, x)
    # r = w+1
    u = rng.random()
    if u < 0.35:
        s.read(0)                       # OPERAND 已是新值
    elif u < 0.60:
        s.read(rng.randint(1, 6))       # 结果寄存器仍是上一个操作数的结果
    elif u < 0.70:
        s.read(rng.choice((7, 8)))
    elif u < 0.75:
        s.read(rng.choice(UNDEF_FIXED))
    else:
        s.idle()
    # 第一个新结果读的位置：r = w+2+g
    u = rng.random()
    g = 0 if u < 0.70 else (rng.randint(1, 13) if u < 0.90 else 14)
    s.idle(g)
    items = [("r", k) for k in range(1, 7)] + [("r", 0)]
    if rng.random() < 0.3:
        items.append(("r", 8))
    if rng.random() < 0.1:
        items.append(("r", 7))
    if rng.random() < 0.1:
        items.append(("r", rng.choice(UNDEF_FIXED)))
    if rng.random() < 0.04:
        bad = rng.choice(list(range(1, 9)) + UNDEF_FIXED)
        items.append(("w", bad))
    first = items[:6]
    rest = items[6:]
    rng.shuffle(first)
    # 第一个读必须是结果读（g=14 时它正好在 w+16）
    order = [first[0]] + first[1:] + rest
    tail = order[1:]
    rng.shuffle(tail)
    order = [order[0]] + tail
    for i, (kind, a) in enumerate(order):
        if i and rng.random() < 0.15:
            s.idle(rng.randint(1, 3))
        if kind == "w":
            s.write(a, rng.getrandbits(64))
        else:
            s.read(a, tag=(idx, a, x) if 1 <= a <= 6 else None)
    s.blocks += 1
    u = rng.random()
    if u < 0.10:
        return True   # 下一块的写那一拍同时读 OPERAND（r=w，读到本块的 x）
    if u < 0.20:
        s.idle(rng.randint(1, 5))
    return False


def read_all_defined(s, extra_undef=()):
    for a in range(9):
        s.read(a)
    for a in extra_undef:
        s.read(a)


def build():
    rng = random.Random(SEED)
    bnd = ref.boundary_operands()
    rnd = ref.random_operands(rng, N_RANDOM, exclude=bnd)
    ops = bnd + rnd
    ref.check_coverage(ops, "仿真操作数")
    s = Schedule()

    s.set_phase("复位（复位沿上的读写选通）")
    s.cyc(rst=0)
    s.cyc(rst=0, rd=1, addr=0)
    s.cyc(rst=0, wr=1, addr=0, wdata=0xDEADBEEFCAFEF00D)
    s.cyc(rst=0, rd=1, wr=1, addr=0, wdata=0x0123456789ABCDEF)
    s.cyc(rst=0, rd=1, addr=2)
    s.cyc(rst=0, wr=1, addr=0, wdata=M64)

    s.set_phase("释放复位后的复位值与未定义索引")
    read_all_defined(s, UNDEF_FIXED)          # 第一个 rst_n=1 的沿起就读：复位值
    s.idle(3)
    read_all_defined(s)                       # 非背靠背再读一遍
    s.set_phase("只读/未定义/别名索引写无效（复位状态下）")
    for a in list(range(1, 9)) + UNDEF_FIXED:
        s.write(a, rng.getrandbits(64) | 1)
    s.idle(2)
    read_all_defined(s)

    s.set_phase("定向时序：r=w+1 旧结果、r=w+2 新结果、w+16")
    s.write(0, 0x0123456789ABCDEF)
    s.read(1)                                 # w+1：仍是 x=0 的 POPCNT=0
    s.read(1)                                 # w+2：32
    s.write(0, 0x00F0000000000100)
    s.read(0)                                 # w+1：OPERAND 已新
    s.read(2)                                 # w+2：CLZ 8
    s.write(0, 0x8000000000000000)
    s.idle(15)
    s.read(3)                                 # w+16：CTZ 63
    s.read(3)
    s.write(0, 0xFFFFFFFFFFFFFFFE)
    s.read(5)                                 # w+1：旧 BREV
    for a in range(9):
        s.read(a)
    s.set_phase("只读/未定义/别名索引写无效（操作数非零时）")
    for a in list(range(1, 9)) + UNDEF_FIXED:
        s.write(a, rng.getrandbits(64))
    s.idle(1)
    read_all_defined(s)

    half = len(ops) // 2
    pending = False
    s.set_phase("操作数扫描（前半）")
    for i in range(half):
        pending = operand_block(s, rng, ops[i], i, pending)
    s.idle(2)

    s.set_phase("中途复位：rst_n 拉低当拍 rvalid 立即为低、复位沿读写被忽略")
    s.write(0, 0x5A5A5A5A5A5A5A5A)
    s.idle(2)
    s.read(0)                                 # 该读在下一拍被 rst_n 拉低吞掉（R-8）
    s.cyc(rst=0, rd=1, wr=1, addr=0, wdata=0x1111111111111111)
    s.cyc(rst=0, rd=1, addr=8)
    s.cyc(rst=0, wr=1, addr=0, wdata=0x2222222222222222)
    s.set_phase("中途复位释放后的复位值")
    s.read(2)
    s.read(3)
    read_all_defined(s)

    s.set_phase("操作数扫描（后半）")
    pending = False
    for i in range(half, len(ops)):
        pending = operand_block(s, rng, ops[i], i, pending)
    s.set_phase("结尾：WR_COUNT、ID，最后几拍无读")
    s.idle(2)
    s.read(8)
    s.read(7)
    s.idle(4)

    # 离线跑逐拍模型，得出每拍期望，并核对激励本身：每个操作数六个结果都在 r≥w+2 读回且等于参考模型
    m = Model()
    n = len(s.rst)
    exp_rv, exp_rd, lw_e, lw_v = [0] * n, [None] * n, [None] * n, [0] * n
    seen = {}
    for c in range(n):
        rv, rd = m.edge(c, s.rst[c], s.rd[c], s.wr[c], s.addr[c], s.wdata[c])
        exp_rv[c], exp_rd[c] = rv, rd
        lw_e[c], lw_v[c] = m.lw_edge, m.lw_val
        t = s.tag[c]
        if t is not None:
            idx, k, x = t
            assert rv == 1 and rd == ref.results(x)[k - 1], f"测试激励错误：edge {c} 的标记读不是新结果"
            assert m.lw_edge is not None and c >= m.lw_edge + 2 and m.lw_val == x, f"测试激励错误：edge {c}"
            seen[idx] = seen.get(idx, 0) | (1 << k)
    full = [i for i, v in seen.items() if v == 0b1111110]
    assert len(full) == s.blocks == len(ops), f"测试激励错误：{len(full)} / {s.blocks} / {len(ops)}"
    return s, exp_rv, exp_rd, lw_e, lw_v, len(ops)


@cocotb.test()
async def test_func(dut):
    ref.selfcheck()
    s, exp_rv, exp_rd, lw_e, lw_v, n_ops = build()
    n = len(s.rst)
    dut._log.info(f"激励 {n} 拍，操作数 {n_ops} 个")

    sig = (dut.rst_n, dut.reg_read, dut.reg_write, dut.reg_addr, dut.reg_wdata)
    cols = (s.rst, s.rd, s.wr, s.addr, s.wdata)
    prev = [None] * 5

    def drive(c):
        for j in range(5):
            v = cols[j][c]
            if v != prev[j]:
                sig[j].value = v
                prev[j] = v

    def where(c):
        a = s.addr[c]
        w = lw_e[c]
        rel = f"r=w+{c - w}" if w is not None else "复位后未写过 OPERAND"
        return (f"edge {c}（{s.phases[s.phase[c]]}）：rst_n={s.rst[c]} reg_read={s.rd[c]} reg_write={s.wr[c]} "
                f"reg_addr={a:#07x}({_name(a)})；当前操作数 {lw_v[c]:#018x}，{rel}")

    drive(0)
    Clock(dut.clk, 10, unit="ns").start(start_high=False)
    checked = {}
    for c in range(n):
        await FallingEdge(dut.clk)
        rvv = dut.reg_rvalid.value
        assert rvv.is_resolvable, f"{where(c)} 之后 reg_rvalid 不是 0/1：{rvv}"
        rv = int(rvv)
        want = exp_rv[c]
        assert rv == want, (
            f"{where(c)} 之后的那一拍 reg_rvalid={rv}，期望 {want}"
            + ("（该沿采样到读，读延迟应恰好 1 拍）" if want else "（该沿没有被接受的读，不应有应答）"))
        if want:
            dv = dut.reg_rdata.value
            assert dv.is_resolvable, f"{where(c)}：reg_rdata 不是确定值 {dv}"
            got = int(dv)
            exp = exp_rd[c]
            if got != exp:
                t = s.tag[c]
                extra = ""
                if t is not None:
                    extra = f"；这是操作数 #{t[0]} = {t[2]:#018x} 的 {ref.NAMES[t[1]]}（参考模型）"
                assert False, (f"{where(c)}：读 {_name(s.addr[c])} 得 {got:#018x}，期望 {exp:#018x}{extra}")
            t = s.tag[c]
            if t is not None:
                checked[t[0]] = checked.get(t[0], 0) | (1 << t[1])
        if c + 1 < n:
            drive(c + 1)
            if s.rst[c + 1] == 0:
                await Timer(1, unit="ns")
                rv2 = int(dut.reg_rvalid.value)
                assert rv2 == 0, (f"edge {c} 之后 rst_n 拉低 1 ns，reg_rvalid 仍为 {rv2}；"
                                  f"spec R-8：rst_n 为低的每一拍 reg_rvalid 都必须为低")

    n_checked = sum(1 for v in checked.values() if v == 0b1111110)
    assert n_checked == n_ops, f"逐位比对过六个结果的操作数 {n_checked} 个，计划 {n_ops} 个"
    assert n_checked >= 20_130
    METRICS["operands_checked"] = n_checked
    dut._log.info(f"operands_checked = {n_checked}，共 {n} 拍")
