"""freq_meter 的 cocotb 测试（Verifier），只经顶层端口驱动，不读内部信号。

依据：合同 v1 的 FUNC、ERR 与 Conventions；spec/architecture.md 第 3–5 节（寄存器表、启动规则 A/B/C、读时序）。
参考模型：tests/fm_model.py（逐拍定义 + 闭式，自检）。

时序约定（spec §1/§5）：沿 e 的访问 = 在 clk 第 e 个上升沿采样到 reg_write/reg_read。测试在下降沿驱动输入，
在上升沿后 ReadOnly 采样输出。读回值是沿 R−1 之后的寄存器值；完成沿 E 只用 spec 的界：W+P+G <= E <= W+P+G+16。
所以“采样沿 <= W+P+G 的读”一定看到测量中的值，“采样沿 >= W+P+G+17 的读”一定看到完成后的值。
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer

import fm_model as fm

TOP = "freq_meter"
METRICS = {}

ID_VALUE = 0x4652_4551_4D54_5231
CFG_N, CFG_H, CFG_H2, CFG_P, CFG_G = 0x20, 0x21, 0x22, 0x23, 0x24
CFG_REGS = (CFG_N, CFG_H, CFG_H2, CFG_P, CFG_G)
START, STATUS, COUNT, MAX_W, MIN_W = 0x28, 0x29, 0x2A, 0x2B, 0x2C
NUM_ACC, NUM_REJ, NUM_DONE = 0x30, 0x31, 0x32
WAIT0 = 0x8000
BUSY, DONE, ERR, NOPULSE = 0x1, 0x2, 0x4, 0x8
M32 = (1 << 32) - 1
MASK64 = fm.MASK64
NMAX, GMAX = fm.N_MAX, fm.G_MAX
END_MARGIN = 17          # 采样沿 W+P+G+17 的读看到沿 W+P+G+16 之后的值，>= E

NAMES = {0: "ID", CFG_N: "CFG_N", CFG_H: "CFG_H", CFG_H2: "CFG_H2", CFG_P: "CFG_P", CFG_G: "CFG_G",
         START: "START", STATUS: "STATUS", COUNT: "COUNT", MAX_W: "MAX_W", MIN_W: "MIN_W",
         NUM_ACC: "NUM_ACCEPTED", NUM_REJ: "NUM_REJECTED", NUM_DONE: "NUM_DONE"}


def rname(a):
    if WAIT0 <= a < 0x10000:
        return f"WAIT[{a - WAIT0}]"
    return NAMES.get(a, f"idx {a:#x}")


def cfgs(cfg):
    N, H, H2, P, G = cfg
    return f"N={N:#x} H={H:#x} H2={H2:#x} P={P:#x} G={G:#x}"


class Bus:
    """寄存器总线主机。调用之间总停在某个下降沿上，self.ne = 下一个上升沿的编号（复位释放后从 0 数）。"""

    def __init__(self, dut):
        self.d = dut
        self.ne = 0
        self.L = None

    async def step(self, k=1):
        for _ in range(k):
            await FallingEdge(self.d.clk)
            self.ne += 1

    async def goto(self, edge):
        """停到沿 edge 之前的下降沿，使下一个访问在沿 edge 被采样。"""
        k = edge - self.ne
        assert k >= 0, f"test schedule error: want edge {edge}, already at {self.ne}"
        if k <= 3:
            await self.step(k)
        else:
            await Timer(10 * k - 3, unit="ns")
            await FallingEdge(self.d.clk)
            self.ne += k

    async def write(self, addr, data):
        d = self.d
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data & MASK64
        e = self.ne
        await FallingEdge(d.clk)
        self.ne += 1
        d.reg_write.value = 0
        return e

    async def read(self, addr, maxlat=8, ctx=""):
        """返回 (值, 采样沿 R, 延迟 lat)：rvalid 在沿 R+lat 被采样为 1。检查 rvalid 恰好一拍。"""
        d = self.d
        d.reg_read.value = 1
        d.reg_addr.value = addr
        R = self.ne
        await RisingEdge(d.clk)
        await ReadOnly()
        j = 0                     # 现在看到的是沿 R+j 之后的值（= 沿 R+j+1 采样的值）
        while True:
            if int(d.reg_rvalid.value) == 1:
                data = int(d.reg_rdata.value)
                break
            if j + 1 >= maxlat:
                raise AssertionError(
                    f"{ctx}: read {rname(addr)} sampled at edge {R}: no reg_rvalid within {maxlat} cycles")
            await FallingEdge(d.clk)
            if j == 0:
                d.reg_read.value = 0
            await RisingEdge(d.clk)
            await ReadOnly()
            j += 1
        lat = j + 1
        await FallingEdge(d.clk)
        if j == 0:
            d.reg_read.value = 0
        await RisingEdge(d.clk)
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 0, (
            f"{ctx}: read {rname(addr)} at edge {R}: reg_rvalid high for more than one cycle "
            f"(sampled 1 at edges {R + lat} and {R + lat + 1})")
        await FallingEdge(d.clk)
        self.ne = R + j + 2
        return data, R, lat

    async def rd(self, addr, ctx=""):
        """普通读：检查延迟 1..4 且与第一次普通读相同（spec §5 的 L）。"""
        v, R, lat = await self.read(addr, maxlat=8, ctx=ctx)
        if self.L is None:
            assert 1 <= lat <= 4, f"{ctx}: read {rname(addr)} at edge {R}: latency {lat}, spec says 1 <= L <= 4"
            self.L = lat
        assert lat == self.L, f"{ctx}: read {rname(addr)} at edge {R}: latency {lat}, earlier reads {self.L}"
        return v

    async def expect(self, addr, want, ctx=""):
        R = self.ne
        got = await self.rd(addr, ctx)
        assert got == want, f"{ctx}: read {rname(addr)} at edge {R}: got {got:#x}, want {want:#x}"
        return got

    async def write_cfg_start(self, cfg, start_data=1):
        """五个配置寄存器在相邻的沿写入，START 紧跟在下一沿（沿 W−1 写的 CFG_G 必须在沿 W 生效）。"""
        for a, v in zip(CFG_REGS, cfg):
            await self.write(a, v)
        return await self.write(START, start_data)


async def setup(dut):
    """启动时钟、复位，并检查复位值（spec §4 末段、§3）。返回 Bus。"""
    Clock(dut.clk, 10, unit="ns").start()
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(6):
        await FallingEdge(dut.clk)
    dut.rst_n.value = 1
    bus = Bus(dut)
    await bus.step(2)
    ctx = "after reset"
    await bus.expect(0, ID_VALUE, ctx)
    for a in (STATUS, COUNT, MAX_W, MIN_W, NUM_ACC, NUM_REJ, NUM_DONE) + CFG_REGS:
        await bus.expect(a, 0, ctx)
    return bus


async def counters(bus, ctx):
    return (await bus.rd(NUM_ACC, ctx), await bus.rd(NUM_REJ, ctx), await bus.rd(NUM_DONE, ctx))


async def check_deltas(bus, before, dacc, drej, ddone, ctx):
    after = await counters(bus, ctx)
    want = ((before[0] + dacc) & M32, (before[1] + drej) & M32, (before[2] + ddone) & M32)
    assert after == want, (f"{ctx}: counters (NUM_ACCEPTED, NUM_REJECTED, NUM_DONE) {before} -> {after}, "
                           f"want {want} (deltas +{dacc} +{drej} +{ddone})")


async def check_result(bus, exp, ctx, status_extra=0):
    cnt, mx, mn, nop = exp
    st = await bus.rd(STATUS, ctx)
    want_st = DONE | (NOPULSE if nop else 0) | status_extra
    got = (st, await bus.rd(COUNT, ctx), await bus.rd(MAX_W, ctx), await bus.rd(MIN_W, ctx))
    want = (want_st, cnt, mx, mn)
    assert got == want, (f"{ctx}: (STATUS, COUNT, MAX_W, MIN_W) = ({got[0]:#x}, {got[1]}, {got[2]}, {got[3]}), "
                         f"want ({want[0]:#x}, {cnt}, {mx}, {mn})  [model count={cnt} max={mx} min={mn} nopulse={nop}]")


async def busy_reads(bus, W, P, G, ctx, regs=(STATUS, COUNT, MAX_W, MIN_W)):
    """测量中读：采样沿 <= W+P+G 的读必须是 STATUS=BUSY、结果 0（spec §4）。只读排得下的。"""
    lim = W + P + G
    for a in regs:
        if bus.ne > lim:
            return
        want = BUSY if a == STATUS else 0
        await bus.expect(a, want, f"{ctx} [measurement in progress, started at edge {W}, gate ends edge {lim}]")


async def run_case(bus, label, cfg, rng=None, mid=True):
    """一次合法测量：写配置并启动、测量中读、等到上界后读结果、核对计数器增量。"""
    N, H, H2, P, G = cfg
    assert fm.legal(*cfg), label
    exp = fm.measure(*cfg)
    ctx = f"{label} ({cfgs(cfg)})"
    before = await counters(bus, ctx)
    W = await bus.write_cfg_start(cfg)
    await busy_reads(bus, W, P, G, ctx)                   # 沿 W+1 起：BUSY=1，结果已清零
    if mid and P + G > 200:
        r = rng or random
        target = r.randint(bus.ne, W + P + G - 12)
        await bus.goto(target)
        await busy_reads(bus, W, P, G, ctx)
    if bus.ne <= W + P + G:                               # 闸门最后一拍对应的沿上仍为忙
        await bus.goto(W + P + G)
        await busy_reads(bus, W, P, G, ctx, regs=(STATUS,))
    await bus.goto(max(bus.ne, W + P + G + END_MARGIN))
    await check_result(bus, exp, ctx)
    await check_deltas(bus, before, 1, 0, 1, ctx)
    return exp


def endpoint_cases():
    M = NMAX
    return [
        ("contract_example1", (10, 3, 5, 0, 22)),
        ("contract_example2_g3", (10, 3, 3, 0, 3)),
        ("contract_example2_g4", (10, 3, 3, 0, 4)),
        ("n2_p0_g1", (2, 1, 1, 0, 1)),
        ("n2_p1_g1", (2, 1, 1, 1, 1)),
        ("n2_p0_g2", (2, 1, 1, 0, 2)),
        ("n2_p1_g2", (2, 1, 1, 1, 2)),
        ("n2_p1_g3", (2, 1, 1, 1, 3)),
        ("n2_p1_g1001", (2, 1, 1, 1, 1001)),
        ("n2_p0_gmax_count_2pow23", (2, 1, 1, 0, GMAX)),
        ("n3_h1_h2_2", (3, 1, 2, 2, 7)),
        ("nmax_h1_h2max_p0_gmax", (M, 1, M - 1, 0, GMAX)),
        ("nmax_hmax_h2_1_pmax_gmax_longest", (M, M - 1, 1, M - 1, GMAX)),
        ("nmax_h1_h2_1_p0_g_eq_n", (M, 1, 1, 0, M)),
        ("nmax_hmax_h2max_p1_g2n", (M, M - 1, M - 1, 1, 2 * M)),
        ("nmax_hmax_h2_1_p0_g_lt_n", (M, M - 1, 1, 0, M - 2)),
        ("h_eq_h2", (1000, 377, 377, 13, 25_000)),
        ("h_lt_h2", (1000, 100, 900, 13, 25_000)),
        ("h_gt_h2", (1000, 900, 100, 13, 25_000)),
        ("h1_h2max", (1000, 1, 999, 0, 5_000)),
        ("hmax_h2_1", (1000, 999, 1, 0, 5_000)),
        ("p0", (777, 300, 500, 0, 7_000)),
        ("pmax", (777, 300, 500, 776, 7_000)),
        ("g1_p0", (50, 20, 30, 0, 1)),
        ("g1_pmid_low", (50, 20, 30, 25, 1)),
        ("g1_phigh", (50, 20, 30, 19, 1)),
        ("g_lt_n", (100_000, 40_000, 60_000, 500, 70_000)),
        ("g_eq_n_p0", (100_000, 40_000, 60_000, 0, 100_000)),
        ("g_eq_n_p500", (100_000, 40_000, 60_000, 500, 100_000)),
        ("g_gt_n", (100_000, 40_000, 60_000, 500, 1_234_567)),
        ("g_lt_n_tiny", (2000, 1999, 1, 1999, 1)),
    ]


def alignment_cases():
    out = []
    for N, H, H2 in ((10, 3, 5), (10, 9, 4), (10, 2, 9), (2, 1, 1), (1000, 999, 999), (65536, 65535, 123)):
        out += [(c[0], c[1:]) for c in fm.align_cases(N, H, H2)]
    # N = 2^20：只取 P=0、k=1（奇，H2=5）和 k=2（偶，H=N−1），控制仿真拍数
    M = NMAX
    for c in fm.align_cases(M, M - 1, 5):
        if c[4] == 0 and ("_k1" in c[0] or "_k2" in c[0]):
            out.append((c[0], c[1:]))
    return out


def draw_random(r):
    N = min(NMAX, max(2, round(2 ** r.uniform(1.0, 20.0))))
    H = r.randint(1, N - 1)
    H2 = r.randint(1, N - 1)
    P = r.randint(0, N - 1)
    G = min(GMAX, max(1, round(2 ** r.uniform(0.0, 24.0))))
    return (N, H, H2, P, G)


# --------------------------------------------------------------------------------------------- FUNC

@cocotb.test()
async def test_func__endpoints(dut):
    """FUNC：各参数端点（N=2、N=2^20、H/H2 为 1 或 N−1、H=H2/H<H2/H>H2、P=0/N−1、G=1/2^24、G<N/=N/>N）。"""
    fm.contract_examples()
    fm.self_check(n_random=500)
    bus = await setup(dut)
    rng = random.Random(1001)
    for label, cfg in endpoint_cases():
        await run_case(bus, label, cfg, rng)


@cocotb.test()
async def test_func__alignment(dut):
    """FUNC：闸门边界对齐（首拍 kN / kN+1；末拍在最后一拍高电平 / 下降沿 / 下一个上升沿，偶数和奇数周期；H 或 H2 = N−1）。"""
    bus = await setup(dut)
    rng = random.Random(1002)
    cases = alignment_cases()
    tags = {t: sum(1 for c in cases if t in c[0]) for t in ("lasthigh", "falltick", "nextrise", "even", "odd", "_P0_", "_P1_")}
    assert all(v > 0 for v in tags.values()), tags
    for label, cfg in cases:
        await run_case(bus, label, cfg, rng)


@cocotb.test()
async def test_func__random(dut):
    """FUNC：随机配置（spec §6 的分布），G<N、G≈N、G≫N 各至少 4 例。"""
    fm.self_check(n_random=500, seed=random.getrandbits(32))
    bus = await setup(dut)
    rng = random.Random(random.getrandbits(32))
    cases = []
    while len(cases) < 24:
        cases.append(draw_random(rng))
    for cat, pred in (("lt", lambda c: c[4] < c[0]), ("approx", lambda c: c[0] / 2 <= c[4] <= 2 * c[0]),
                      ("gg", lambda c: c[4] >= 10 * c[0])):
        while sum(1 for c in cases if pred(c)) < 4:
            c = draw_random(rng)
            if pred(c) and c[3] + c[4] < 4_000_000:
                cases.append(c)
    for i, cfg in enumerate(cases):
        await run_case(bus, f"random#{i}", cfg, rng)
    METRICS["random_cases"] = len(cases)


@cocotb.test()
async def test_func__busy_writes(dut):
    """FUNC：测量中写 START（含紧跟启动的下一拍、闸门最后一拍对应的沿）和写配置被忽略，配置在下次启动生效；
    沿 W−1 写的配置在沿 W 的启动中生效；START 的 wdata[0]=0 无作用；只读寄存器和未映射索引的写被忽略。"""
    bus = await setup(dut)
    A = (1000, 300, 700, 123, 20_000)
    B = (37, 5, 30, 3, 500)
    expA, expB = fm.measure(*A), fm.measure(*B)
    assert expA != expB
    ctx = f"busy writes A=({cfgs(A)}) B=({cfgs(B)})"
    before = await counters(bus, ctx)
    W = await bus.write_cfg_start(A)
    await bus.write(START, 1)                          # 沿 W+1：零间隔的第二次 START，忽略
    for a, v in zip(CFG_REGS, B):                      # 沿 W+2..W+6：测量中写配置 B
        await bus.write(a, v)
    await bus.write(START, 1)                          # 沿 W+7：忽略
    await bus.expect(STATUS, BUSY, ctx + " after START during measurement")
    for a, v in zip(CFG_REGS, B):
        await bus.expect(a, v, ctx + " config read back during measurement")
    await busy_reads(bus, W, A[3], A[4], ctx)
    await bus.goto(W + 10_000)
    await bus.write(START, 1)
    await bus.write(CFG_G, 7)
    await bus.write(CFG_G, B[4])
    await bus.goto(W + A[3] + A[4])                    # BUSY 在沿 W+P+G−1 之后仍为 1：此沿的 START 被忽略
    await bus.write(START, 0xFFFF_FFFF_FFFF_FFFF)
    await bus.goto(W + A[3] + A[4] + END_MARGIN)
    await check_result(bus, expA, ctx + " result of A (writes during A must not change it)")
    await check_deltas(bus, before, 1, 0, 1, ctx + " (STARTs during A are ignored, not counted)")
    # 只写 START：用的是测量中写进去的 B
    before = await counters(bus, ctx)
    W = await bus.write(START, 1)
    await busy_reads(bus, W, B[3], B[4], ctx + " start with B")
    await bus.goto(W + B[3] + B[4] + END_MARGIN)
    await check_result(bus, expB, ctx + " result of B (configuration written during A, START alone)")
    await check_deltas(bus, before, 1, 0, 1, ctx + " B")
    # 沿 W−1 只改 CFG_G，沿 W 启动：用新的 G
    C = B[:4] + (B[4] + 41,)
    before = await counters(bus, ctx)
    await bus.write(CFG_G, C[4])
    W = await bus.write(START, 1)
    await bus.goto(W + C[3] + C[4] + END_MARGIN)
    await check_result(bus, fm.measure(*C), f"CFG_G written at edge W-1 must take effect at START edge W ({cfgs(C)})")
    await check_deltas(bus, before, 1, 0, 1, "C")
    # START 的 wdata[0]=0：什么也不做；只读寄存器、未映射索引和 WAIT 窗口的写被忽略
    before = await counters(bus, ctx)
    await bus.write(CFG_N, 10)
    await bus.write(START, 0xFFFF_FFFF_FFFF_FFFE)
    for a in (STATUS, COUNT, MAX_W, MIN_W, NUM_ACC, NUM_DONE, 0, 0x1, 0x25, 0x8000, 0x1FF00, 0x3FFFF):
        await bus.write(a, 0x1234_5678_9ABC_DEF1)
    await bus.step(40)
    await check_result(bus, fm.measure(*C), "after START with wdata[0]=0 and writes to read-only indexes: "
                       "results must be unchanged")
    await check_deltas(bus, before, 0, 0, 0, "START with wdata[0]=0")
    await bus.expect(0, ID_VALUE, "ID after a write to it")
    for a in (0x1, 0x25, START, 0x1FF00, 0x3FFFF):
        await bus.expect(a, 0, "unmapped/START index read")
    # wdata 全 1（bit0=1）启动：接受
    D = (10, 3, 5, 0, 22)
    before = await counters(bus, ctx)
    for a, v in zip(CFG_REGS, D):
        await bus.write(a, v)
    W = await bus.write(START, 0xFFFF_FFFF_FFFF_FFFF)
    await busy_reads(bus, W, D[3], D[4], "START with wdata all ones")
    await bus.goto(W + D[3] + D[4] + END_MARGIN)
    await check_result(bus, fm.measure(*D), "START with wdata all ones")
    await check_deltas(bus, before, 1, 0, 1, "START all ones")


# --------------------------------------------------------------------------------------------- ERR

def illegal_cases():
    M = NMAX
    base = (10, 3, 5, 0, 22)

    def w(i, v):
        c = list(base)
        c[i] = v
        return tuple(c)
    return [
        ("n0", w(0, 0)), ("n1", w(0, 1)), ("n_2pow20_plus1", (M + 1, 1, 1, 0, 22)),
        ("n_bit32", w(0, (1 << 32) | 10)), ("n_bit63", w(0, (1 << 63) | 10)), ("n_bit21", w(0, (1 << 21) | 10)),
        ("n_allones", w(0, MASK64)),
        ("h0", w(1, 0)), ("h_eq_n", w(1, 10)), ("h_gt_n", w(1, 11)), ("h_bit40", w(1, (1 << 40) | 3)),
        ("h_bit20", w(1, (1 << 20) | 3)),
        ("h2_0", w(2, 0)), ("h2_eq_n", w(2, 10)), ("h2_bit63", w(2, (1 << 63) | 5)), ("h2_bit21", w(2, (1 << 21) | 5)),
        ("p_eq_n", w(3, 10)), ("p_bit32", w(3, 1 << 32)), ("p_bit20", w(3, 1 << 20)),
        ("g0", w(4, 0)), ("g_2pow24_plus1", w(4, GMAX + 1)), ("g_bit25", w(4, (1 << 25) | 22)),
        ("g_bit32", w(4, (1 << 32) | 22)), ("g_bit63", w(4, (1 << 63) | 22)), ("g_allones", w(4, MASK64)),
        ("nmax_h_eq_n", (M, M, 1, 0, 22)), ("nmax_h2_eq_n", (M, 1, M, 0, 22)), ("nmax_p_eq_n", (M, 1, 1, M, 22)),
        ("n2_h2", (2, 2, 1, 0, 22)), ("n2_p2", (2, 1, 1, 2, 22)),
    ]


async def reject(bus, cfg, held, done_bit, ctx):
    """写非法配置并启动：ERR=1、BUSY=0、DONE/NOPULSE/结果保持、NUM_REJECTED+1、不测量。"""
    cnt, mx, mn, nop = held
    before = await counters(bus, ctx)
    W = await bus.write_cfg_start(cfg)
    want_st = ERR | (DONE if done_bit else 0) | (NOPULSE if nop else 0)
    await bus.expect(STATUS, want_st, ctx + f" STATUS right after rejected START (edge {W})")
    for a, v in zip(CFG_REGS, cfg):
        await bus.expect(a, v, ctx + " config read back (full 64 bits)")
    await bus.step(60)                                   # 被拒时不做测量：之后也不会变忙、不会完成
    got = (await bus.rd(STATUS, ctx), await bus.rd(COUNT, ctx), await bus.rd(MAX_W, ctx), await bus.rd(MIN_W, ctx))
    want = (want_st, cnt, mx, mn)
    assert got == want, (f"{ctx}: after rejected START, (STATUS, COUNT, MAX_W, MIN_W) = "
                         f"({got[0]:#x}, {got[1]}, {got[2]}, {got[3]}), want ({want[0]:#x}, {cnt}, {mx}, {mn}) "
                         f"(previous results held)")
    await check_deltas(bus, before, 0, 1, 0, ctx)


@cocotb.test()
async def test_err(dut):
    """ERR：越界配置（完整 64 位判断）的启动被拒绝：ERR=1、不测量、上次结果和 DONE/NOPULSE 保持、NUM_REJECTED+1；
    之后合法启动清 ERR 并正常测量；测量中写非法配置再写 START 不置 ERR（spec §4 A）。"""
    bus = await setup(dut)
    # 1. 复位后配置全 0（N=0 非法）：直接 START 被拒，DONE 仍为 0
    await reject(bus, (0, 0, 0, 0, 0), (0, 0, 0, 0), 0, "ERR: START right after reset (all config 0)")
    # 2. 合法测量清掉 ERR
    A = (10, 3, 5, 0, 22)
    expA = fm.measure(*A)
    W = await bus.write_cfg_start(A)
    await bus.expect(STATUS, BUSY, f"ERR must clear on an accepted START (edge {W}), read at edge {W + 1}")
    await bus.goto(W + A[3] + A[4] + END_MARGIN)
    await check_result(bus, expA, "ERR: legal measurement after a reject")
    # 3. 每种越界配置
    for label, cfg in illegal_cases():
        assert not fm.legal(*cfg), label
        await reject(bus, cfg, expA, 1, f"ERR case {label} ({cfgs(cfg)})")
    # 4. 无完整脉冲（NOPULSE=1、计数非零）之后被拒：NOPULSE 保持 1
    B = (50, 20, 30, 0, 15)
    expB = await run_case(bus, "ERR: nopulse measurement", B)
    assert expB == (1, 0, 0, 1)
    await reject(bus, (50, 20, 30, 50, 15), expB, 1, "ERR after a NOPULSE result (P=N)")
    await reject(bus, (50, 20, 30, 0, 0), expB, 1, "ERR second reject in a row (G=0)")
    # 5. 零间隔：沿 W−1 写的配置决定合法性
    C = (1000, 999, 1, 7, 4321)
    expC = await run_case(bus, "ERR: legal before zero-gap", C)
    before = await counters(bus, "zero gap")
    await bus.write(CFG_G, 0)
    W = await bus.write(START, 1)
    await bus.expect(STATUS, ERR | DONE, f"CFG_G=0 written at edge {W - 1}, START at {W}: must be rejected")
    await check_deltas(bus, before, 0, 1, 0, "zero-gap illegal G")
    before = await counters(bus, "zero gap")
    await bus.write(CFG_G, C[4])
    W = await bus.write(START, 1)
    await bus.expect(STATUS, BUSY, f"CFG_G legal written at edge {W - 1}, START at {W}: must be accepted, ERR cleared")
    await bus.goto(W + C[3] + C[4] + END_MARGIN)
    await check_result(bus, expC, "zero-gap legal G")
    await check_deltas(bus, before, 1, 0, 1, "zero-gap legal G")
    before = await counters(bus, "zero gap N")
    await bus.write(CFG_N, 999)                            # H = 999 >= N
    W = await bus.write(START, 1)
    await bus.expect(STATUS, ERR | DONE, f"CFG_N=999 (H=999>=N) written at edge {W - 1}, START at {W}: must be rejected")
    await check_deltas(bus, before, 0, 1, 0, "zero-gap illegal N")
    # 6. 测量中写非法配置再写 START：忽略（不置 ERR、不计拒绝），本次结果不变；空闲后再 START 才被拒
    D = (1000, 300, 700, 5, 30_000)
    expD = fm.measure(*D)
    ctx = f"busy + illegal config ({cfgs(D)})"
    before = await counters(bus, ctx)
    W = await bus.write_cfg_start(D)
    await bus.write(CFG_N, 1)
    await bus.write(START, 1)
    await bus.expect(STATUS, BUSY, ctx + ": STATUS after illegal config + START during measurement (no ERR)")
    await bus.goto(W + 15_000)
    await bus.write(CFG_G, 0)
    await bus.write(START, 1)
    await bus.expect(STATUS, BUSY, ctx + ": STATUS mid-measurement after G=0 + START")
    await bus.goto(W + D[3] + D[4] + END_MARGIN)
    await check_result(bus, expD, ctx + ": result")
    await check_deltas(bus, before, 1, 0, 1, ctx)
    await reject(bus, (1, D[1], D[2], D[3], 0), expD, 1, ctx + ": START when idle with the illegal config")
    # 7. 拒绝之后合法启动：ERR 清 0，测量正常
    E = (777, 1, 776, 776, 9_999)
    await run_case(bus, "ERR: legal start after rejects", E)


# ------------------------------------------------------------------------------- WAIT（板测等待用，非需求）

@cocotb.test()
async def test_wait_alias(dut):
    """spec §5 的 WAIT 别名：空闲时与普通读同延迟；测量中正好挂 1000 拍；测量在挂起中结束则在 E+L 应答；读回 0。
    并量出完成沿 E 与 W+P+G 的差 C（spec：0..16，与配置无关）。不对应需求，支撑 REPLAY/BOARD 的等待论证。"""
    bus = await setup(dut)
    L = None
    v, R, lat = await bus.read(WAIT0, maxlat=8, ctx="idle WAIT")
    await bus.rd(STATUS, "L")
    L = bus.L
    assert lat == L and v == 0, f"idle WAIT[0] at edge {R}: latency {lat} value {v:#x}, want latency {L} value 0"
    cs = []
    for cfg in ((10, 3, 5, 0, 22), (1000, 300, 700, 999, 5_000), (2, 1, 1, 1, 3_001), (100, 50, 60, 0, 1)):
        N, H, H2, P, G = cfg
        ctx = f"WAIT ({cfgs(cfg)})"
        W = await bus.write_cfg_start(cfg)
        if P + G > 1100:
            v, R, lat = await bus.read(WAIT0 + 5, maxlat=1010, ctx=ctx)
            assert lat == 1000 and v == 0, (f"{ctx}: WAIT read at edge {R} during measurement: answered after "
                                            f"{lat} cycles value {v:#x}, want exactly 1000 and 0")
            await bus.goto(W + P + G - 300)
        v, R, lat = await bus.read(WAIT0 + 32767, maxlat=1010, ctx=ctx)
        E = R + lat - L
        c = E - (W + P + G)
        assert v == 0 and 0 <= c <= 16, (f"{ctx}: WAIT read at edge {R} answered at edge {R + lat} value {v:#x}: "
                                         f"completion edge {E} = W+P+G+{c}, spec 0..16, value 0")
        cs.append(c)
        await check_result(bus, fm.measure(*cfg), ctx)
    assert len(set(cs)) == 1, f"completion offset C differs between configurations: {cs}"
    METRICS["completion_offset_cycles"] = cs[0]
    METRICS["read_latency_cycles"] = L
