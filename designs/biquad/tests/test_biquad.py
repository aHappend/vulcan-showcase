"""biquad 的 cocotb 测试（Verifier）：经 softreg 寄存器总线在端口上测合同的 FILTER、EDGE、CLEAR、IFACE。

依据：合同 v1、spec/architecture.md（寄存器映射 §2、总线时序 §3、行为规则 §4）。
参考模型：tests/biquad_model.py（自带的整数模型，test_filter 先用 spec/streams.json 的 y_sha256 核对它）。

台架的拍：第 t 拍在 clk 的下降沿驱动输入（这一拍的 reg_read/reg_write/reg_addr/reg_wdata/rst_n），
同一时刻 ReadOnly 采样输出（这一拍的 reg_rvalid/reg_rdata）。输入在第 t 拍结束的上升沿被设计采样。
第 t 拍发起的读按 spec §3 应在第 t+2 拍得到 reg_rvalid=1。

逐拍检查器（每个测试一直开着）：
  - 通用（合同）：每次读恰好一个应答、按发起顺序、在 1023 拍内；没有未答的读时 reg_rvalid=0；
    rst_n 为低的拍 reg_rvalid=0，复位时在途的读作废（之后再来的应答算多余应答）。
  - 严格（spec §3，test_iface 全程打开）：第 t 拍 reg_rvalid = (第 t-2 拍发起了读，且 t-2..t 拍 rst_n 都为高)。
空闲拍的 reg_addr/reg_wdata 驱动随机值（不拉高 strobe），设计必须不理会。
"""

import collections
import os
import random
import sys

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import biquad_model as M  # noqa: E402

READS = ["spec/streams.json"]
METRICS = {}

# ------------------------------------------------------------------ 寄存器映射（spec §2）
ID, CTRL, STATUS, SAMPLE, OUT, IN_COUNT, POP_COUNT, DROP_COUNT = 0, 1, 2, 3, 4, 5, 6, 7
B0, B1, B2, A1, A2 = 8, 9, 10, 11, 12
COEF_REGS = (B0, B1, B2, A1, A2)
COEF_NAMES = {B0: "B0", B1: "B1", B2: "B2", A1: "A1", A2: "A2"}
ID_VALUE = 0x4249_5155_4144_0001
STATUS_MASK = 0x7FF | (0x7FF << 16) | (1 << 32) | (1 << 33)
MASK64 = (1 << 64) - 1

R_SPEC = 2            # spec §3：读延迟固定 2 拍
READ_TIMEOUT = 1023   # 合同：每次读在 1023 拍内恰好一个应答
L_MAX = 32            # 合同 IFACE：空闲时写入的采样，输出在 32 拍内可读
BURST_MAX = 8 * 1024 + 32   # 合同 IFACE：连续 1,024 个，最后一个在第一个写入后 8×1024+32 拍内可读
DEPTH = 1024


class BenchError(AssertionError):
    pass


class Rd:
    __slots__ = ("addr", "issue", "cycle", "value", "dropped")

    def __init__(self, addr, issue):
        self.addr, self.issue, self.cycle, self.value, self.dropped = addr, issue, None, None, False


class Bus:
    def __init__(self, dut, strict=False, seed=1):
        self.dut = dut
        self.cyc = 0
        self.pend = collections.deque()
        self.strict = strict
        self.armed = False          # 第一次复位之前不检查 rvalid
        self.rng = random.Random(seed)
        self.lat_min = None
        self.lat_max = None
        self.answered = 0
        self.rst_prev = True

    async def tick(self, kind=None, addr=0, data=0, rst=False):
        """一拍。kind: None（空闲）、'w'、'r'。返回这一拍的拍号 t（读返回 Rd 句柄）。"""
        d = self.dut
        await FallingEdge(d.clk)
        d.rst_n.value = 0 if rst else 1
        d.reg_write.value = 1 if kind == "w" else 0
        d.reg_read.value = 1 if kind == "r" else 0
        if kind is None:
            d.reg_addr.value = self.rng.randrange(0, 16)
            d.reg_wdata.value = self.rng.getrandbits(64)
        else:
            d.reg_addr.value = addr & 0x3FFFF
            d.reg_wdata.value = data & MASK64
        await ReadOnly()
        t = self.cyc
        h = None
        if kind == "r" and not rst:
            h = Rd(addr, t)
            self.pend.append(h)
        rvv = d.reg_rvalid.value
        if not rvv.is_resolvable:
            raise BenchError("cycle %d: reg_rvalid is not 0/1 (%s)" % (t, rvv))
        rv = int(rvv)
        if self.armed:
            if rst:
                if rv:
                    raise BenchError("cycle %d: reg_rvalid=1 while rst_n=0 (spec §3: reg_rvalid is 0 in every "
                                     "cycle rst_n is low)" % t)
                for p in self.pend:
                    p.dropped = True
                self.pend.clear()
            else:
                if self.strict:
                    exp = bool(self.pend) and self.pend[0].issue == t - R_SPEC
                    if rv != int(exp):
                        if exp:
                            raise BenchError("cycle %d: reg_rvalid=0, want 1: the read of reg %#x issued at cycle %d "
                                             "must be answered at cycle %d (spec §3: R=2)"
                                             % (t, self.pend[0].addr, self.pend[0].issue, t))
                        why = ("oldest unanswered read issued at cycle %d" % self.pend[0].issue) if self.pend \
                            else "no unanswered read"
                        raise BenchError("cycle %d: reg_rvalid=1, want 0 (%s; spec §3: rvalid only at t+2 of a read)"
                                         % (t, why))
                if rv:
                    if not self.pend:
                        raise BenchError("cycle %d: reg_rvalid=1 with no unanswered read (an extra answer; reads "
                                         "in flight at a reset must not be answered)" % t)
                    p = self.pend.popleft()
                    rdv = d.reg_rdata.value
                    if not rdv.is_resolvable:
                        raise BenchError("cycle %d: reg_rdata not resolvable (%s) on the answer to the read of reg %#x"
                                         " issued at cycle %d" % (t, rdv, p.addr, p.issue))
                    p.value = int(rdv)
                    p.cycle = t
                    lat = t - p.issue
                    self.answered += 1
                    self.lat_min = lat if self.lat_min is None else min(self.lat_min, lat)
                    self.lat_max = lat if self.lat_max is None else max(self.lat_max, lat)
                if self.pend and t - self.pend[0].issue >= READ_TIMEOUT:
                    p = self.pend[0]
                    raise BenchError("cycle %d: the read of reg %#x issued at cycle %d has no reg_rvalid after %d "
                                     "cycles (contract: one answer within 1023 cycles)" % (t, p.addr, p.issue, t - p.issue))
        self.cyc += 1
        return h if h is not None else t

    async def write(self, addr, data):
        return await self.tick("w", addr, data)

    async def read(self, addr):
        return await self.tick("r", addr)

    async def idle(self, n=1):
        for _ in range(n):
            await self.tick()

    async def drain(self):
        n = 0
        while self.pend:
            await self.tick()
            n += 1
            if n > READ_TIMEOUT + 8:
                raise BenchError("cycle %d: reads still unanswered after %d idle cycles" % (self.cyc, n))

    async def rd(self, addr):
        h = await self.read(addr)
        await self.drain()
        return h.value

    async def reset(self, n=4):
        for _ in range(n):
            await self.tick(rst=True)
        self.armed = True


async def setup(dut, strict=False, seed=1):
    dut.rst_n.value = 1
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    Clock(dut.clk, 10, unit="ns").start()
    bus = Bus(dut, strict=strict, seed=seed)
    await bus.idle(2)          # 复位先不拉低，再拉低几拍后释放
    await bus.reset(5)
    return bus


# ------------------------------------------------------------------ 公用的检查
def parse_status(v, where):
    if v & ~STATUS_MASK & MASK64:
        raise BenchError("%s: STATUS=%#018x has bits outside [10:0],[26:16],[32],[33] set" % (where, v))
    oc = v & 0x7FF
    occ = (v >> 16) & 0x7FF
    ovf = (v >> 32) & 1
    busy = (v >> 33) & 1
    if not (oc <= occ <= DEPTH):
        raise BenchError("%s: STATUS=%#018x: OUT_COUNT=%d OCCUPANCY=%d, want OUT_COUNT <= OCCUPANCY <= 1024"
                         % (where, v, oc, occ))
    if busy != int(occ != oc):
        raise BenchError("%s: STATUS=%#018x: BUSY=%d but OCCUPANCY=%d OUT_COUNT=%d (spec: BUSY = OCCUPANCY != OUT_COUNT)"
                         % (where, v, busy, occ, oc))
    return oc, occ, ovf


async def status(bus, where):
    return parse_status(await bus.rd(STATUS), where)


async def expect_status(bus, where, oc=None, occ=None, ovf=None):
    v = await bus.rd(STATUS)
    g = parse_status(v, where)
    for name, want, got in (("OUT_COUNT", oc, g[0]), ("OCCUPANCY", occ, g[1]), ("OVERFLOW", ovf, g[2])):
        if want is not None and got != want:
            raise BenchError("%s: STATUS=%#018x: %s=%d, want %d" % (where, v, name, got, want))
    return g


async def counters(bus):
    hs = [await bus.read(a) for a in (IN_COUNT, POP_COUNT, DROP_COUNT)]
    await bus.drain()
    return tuple(h.value for h in hs)


def check_out_word(v, where):
    if v != 0 and (v >> 16) != 1:
        raise BenchError("%s: OUT=%#018x is neither 0 (empty) nor {VALID=1 at bit 16, y[15:0]} with bits 63:17 zero"
                         % (where, v))


async def write_coefs(bus, words, garbage=0):
    for a, w in zip(COEF_REGS, words):
        await bus.write(a, (garbage << 16) | (w & 0xFFFF))


async def write_samples(bus, xs, gap=0, rng=None):
    t0 = None
    for x in xs:
        t = await bus.write(SAMPLE, x & 0xFFFF)
        if t0 is None:
            t0 = t
        g = gap if rng is None else rng.randint(0, gap)
        if g:
            await bus.idle(g)
    return t0


async def wait_status(bus, cond, max_cycles, where):
    """每拍读一次 STATUS，直到 cond(oc, occ, ovf) 成立。返回 (成立的那次读的发起拍, 解析值)。"""
    hs = []
    idx = 0
    found = None
    for _ in range(max_cycles):
        hs.append(await bus.read(STATUS))
        while idx < len(hs) and hs[idx].value is not None:
            g = parse_status(hs[idx].value, where)
            if cond(*g):
                found = (hs[idx].issue, g)
                break
            idx += 1
        if found:
            break
    await bus.drain()
    if not found:
        while idx < len(hs):
            g = parse_status(hs[idx].value, where)
            if cond(*g):
                found = (hs[idx].issue, g)
                break
            idx += 1
    if not found:
        last = parse_status(hs[-1].value, where) if hs else None
        raise BenchError("%s: STATUS condition not reached within %d cycles (last OUT_COUNT/OCCUPANCY/OVERFLOW = %s)"
                         % (where, max_cycles, last))
    return found


async def collect_out(bus, need, max_reads, where, hs=None):
    """每拍读 OUT，直到得到 need 个 VALID=1 的字。hs：已经发起的 OUT 读。
    返回 VALID=1 的读句柄列表（按顺序）。多出来的 VALID=1 字（比写入的采样多）报错。"""
    hs = list(hs or [])
    valid = []
    idx = 0

    def scan():
        nonlocal idx
        while idx < len(hs) and hs[idx].value is not None:
            v = hs[idx].value
            check_out_word(v, "%s, OUT read at cycle %d" % (where, hs[idx].issue))
            if v:
                valid.append(hs[idx])
            idx += 1

    scan()
    n = 0
    while len(valid) < need:
        if n >= max_reads:
            break
        hs.append(await bus.read(OUT))
        n += 1
        scan()
    await bus.drain()
    scan()
    if len(valid) < need:
        raise BenchError("%s: got %d valid outputs after %d OUT reads, want %d" % (where, len(valid), n, need))
    if len(valid) > need:
        h = valid[need]
        raise BenchError("%s: extra output %#x at OUT read cycle %d: %d valid outputs, only %d samples accepted"
                         % (where, h.value, h.issue, len(valid), need))
    return valid


async def read_outs(bus, n):
    hs = [await bus.read(OUT) for _ in range(n)]
    await bus.drain()
    return hs


def first_mismatch(tag, got, ys, extra=""):
    for i, (g, y) in enumerate(zip(got, ys)):
        if g != M.out_word(y):
            return ("%s: output %d is %#x, want %#x (y=%d)%s" % (tag, i, g, M.out_word(y), y, extra))
    if len(got) != len(ys):
        return "%s: %d outputs, want %d" % (tag, len(got), len(ys))
    return None


async def run_case(bus, words, xs, gap=0, rng=None, tag="", clear=True):
    """清除 → 写系数 → 写采样 → 等全部算完 → 连续读回。返回 OUT 字列表（每个都检查过格式和 VALID）。"""
    if clear:
        await bus.write(CTRL, 1)
    if words is not None:
        await write_coefs(bus, words)
    n = len(xs)
    await write_samples(bus, xs, gap, rng)
    await wait_status(bus, lambda oc, occ, ovf: oc == n, BURST_MAX + 64, "%s: waiting for %d outputs" % (tag, n))
    hs = await read_outs(bus, n)
    got = []
    for i, h in enumerate(hs):
        check_out_word(h.value, "%s output %d" % (tag, i))
        if h.value == 0:
            raise BenchError("%s: OUT read %d (cycle %d) returned VALID=0 although STATUS.OUT_COUNT was %d"
                             % (tag, i, h.issue, n))
        got.append(h.value)
    return got


# ================================================================== FILTER
@cocotb.test()
async def test_filter(dut):
    """FILTER：spec/streams.json 的 64 条流（4 类 × 4 组 × 4 种输入 × 1,024），每条先清除，逐位比较 65,536 个输出。
    写采样的节奏按流号轮换：每拍连续、隔 1 拍、随机 0..5 拍、与 OUT 读交错。"""
    streams = M.load_streams()
    expected = M.check_streams(streams)        # 组成和 y_sha256 的台架自检
    bus = await setup(dut, seed=0xF1)
    rng = random.Random(0xF117E5)
    c0 = await counters(bus)
    checked = 0
    first_bad = None
    bad = 0
    for i, (s, ys) in enumerate(zip(streams, expected)):
        tag = "stream %d %s" % (i, s["id"])
        await bus.write(CTRL, 1)
        await write_coefs(bus, s["coef_words"])
        xs = s["x"]
        mode = i % 4
        if mode < 3:
            gap = (0, 1, 5)[mode]
            await write_samples(bus, xs, gap, rng if mode == 2 else None)
            await wait_status(bus, lambda oc, occ, ovf: oc == 1024, BURST_MAX + 64,
                              "%s: waiting for 1024 outputs" % tag)
            hs = await read_outs(bus, 1024)
            for k, h in enumerate(hs):
                check_out_word(h.value, "%s output %d" % (tag, k))
            got = [h.value for h in hs]
        else:
            pre = []
            for x in xs:
                await bus.write(SAMPLE, x & 0xFFFF)
                if rng.random() < 0.6:
                    pre.append(await bus.read(OUT))
            valid = await collect_out(bus, 1024, BURST_MAX + 1100, tag, pre)
            got = [h.value for h in valid]
        for k, (g, y) in enumerate(zip(got, ys)):
            if g == M.out_word(y):
                checked += 1
            else:
                bad += 1
                if first_bad is None:
                    first_bad = "%s (coefs %s): output %d is %#x, want %#x (y=%d, x=%d)" % (
                        tag, [hex(w) for w in s["coef_words"]], k, g, M.out_word(y), y, xs[k])
        await expect_status(bus, "%s: after reading 1024 outputs" % tag, oc=0, occ=0, ovf=0)
    c1 = await counters(bus)
    METRICS["samples_checked"] = checked
    dut._log.info("FILTER: %d of 65536 outputs bit-exact; read latency %s..%s cycles"
                  % (checked, bus.lat_min, bus.lat_max))
    assert bad == 0, "FILTER: %d of 65536 outputs differ from the model; first: %s" % (bad, first_bad)
    d = tuple((b - a) & MASK64 for a, b in zip(c0, c1))
    assert d == (65536, 65536, 0), \
        "FILTER: IN_COUNT/POP_COUNT/DROP_COUNT moved by %s over 64 streams, want (65536, 65536, 0)" % (d,)
    assert checked == 65536, "FILTER: %d outputs checked, want 65536" % checked


# ================================================================== EDGE
# 手算常数（合同假设 (1)~(4) 和几条同样由规则手算的例子），在端口上与写死的 OUT 字比较，不经过模型。
# 每项：(说明, 五个系数字, 输入, 期望的 OUT 字)。期望字 = 0x10000 | (y & 0xFFFF)。
HAND = [
    ("(1) b0=0x2000, x=5: acc=40960 -> y=3",
     (0x2000, 0, 0, 0, 0), [5], [0x10003]),
    ("(1) b0=0x2000, x=-5: acc=-40960 -> y=-2 (half rounds up)",
     (0x2000, 0, 0, 0, 0), [-5], [0x1FFFE]),
    ("(2) b0=0x4000, a1=0xE000: 16384,0,0 -> 16384,8192,4096",
     (0x4000, 0, 0, 0xE000, 0), [16384, 0, 0], [0x14000, 0x12000, 0x11000]),
    ("(3) b0=0x7FFF, x=32767: acc=1073676289 -> 65532 -> sat 32767",
     (0x7FFF, 0, 0, 0, 0), [32767], [0x17FFF]),
    ("(4) all coefs 0x8000, x=-32768: acc 2^30, 3*2^30-32768, 5*2^30-65536 -> 32767 every output",
     (0x8000,) * 5, [-32768] * 6, [0x17FFF] * 6),
    # 负侧的同一个例子：acc = -1073709056, -3221159936, -5368610816（|acc| 近 5*2^30）-> 全 -32768
    ("(4-) all coefs 0x8000, x=32767: acc -> about -5*2^30 -> -32768 every output",
     (0x8000,) * 5, [32767] * 6, [0x18000] * 6),
    # 积分器 y = x + y1（a1 = 0xC000 = -1.0）：第二个输出饱和到 32767，第三个用饱和后的 32767 反馈
    ("saturated feedback +: b0=1.0, a1=-1.0: 30000,30000,-30000 -> 30000, 32767, 2767",
     (0x4000, 0, 0, 0xC000, 0), [30000, 30000, -30000], [0x17530, 0x17FFF, 0x10ACF]),
    ("saturated feedback -: b0=1.0, a1=-1.0: -30000,-30000,30000 -> -30000, -32768, -2768",
     (0x4000, 0, 0, 0xC000, 0), [-30000, -30000, 30000], [0x18AD0, 0x18000, 0x1F530]),
    # b0 = 2^-14：acc = x，y = (x + 8192) >> 14
    ("rounding at half both signs: b0=0x0001: x=8192,8191,-8192,-8193,24576,-24576,-24577,24575",
     (0x0001, 0, 0, 0, 0), [8192, 8191, -8192, -8193, 24576, -24576, -24577, 24575],
     [0x10001, 0x10000, 0x10000, 0x1FFFF, 0x10002, 0x1FFFF, 0x1FFFE, 0x10001]),
    ("b0=0x2000: x=1,-1,32767,-32767,-32768,3,-3 -> 1,0,16384,-16383,-16384,2,-1",
     (0x2000, 0, 0, 0, 0), [1, -1, 32767, -32767, -32768, 3, -3],
     [0x10001, 0x10000, 0x14000, 0x1C001, 0x1C000, 0x10002, 0x1FFFF]),
    ("b0=0x7FFF, x=-32768,-32767: negative saturation -> -32768, -32768",
     (0x7FFF, 0, 0, 0, 0), [-32768, -32767], [0x18000, 0x18000]),
    # 饱和阈值正好在边界上：舍入后 (acc + 2^13) >> 14 正好是 32768 / -32769（只差 1 就不用饱和）
    ("saturation threshold +: b0=0x8000, x=-16384: acc=2^29 -> rounded 32768 -> sat 32767",
     (0x8000, 0, 0, 0, 0), [-16384], [0x17FFF]),
    ("saturation threshold +: b0=b1=0x4000, x=16384,16384: 2nd acc=2^29 -> rounded 32768 -> sat 32767",
     (0x4000, 0x4000, 0, 0, 0), [16384, 16384], [0x14000, 0x17FFF]),
    ("saturation threshold -: b0=0x7FFF, x=-16385: acc=-536887295 -> rounded -32769 -> sat -32768",
     (0x7FFF, 0, 0, 0, 0), [-16385], [0x18000]),
    ("saturation threshold: rounded 32767 and -32768 exactly need no saturation: b0=0x4000, x=32767,-32768",
     (0x4000, 0, 0, 0, 0), [32767, -32768], [0x17FFF, 0x18000]),
    ("saturation threshold -: b0=b1=0x8000, x=8192,8192: 2nd acc=-2^29 -> rounded -32768 exactly",
     (0x8000, 0x8000, 0, 0, 0), [8192, 8192], [0x1C000, 0x18000]),
]


def edge_cases(rng):
    """边界用例（对照模型）：(说明, 系数字, 输入, 写采样的间隔)。"""
    cases = []
    ends = (-32768, 32767)
    # 系数全取端点 {0x8000, 0x7FFF} 的 32 种组合 × 输入取端点 {-32768, 32767}
    for m in range(32):
        words = tuple(0x8000 if (m >> k) & 1 else 0x7FFF for k in range(5))
        xs = [rng.choice(ends) for _ in range(20)]
        cases.append(("endpoint coefs %s" % [hex(w) for w in words], words, xs, m % 3))
    # 端点系数与 0 混合，常数端点输入（持续饱和）、交替端点输入
    for words in [(0x7FFF,) * 5, (0x8000,) * 5, (0x7FFF, 0x7FFF, 0x7FFF, 0x8000, 0x8000),
                  (0x8000, 0x8000, 0x8000, 0x7FFF, 0x7FFF), (0x7FFF, 0, 0x8000, 0, 0x7FFF),
                  (0, 0, 0, 0x8000, 0), (0x4000, 0, 0, 0x8000, 0x7FFF)]:
        for xs in ([32767] * 16, [-32768] * 16, [(-32768, 32767)[n & 1] for n in range(16)],
                   [32767] + [0] * 15):
            cases.append(("coefs %s, x %d..%d" % ([hex(w) for w in words], xs[0], xs[1]), words, xs, 0))
    # 任意随机 Q2.14 系数（16 位全范围：含不稳定、振荡、持续饱和）× 随机输入
    for k in range(48):
        words = tuple(rng.getrandbits(16) for _ in range(5))
        kind = k % 4
        if kind == 0:
            xs = [rng.randint(-32768, 32767) for _ in range(96)]
        elif kind == 1:
            xs = [rng.choice((-32768, 32767, rng.randint(-32768, 32767))) for _ in range(96)]
        elif kind == 2:
            xs = [rng.randint(-300, 300) for _ in range(96)]
        else:
            xs = [rng.randint(-32768, 32767)] + [0] * 95
        cases.append(("random coefs %s, input class %d" % ([hex(w) for w in words], kind), words, xs, k % 4))
    # 舍入正好一半：b0 = 0.5 配奇数输入（acc = x·2^13），b0 = 2^-14 配 ±(2k+1)·2^13，正负两侧
    cases.append(("half rounding b0=0x2000, odd x", (0x2000, 0, 0, 0, 0),
                  [rng.randrange(-32767, 32767, 2) for _ in range(40)], 0))
    cases.append(("half rounding b0=0x0001", (0x0001, 0, 0, 0, 0),
                  [8192, -8192, 24576, -24576, 8191, -8193, 8193, -8191, 24575, -24577, 0, -1, 1, 32767, -32768], 0))
    # 极点靠近单位圆、会振荡的系数（a2 接近 1，|a1| 接近 2）与随机输入
    for words in [(0x4000, 0, 0, 0x8001, 0x3FFF), (0x2000, 0x2000, 0x2000, 0x7FFF, 0x3FFF),
                  (0x4000, 0, 0, 0x0000, 0x4000), (0x4000, 0, 0, 0x8000, 0x4000)]:
        xs = [rng.randint(-32768, 32767) for _ in range(8)] + [0] * 56
        cases.append(("near-unit-circle coefs %s" % [hex(w) for w in words], words, xs, 1))
    return cases


@cocotb.test()
async def test_edge(dut):
    """EDGE：手算常数（写死）+ 端点系数/采样、约 ±5×2^30 的累加、正负饱和与饱和后反馈、正负一半舍入、
    任意随机 Q2.14 系数（含不稳定/振荡/持续饱和）× 随机输入，与模型逐位比较。"""
    bus = await setup(dut, seed=0xED)
    rng = random.Random(0xED6E)
    # 台架自检：模型复现手算常数（模型错了是台架的错，不是设计的）
    for name, words, xs, want in HAND:
        ys = M.run([M.s16(w) for w in words], xs)
        assert [M.out_word(y) for y in ys] == want, "bench: model does not reproduce hand example %s" % name
    # 1) 手算常数，在端口上直接比较
    for name, words, xs, want in HAND:
        got = await run_case(bus, words, xs, tag="EDGE hand %s" % name)
        for i, (g, w) in enumerate(zip(got, want)):
            assert g == w, "EDGE hand example %s: output %d (x=%d) is %#x, want %#x" % (name, i, xs[i], g, w)
    # 2) 边界用例，对照模型；台架同时统计模型里各类端点有没有碰到
    cov = collections.Counter()
    cases = edge_cases(rng)
    for name, words, xs, gap in [(h[0], h[1], h[2], None) for h in HAND] + cases:
        coefs = [M.s16(w) for w in words]
        trace = M.run_acc(coefs, xs)
        ys = [y for _, y in trace]
        prev_sat = False
        for acc, y in trace:
            if acc > 2 ** 32:
                cov["acc > 2^32 (needs 34 bits)"] += 1
            if acc < -2 ** 32:
                cov["acc < -2^32 (needs 34 bits)"] += 1
            if acc >= 5 * 2 ** 30 - 65536:
                cov["acc >= 5*2^30-65536"] += 1
            if acc <= -5 * 2 ** 30 + 98304:
                cov["acc <= -5*2^30+98304"] += 1
            if (acc + 8192) % 16384 == 0:
                cov["half, acc>0" if acc > 0 else "half, acc<0"] += 1
            if y == 32767 and (acc + 8192) >> 14 > 32767:
                cov["positive saturation"] += 1
            if y == -32768 and (acc + 8192) >> 14 < -32768:
                cov["negative saturation"] += 1
            if prev_sat and (coefs[3] or coefs[4]):
                cov["saturated y fed back"] += 1
            prev_sat = (acc + 8192) >> 14 not in range(-32768, 32768)
        if gap is None:          # 手算用例：上面已在端口上和常数比较过，这里只计覆盖
            continue
        got = await run_case(bus, words, xs, gap=gap, tag="EDGE %s" % name)
        msg = first_mismatch("EDGE %s" % name, got, ys, " x=%s" % xs[:24])
        assert msg is None, msg
    for need in ("acc > 2^32 (needs 34 bits)", "acc < -2^32 (needs 34 bits)", "acc >= 5*2^30-65536",
                 "acc <= -5*2^30+98304", "half, acc>0", "half, acc<0", "positive saturation",
                 "negative saturation", "saturated y fed back"):
        assert cov[need] > 0, "bench: edge stimulus never reached '%s'" % need
    dut._log.info("EDGE: %d hand examples, %d model cases; corner hits %s" % (len(HAND), len(cases), dict(cov)))


# ================================================================== CLEAR
CLEAR_COEFS = (15002, 41725, 15002, 41725, 13620)   # notch0：五个系数都不为 0，极点半径 0.91（记忆长）


@cocotb.test()
async def test_clear(dut):
    """CLEAR：清除后状态清零、缓冲清空、此前写入的采样（排队/计算中/已算完）作废、系数保持、OVERFLOW 清掉；
    清除后的流与复位后的流逐位相同：流中途清除、紧跟采样写入（零间隔）的清除、计算中清除、满缓冲清除。"""
    bus = await setup(dut, seed=0xC1)
    rng = random.Random(0xC1EA)
    C = CLEAR_COEFS
    coefs = [M.s16(w) for w in C]
    S = [rng.randint(-20000, 20000) for _ in range(64)]
    want = M.run(coefs, S)

    async def coefs_unchanged(where):
        hs = [await bus.read(a) for a in COEF_REGS]
        await bus.drain()
        for a, h, w in zip(COEF_REGS, hs, C):
            assert h.value == w, "%s: %s reads %#x after the clear, want %#x (clear keeps coefficients)" % (
                where, COEF_NAMES[a], h.value, w)

    async def stream_after_clear(tag):
        valid = await collect_out(bus, len(S), BURST_MAX, tag)
        got = [h.value for h in valid]
        msg = first_mismatch(tag, got, want)
        assert msg is None, msg
        return got

    async def after_clear_checks(tag):
        # 第 c+1 拍：OUT 读到 0，STATUS 的 OUT_COUNT=OCCUPANCY=0、OVERFLOW=0（读发起后再看结果）
        h_out = await bus.read(OUT)
        h_st = await bus.read(STATUS)
        await bus.drain()
        assert h_out.value == 0, "%s: OUT read in the cycle after the clear returned %#x, want 0 (buffer emptied)" % (
            tag, h_out.value)
        g = parse_status(h_st.value, tag)
        assert g == (0, 0, 0), "%s: STATUS after the clear has OUT_COUNT/OCCUPANCY/OVERFLOW %s, want (0, 0, 0)" % (
            tag, g)

    # 0) 复位后：写系数、写 S，得到“复位后”的输出（设计上测到的）
    await write_coefs(bus, C)
    await write_samples(bus, S)
    valid = await collect_out(bus, len(S), BURST_MAX, "CLEAR after reset")
    r_reset = [h.value for h in valid]
    msg = first_mismatch("CLEAR after reset (no clear)", r_reset, want)
    assert msg is None, msg
    c_start = await counters(bus)

    # 1) 流中途清除：前缀 50 个已算完，读走 20 个（其值核对），再清除；不重写系数，接着写 S
    P = [rng.randint(-32768, 32767) for _ in range(50)]
    await write_samples(bus, P)
    await wait_status(bus, lambda oc, occ, ovf: oc == 50, BURST_MAX, "CLEAR case 1: prefix outputs")
    hs = await read_outs(bus, 20)
    msg = first_mismatch("CLEAR case 1: prefix (state continues from S)", [h.value for h in hs],
                         M.run(coefs, S + P)[64:84])
    assert msg is None, msg
    await bus.write(CTRL, 1)
    await after_clear_checks("CLEAR case 1 (mid-stream, 30 outputs waiting)")
    await coefs_unchanged("CLEAR case 1")
    await write_samples(bus, S)
    got1 = await stream_after_clear("CLEAR case 1: stream after mid-stream clear")
    assert got1 == r_reset, "CLEAR case 1: outputs after the clear differ from those after reset"

    # 2) 零间隔：前缀每拍连续写，最后一个在第 c-1 拍，第 c 拍清除，第 c+1 拍起每拍写 S
    P2 = [rng.randint(-32768, 32767) for _ in range(30)]
    await write_samples(bus, P2)
    await bus.write(CTRL, 1)
    await write_samples(bus, S)
    got2 = await stream_after_clear("CLEAR case 2: sample at c-1, clear at c, stream from c+1")
    assert got2 == r_reset, "CLEAR case 2: outputs differ from those after reset"
    await expect_status(bus, "CLEAR case 2: after the stream", oc=0, occ=0, ovf=0)

    # 3) 计算中清除：8 个采样每拍连续写，下一拍清除；之后 40 拍每拍读 STATUS，都必须是 0（旧采样算完也不得进缓冲）
    P3 = [rng.randint(-32768, 32767) for _ in range(8)]
    await write_samples(bus, P3)
    await bus.write(CTRL, 1)
    hs = [await bus.read(STATUS) for _ in range(40)]
    hs.append(await bus.read(OUT))
    await bus.drain()
    for h in hs[:-1]:
        g = parse_status(h.value, "CLEAR case 3")
        assert g == (0, 0, 0), ("CLEAR case 3: STATUS read at cycle %d (%d cycles after the clear) shows "
                                "OUT_COUNT/OCCUPANCY/OVERFLOW %s, want (0, 0, 0): samples written before the clear "
                                "must not reach the buffer" % (h.issue, h.issue - hs[0].issue + 1, g))
    assert hs[-1].value == 0, "CLEAR case 3: OUT returned %#x 41 cycles after the clear, want 0" % hs[-1].value
    await write_samples(bus, S, 1)
    got3 = await stream_after_clear("CLEAR case 3: stream after clearing a busy pipeline")
    assert got3 == r_reset, "CLEAR case 3: outputs differ from those after reset"

    # 4) 满缓冲 + 溢出时清除：写 1,030 个（6 个被丢弃），OVERFLOW=1；清除后 OVERFLOW=0，缓冲空；接着写 S
    P4 = [rng.randint(-32768, 32767) for _ in range(1030)]
    d0 = await counters(bus)
    await write_samples(bus, P4)
    await expect_status(bus, "CLEAR case 4: after 1030 writes", occ=1024, ovf=1)
    await wait_status(bus, lambda oc, occ, ovf: oc == 1024, BURST_MAX, "CLEAR case 4: buffer full of outputs")
    await bus.write(CTRL, 1)
    await after_clear_checks("CLEAR case 4 (full buffer, overflow set)")
    await coefs_unchanged("CLEAR case 4")
    await write_samples(bus, S)
    got4 = await stream_after_clear("CLEAR case 4: stream after clearing a full buffer")
    assert got4 == r_reset, "CLEAR case 4: outputs differ from those after reset"
    d1 = await counters(bus)
    dd = tuple((b - a) & MASK64 for a, b in zip(d0, d1))
    assert dd == (1024 + 64, 64, 6), ("CLEAR case 4: IN/POP/DROP_COUNT moved by %s, want (1088, 64, 6): the clear "
                                      "keeps the counters" % (dd,))

    # 5) CTRL 写 wdata[0]=0（其余位全 1）：不清除；输出、状态继续
    P5 = [rng.randint(-20000, 20000) for _ in range(10)]
    await write_samples(bus, P5)
    await wait_status(bus, lambda oc, occ, ovf: oc == 10, BURST_MAX, "CLEAR case 5")
    await bus.write(CTRL, 0xFFFF_FFFF_FFFF_FFFE)
    await expect_status(bus, "CLEAR case 5: after CTRL write with bit 0 = 0", oc=10, occ=10)
    await write_samples(bus, S)
    valid = await collect_out(bus, 10 + len(S), BURST_MAX, "CLEAR case 5")
    msg = first_mismatch("CLEAR case 5: CTRL write with bit0=0 must not clear (state continues)",
                         [h.value for h in valid], M.run(coefs, S + P5 + S)[64:])
    assert msg is None, msg

    # 6) 清除后换系数：系数从清除后的写入生效；再与“复位后同样系数”的输出比较
    C2 = (2759, 5518, 2759, 56795, 3393)
    S2 = [rng.randint(-32768, 32767) for _ in range(200)]
    await write_samples(bus, [rng.randint(-32768, 32767) for _ in range(17)])
    await bus.write(CTRL, 1)
    await write_coefs(bus, C2)
    await write_samples(bus, S2, 3, rng)
    valid = await collect_out(bus, len(S2), BURST_MAX, "CLEAR case 6")
    got6 = [h.value for h in valid]
    want6 = M.run([M.s16(w) for w in C2], S2)
    msg = first_mismatch("CLEAR case 6: new coefficients after clear", got6, want6)
    assert msg is None, msg
    c_end = await counters(bus)
    # POP_COUNT 只计 VALID 的 OUT 读；IN_COUNT 含被清除作废的采样
    dpop = (c_end[1] - c_start[1]) & MASK64
    din = (c_end[0] - c_start[0]) & MASK64
    want_in = 50 + 64 + 30 + 64 + 8 + 64 + 1024 + 64 + 10 + 64 + 17 + 200
    want_pop = 20 + 64 + 64 + 64 + 64 + 74 + 200
    assert (din, dpop) == (want_in, want_pop), ("CLEAR: IN_COUNT moved by %d (want %d, cleared samples included), "
                                                "POP_COUNT by %d (want %d)" % (din, want_in, dpop, want_pop))
    # 复位后同样系数 C2 的同样流：复位路径与清除路径逐位相同
    await bus.reset(3)
    await write_coefs(bus, C2)
    await write_samples(bus, S2, 3, random.Random(1))
    valid = await collect_out(bus, len(S2), BURST_MAX, "CLEAR case 6 after reset")
    got6r = [h.value for h in valid]
    for i, (a, b) in enumerate(zip(got6, got6r)):
        assert a == b, "CLEAR case 6: output %d after clear %#x differs from after reset %#x" % (i, a, b)


# ================================================================== IFACE
@cocotb.test()
async def test_iface(dut):
    """IFACE：寄存器映射（复位值、ID、全译码、只读/只写寄存器）、系数读回、系数生效边界（零间隔）、
    连续 1,024 个的吞吐上限、空闲延迟上限、按序弹出、空读不弹出、满后丢弃与粘滞溢出、读应答（严格 R=2，
    复位时在途的读）。"""
    bus = await setup(dut, strict=True, seed=0x1F)
    rng = random.Random(0x1FACE)

    async def rd_many(addrs):
        hs = [await bus.read(a) for a in addrs]
        await bus.drain()
        return [h.value for h in hs]

    # --- 复位值和 ID
    vals = await rd_many([ID, CTRL, STATUS, SAMPLE, OUT, IN_COUNT, POP_COUNT, DROP_COUNT] + list(COEF_REGS))
    names = ["ID", "CTRL", "STATUS", "SAMPLE", "OUT", "IN_COUNT", "POP_COUNT", "DROP_COUNT", "B0", "B1", "B2", "A1",
             "A2"]
    wants = [ID_VALUE] + [0] * 12
    for n, v, w in zip(names, vals, wants):
        assert v == w, "IFACE after reset: %s reads %#x, want %#x" % (n, v, w)

    # --- 系数写与读回：低 16 位，零扩展；高位的垃圾忽略；写后下一拍的读看到新值
    for a in COEF_REGS:
        for v in (0x8000, 0x7FFF, 0xFFFF, 0x0001, 0x5A5A, rng.getrandbits(16)):
            await bus.write(a, (rng.getrandbits(48) << 16) | v)
            got = await bus.rd(a)
            assert got == v, "IFACE coef readback: %s written %#06x (with high garbage) reads %#x, want %#x" % (
                COEF_NAMES[a], v, got, v)
    distinct = [0x1111, 0x2222, 0x8333, 0xC444, 0x7555]
    for a, v in zip(COEF_REGS, distinct):
        await bus.write(a, 0xFFFF_FFFF_FFFF_0000 | v)
    vals = await rd_many(list(COEF_REGS) * 2)
    assert vals == distinct * 2, "IFACE: B0..A2 read %s, want %s" % ([hex(v) for v in vals], [hex(v) for v in distinct])
    # 全译码：别名下标读 0，写别名不改系数，写只读寄存器无作用
    aliases = [0x10008, 0x20008, 0x18, 0x28, 0x3FFFF, 0x1FF00, 13, 14, 15, 16, 0x10000, 0x20002]
    vals = await rd_many(aliases)
    for a, v in zip(aliases, vals):
        assert v == 0, "IFACE: unmapped register %#x reads %#x, want 0 (18-bit full decode)" % (a, v)
    for a in (0x10008, 0x20009, 0x1000A, 0x2000B, 0x3000C, ID, STATUS, IN_COUNT, POP_COUNT, DROP_COUNT, OUT):
        await bus.write(a, 0xABCD)
    vals = await rd_many(list(COEF_REGS) + [ID, STATUS, IN_COUNT, POP_COUNT, DROP_COUNT, OUT])
    assert vals[:5] == distinct, "IFACE: writes to aliases/read-only registers changed the coefficients: %s" % (
        [hex(v) for v in vals[:5]])
    assert vals[5:] == [ID_VALUE, 0, 0, 0, 0, 0], ("IFACE: writes to ID/STATUS/counters/OUT/aliases had an effect: "
                                                   "ID,STATUS,IN,POP,DROP,OUT = %s" % [hex(v) for v in vals[5:]])
    # SAMPLE 的别名（0x20003、0x10003）不是采样；CTRL 的别名不是清除
    await write_coefs(bus, (0x4000, 0, 0, 0, 0))
    await bus.write(0x20003, 0x1234)
    await bus.write(0x10003, 0x1234)
    await bus.write(SAMPLE, 0x0123)
    await wait_status(bus, lambda oc, occ, ovf: oc == 1, 100, "IFACE alias: one sample")
    await bus.write(0x10001, 1)
    await bus.write(0x20001, 1)
    vals = await rd_many([STATUS, IN_COUNT, OUT, OUT])
    assert parse_status(vals[0], "IFACE alias")[:2] == (1, 1) and vals[1] == 1, \
        ("IFACE: writes to SAMPLE/CTRL aliases had an effect: STATUS=%#x IN_COUNT=%d, want OUT_COUNT=1, "
         "IN_COUNT=1" % (vals[0], vals[1]))
    assert vals[2:] == [0x10123, 0], "IFACE: OUT reads %s, want [0x10123, 0] (b0=1.0, x=0x123)" % (
        [hex(v) for v in vals[2:]])
    # CTRL、SAMPLE 读回 0
    vals = await rd_many([CTRL, SAMPLE])
    assert vals == [0, 0], "IFACE: CTRL/SAMPLE read %s, want 0" % vals

    # --- 系数生效边界：每个采样用它写入那一拍之前的系数（零间隔交错），对照快照模型
    async def snap_run(ops, gap_fn, tag):
        cur = [0] * 5
        for a, v in zip(COEF_REGS, cur):
            await bus.write(a, v)
        await bus.write(CTRL, 1)
        items = []
        for op in ops:
            if op[0] == "c":
                await bus.write(op[1], op[2])
                cur[COEF_REGS.index(op[1])] = M.s16(op[2])
            else:
                await bus.write(SAMPLE, op[1] & 0xFFFF)
                items.append((tuple(cur), op[1]))
            g = gap_fn()
            if g:
                await bus.idle(g)
        valid = await collect_out(bus, len(items), BURST_MAX + 200, tag)
        ys = M.run_snap(items)
        msg = first_mismatch(tag, [h.value for h in valid], ys)
        assert msg is None, msg + " (each sample uses the coefficients written before its cycle)"

    ops = [("c", B0, 0x4000), ("c", A1, 0xC000)]
    ops += [("s", 1000), ("c", B0, 0x2000), ("s", 1000), ("c", B1, 0x1000), ("s", 1000), ("c", B2, 0x0800),
            ("s", -2000), ("c", A1, 0x2000), ("s", 3000), ("c", A2, 0x1000), ("s", 500), ("s", -500)]
    # 写 8 个采样后立即换五个系数：在流水线里的 8 个仍用旧系数
    ops += [("s", rng.randint(-9000, 9000)) for _ in range(8)]
    ops += [("c", a, rng.getrandbits(16)) for a in COEF_REGS]
    ops += [("s", rng.randint(-9000, 9000)) for _ in range(8)]
    await snap_run(ops, lambda: 0, "IFACE coef boundary (zero gap)")
    ops = []
    for _ in range(300):
        if rng.random() < 0.3:
            ops.append(("c", rng.choice(COEF_REGS), rng.getrandbits(16)))
        else:
            ops.append(("s", rng.randint(-32768, 32767)))
    await snap_run(ops, lambda: 0, "IFACE coef/sample random interleave, zero gap")
    await snap_run(ops, lambda: rng.randint(0, 6), "IFACE coef/sample random interleave, random gaps")

    # --- 连续每拍写 1,024 个：不丢不乱序；最后一个在第一个写入后 8×1024+32 拍内可读
    coefs_t = (5921, 11842, 5921, 62984, 9852)
    X = [rng.randint(-32768, 32767) for _ in range(1024)]
    ys = M.run([M.s16(w) for w in coefs_t], X)
    await bus.write(CTRL, 1)
    await write_coefs(bus, coefs_t)
    c0 = await counters(bus)
    w0 = await write_samples(bus, X)
    g = await expect_status(bus, "IFACE burst: right after the 1024th write", occ=1024, ovf=0)
    t_full, _ = await wait_status(bus, lambda oc, occ, ovf: oc == 1024, BURST_MAX + 64, "IFACE burst (STATUS)")
    burst_status = t_full - w0
    assert burst_status <= BURST_MAX, ("IFACE burst: STATUS.OUT_COUNT reached 1024 at cycle %d, %d cycles after the "
                                       "first write at %d, want <= %d" % (t_full, burst_status, w0, BURST_MAX))
    hs = await read_outs(bus, 1024)
    msg = first_mismatch("IFACE burst of 1024 (lost or reordered?)", [h.value for h in hs], ys)
    assert msg is None, msg
    c1 = await counters(bus)
    dd = tuple((b - a) & MASK64 for a, b in zip(c0, c1))
    assert dd == (1024, 1024, 0), "IFACE burst: IN/POP/DROP_COUNT moved by %s, want (1024, 1024, 0)" % (dd,)
    # 同样的连续写，之后每拍读 OUT：第 1024 个 VALID 的读所在拍 - 第一个写入拍 <= 8×1024+32
    await bus.write(CTRL, 1)
    w0 = await write_samples(bus, X)
    valid = await collect_out(bus, 1024, BURST_MAX + 64, "IFACE burst (OUT reads every cycle)")
    burst_out = valid[-1].issue - w0
    msg = first_mismatch("IFACE burst of 1024, read every cycle", [h.value for h in valid], ys)
    assert msg is None, msg
    assert burst_out <= BURST_MAX, ("IFACE burst: the 1024th output was read at cycle %d, %d cycles after the first "
                                    "write at %d, want <= %d" % (valid[-1].issue, burst_out, w0, BURST_MAX))
    METRICS["burst_1024_cycles"] = max(burst_status, burst_out)

    # --- 空闲时写入：输出在 32 拍内可读；之前的 OUT 读都是 0（不弹出），之后也是 0；STATUS 与 OUT 同一拍计入
    lats = []
    for k, (words, x) in enumerate([((0x4000, 0, 0, 0, 0), 1), ((0x7FFF,) * 5, 32767), ((0x8000,) * 5, -32768),
                                    (coefs_t, -12345), ((0x2000, 0, 0, 0, 0), -5)]):
        await bus.write(CTRL, 1)
        await write_coefs(bus, words)
        await bus.idle(40)
        p0 = (await counters(bus))[1]
        w = await bus.write(SAMPLE, x & 0xFFFF)
        hs = [await bus.read(OUT) for _ in range(L_MAX + 8)]
        await bus.drain()
        y = M.run([M.s16(c) for c in words], [x])[0]
        vi = [i for i, h in enumerate(hs) if h.value != 0]
        assert len(vi) == 1, ("IFACE idle latency case %d: %d OUT reads of the %d after the write returned a value, "
                              "want exactly 1: %s" % (k, len(vi), len(hs), [(h.issue - w, hex(h.value)) for h in hs
                                                                            if h.value]))
        h = hs[vi[0]]
        L = h.issue - w
        assert h.value == M.out_word(y), "IFACE idle latency case %d: OUT %#x, want %#x" % (k, h.value, M.out_word(y))
        assert L <= L_MAX, ("IFACE idle latency case %d: sample written at cycle %d first readable at cycle %d "
                            "(%d cycles), want <= %d" % (k, w, h.issue, L, L_MAX))
        p1 = (await counters(bus))[1]
        assert (p1 - p0) & MASK64 == 1, ("IFACE: POP_COUNT moved by %d over %d OUT reads of which 1 was valid, want 1 "
                                         "(an empty read must not pop)" % ((p1 - p0) & MASK64, len(hs)))
        # STATUS 版本：同一采样再来一次，每拍读 STATUS
        await bus.write(CTRL, 1)
        await bus.idle(40)
        w = await bus.write(SAMPLE, x & 0xFFFF)
        t1, _ = await wait_status(bus, lambda oc, occ, ovf: oc == 1, L_MAX + 8, "IFACE idle latency (STATUS)")
        Ls = t1 - w
        assert Ls == L, ("IFACE idle latency case %d: STATUS.OUT_COUNT counts the output %d cycles after the write, "
                         "OUT returns it after %d (spec §4.3: the same cycle)" % (k, Ls, L))
        lats.append(L)
    METRICS["idle_latency_cycles"] = max(lats)
    dut._log.info("IFACE idle latency per case %s; burst of 1024: %d (STATUS) / %d (OUT) cycles"
                  % (lats, burst_status, burst_out))

    # --- 按序读出、每读弹出一个；空读读到 0 且不弹出
    await bus.write(CTRL, 1)
    await write_coefs(bus, (0x4000, 0, 0, 0, 0))
    X10 = [rng.randint(-32768, 32767) for _ in range(10)]
    vals = await rd_many([OUT, OUT, STATUS])
    assert vals[:2] == [0, 0] and parse_status(vals[2], "IFACE empty")[:2] == (0, 0), \
        "IFACE: empty buffer: OUT reads %s, STATUS %#x, want 0, 0 and counts 0" % (vals[:2], vals[2])
    await write_samples(bus, X10, 2)
    await wait_status(bus, lambda oc, occ, ovf: oc == 10, 200, "IFACE order: 10 outputs")
    p0 = (await counters(bus))[1]
    for i, x in enumerate(X10):
        v = await bus.rd(OUT)
        assert v == M.out_word(x), "IFACE order: OUT read %d returned %#x, want %#x (x=%d, b0=1.0)" % (
            i, v, M.out_word(x), x)
        g = await status(bus, "IFACE order")
        assert g[:2] == (9 - i, 9 - i), "IFACE order: after %d pops STATUS counts %s, want %d" % (i + 1, g[:2], 9 - i)
        await bus.idle(rng.randint(0, 3))
    vals = await rd_many([OUT, OUT, OUT, POP_COUNT])
    assert vals[:3] == [0, 0, 0], "IFACE: OUT after the last output returned %s, want 0" % [hex(v) for v in vals[:3]]
    assert (vals[3] - p0) & MASK64 == 10, "IFACE: POP_COUNT moved by %d over 10 valid + 3 empty reads, want 10" % (
        (vals[3] - p0) & MASK64)

    # --- 缓冲满：第 t-1 拍弹出，第 t 拍的采样被接受；再写丢弃，OVERFLOW 粘滞；丢弃的采样不改动状态；清除清掉它
    coefs_o = (8627, 48281, 8627, 53861, 6451)
    co = [M.s16(w) for w in coefs_o]
    await bus.write(CTRL, 1)
    await write_coefs(bus, coefs_o)
    c0 = await counters(bus)
    XF = [rng.randint(-32768, 32767) for _ in range(1024)]
    await write_samples(bus, XF)
    await wait_status(bus, lambda oc, occ, ovf: oc == 1024, BURST_MAX + 64, "IFACE full: 1024 outputs")
    g = await expect_status(bus, "IFACE full: 1024 accepted, none dropped", oc=1024, occ=1024, ovf=0)
    xa, xb = 23456, -31000
    h_pop = await bus.read(OUT)             # 第 t-1 拍弹出
    await bus.write(SAMPLE, xa & 0xFFFF)    # 第 t 拍：名额已释放，接受
    h_st1 = await bus.read(STATUS)          # 第 t+1 拍
    await bus.write(SAMPLE, xb & 0xFFFF)    # 第 t+2 拍：满，丢弃
    h_st2 = await bus.read(STATUS)          # 第 t+3 拍：OVERFLOW 可见
    await bus.drain()
    yall = M.run(co, XF + [xa])
    assert h_pop.value == M.out_word(yall[0]), "IFACE full: first OUT %#x, want %#x" % (h_pop.value,
                                                                                         M.out_word(yall[0]))
    g1 = parse_status(h_st1.value, "IFACE full")
    assert g1[1:] == (1024, 0), ("IFACE full: after a pop at t-1 and a sample write at t, STATUS shows OCCUPANCY=%d "
                                 "OVERFLOW=%d, want 1024, 0 (the pop frees a slot for cycle t)" % (g1[1], g1[2]))
    g2 = parse_status(h_st2.value, "IFACE full")
    assert g2[1:] == (1024, 1), ("IFACE full: the write into a full buffer at t+2: STATUS at t+3 shows OCCUPANCY=%d "
                                 "OVERFLOW=%d, want 1024, 1" % (g2[1], g2[2]))
    junk = [rng.choice((32767, -32768)) for _ in range(5)]
    await write_samples(bus, junk)          # 5 个也被丢弃（大值：若进了状态，后面的输出会变）
    c1 = await counters(bus)
    dd = tuple((b - a) & MASK64 for a, b in zip(c0, c1))
    assert dd == (1025, 1, 6), "IFACE full: IN/POP/DROP_COUNT moved by %s, want (1025, 1, 6)" % (dd,)
    valid = await collect_out(bus, 1024, BURST_MAX + 64, "IFACE full: draining")
    msg = first_mismatch("IFACE full: outputs after drops (dropped samples must not enter)",
                         [h.value for h in valid], yall[1:])
    assert msg is None, msg
    await expect_status(bus, "IFACE full: drained, OVERFLOW sticky", oc=0, occ=0, ovf=1)
    tail = [rng.randint(-32768, 32767) for _ in range(20)]
    await write_samples(bus, tail, 1)
    valid = await collect_out(bus, 20, 2000, "IFACE full: tail after drops")
    msg = first_mismatch("IFACE full: state after dropped samples (dropped samples must not change the state)",
                         [h.value for h in valid], M.run(co, XF + [xa] + tail)[1025:])
    assert msg is None, msg
    await expect_status(bus, "IFACE full: OVERFLOW still sticky after accepted samples", oc=0, occ=0, ovf=1)
    await bus.write(CTRL, 1)
    await expect_status(bus, "IFACE full: OVERFLOW after a clear", oc=0, occ=0, ovf=0)
    c2 = await counters(bus)
    assert c2[2] == c1[2], "IFACE: DROP_COUNT changed by the clear (%d -> %d), want unchanged" % (c1[2], c2[2])

    # --- 读应答：每拍连续发起的读，各在第 t+2 拍恰好一次应答（严格检查器），值正确
    for a, v in zip(COEF_REGS, distinct):
        await bus.write(a, v)
    seq = [rng.choice([ID] + list(COEF_REGS) + [CTRL, SAMPLE, 0x100]) for _ in range(64)]
    want = {ID: ID_VALUE, CTRL: 0, SAMPLE: 0, 0x100: 0}
    want.update(dict(zip(COEF_REGS, distinct)))
    hs = []
    for a in seq:
        hs.append(await bus.read(a))
        if rng.random() < 0.3:
            await bus.idle(rng.randint(1, 3))
    await bus.drain()
    for h in hs:
        assert h.value == want[h.addr], "IFACE back-to-back reads: reg %#x at cycle %d read %#x, want %#x" % (
            h.addr, h.issue, h.value, want[h.addr])
        assert h.cycle - h.issue == R_SPEC, "IFACE: read at cycle %d answered at %d" % (h.issue, h.cycle)

    # --- 复位时有读在途：读后第 1 拍、第 2 拍进入复位；复位期间 rvalid=0、在途的读不应答；
    #     复位期间的读写被忽略；复位清零系数、缓冲、OVERFLOW、计数器
    for lead in (0, 1):
        # lead=0：B0 的读在第 t 拍，第 t+1 拍复位（两次读都没应答）；lead=1：第 t+2 拍复位（B0 的应答落在复位里）
        await bus.write(CTRL, 1)
        await write_coefs(bus, (0x4000, 0x1000, 0, 0, 0))
        await write_samples(bus, [rng.randint(-32768, 32767) for _ in range(1030)])   # 满 + 溢出
        await bus.read(ID)
        await bus.read(B0)
        await bus.idle(lead)
        # 复位 4 拍；其中两拍发起读和写（应被忽略）
        await bus.tick(rst=True)
        await bus.tick("r", STATUS, rst=True)
        await bus.tick("w", B1, 0x7777, rst=True)
        await bus.tick("w", SAMPLE, 0x1234, rst=True)
        hs = [await bus.read(a) for a in (STATUS, IN_COUNT, POP_COUNT, DROP_COUNT, OUT) + COEF_REGS]
        await bus.drain()
        names = ["STATUS", "IN_COUNT", "POP_COUNT", "DROP_COUNT", "OUT", "B0", "B1", "B2", "A1", "A2"]
        for n, h in zip(names, hs):
            assert h.value == 0, ("IFACE reset (in-flight reads, reset %d cycle(s) after the last read): %s reads "
                                  "%#x after reset, want 0" % (lead, n, h.value))
        # 复位后立即工作
        await write_coefs(bus, (0x4000, 0, 0, 0, 0))
        await bus.write(SAMPLE, 0x0042)
        valid = await collect_out(bus, 1, 64, "IFACE after reset")
        assert valid[0].value == 0x10042, "IFACE after reset: OUT %#x, want 0x10042" % valid[0].value

    # --- 复位边界上的读（spec §3）：检查器在下面每一拍都要求 rvalid=0（除了正常读的 t+2）
    # (a) rst_n 为低的最后一拍拉高 reg_read，之后 rst_n 一直为高：这次读被忽略，不得应答
    for n_rst in (1, 3):
        for _ in range(n_rst - 1):
            await bus.tick(rst=True)
        await bus.tick("r", ID, rst=True)
        await bus.idle(8)
        v = await bus.rd(ID)
        assert v == ID_VALUE, "IFACE after a read in the last reset cycle: ID reads %#x, want %#x" % (v, ID_VALUE)
    # (b) 第 t 拍读，只有 t+1 拍 rst_n=0（1 拍复位脉冲），t+2 拍起 rst_n=1：这次读被丢弃，t+2 拍不得应答
    # (c) 第 t 拍读，t+1 拍 rst_n=1，只有 t+2 拍 rst_n=0：应答落在复位拍里，被丢弃
    for gap in (0, 1):
        await bus.write(B0, 0x1357)
        await bus.read(B0)
        await bus.idle(gap)
        await bus.tick(rst=True)
        await bus.idle(8)
        vals = await rd_many([ID, B0])
        assert vals == [ID_VALUE, 0], ("IFACE after a 1-cycle reset %d cycle(s) after a read: ID, B0 read %s, want "
                                       "[%#x, 0]" % (gap + 1, [hex(v) for v in vals], ID_VALUE))
    METRICS["read_latency_cycles"] = bus.lat_max
    assert bus.lat_min == R_SPEC and bus.lat_max == R_SPEC, "IFACE: read latency %s..%s, want %d" % (
        bus.lat_min, bus.lat_max, R_SPEC)
    dut._log.info("IFACE: %d reads answered, latency %d..%d" % (bus.answered, bus.lat_min, bus.lat_max))
