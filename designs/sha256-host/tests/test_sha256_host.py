"""sha256_host 的 cocotb 测试（Verifier 写，依据合同版本 1 与 spec/architecture.md）。

只经 softreg 的 8 个端口驱动和观察。总线模型（R-1..R-5）：主机在 clk 下降沿驱动，读写选通各高一拍，
单元在上升沿采样；每一拍在上升沿之后检查 reg_rvalid：有读的拍恰好为 1（并取 reg_rdata），没有读的拍为 0。
所以 rvalid 晚一拍、多一拍、缺一拍都会让任何测试立即失败（null 设计也在这里失败）。
注意：reg_addr 只有一组，所以“同一沿读 STATUS 又写 DATA”在这条总线上不会发生。

测试名与需求对应（spec §12）：test_kat、test_lengths、test_b2b(+__repeat)、test_status、test_errors、
test_energy；test_regmap 是另加的寄存器译码检查（R-3、R-4，不对应合同需求）。
期望值：NIST 四条和补充向量取 spec/kat.json；其余用 hashlib。
"""
import hashlib
import json
import os
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge

TOP = "sha256_host"
READS = ["spec/kat.json", "spec/asic_clock.json"]
METRICS = {}

# ---------------------------------------------------------------- 寄存器表（spec §2、§3）
ID, STATUS, DATA, END, CTRL, MSG_COUNT, WORD_COUNT, ERR_COUNT = range(8)
DIGEST0, LAST_LEN = 8, 12
ID_VAL = 0x5348413235360001
M64 = (1 << 64) - 1
BLOCK_CYCLES_MAX = 72
DONE_LATENCY_MAX = 160
HANG = 2000          # 防挂死的等待上限（拍），远大于 spec 的上限

BOARD_PERIOD_NS = 10.0


def _spec_path(name):
    here = os.path.dirname(os.path.abspath(__file__))
    p = os.path.join(here, "..", "spec", name)
    return p if os.path.exists(p) else os.path.join("..", "spec", name)


def load_kat():
    with open(_spec_path("kat.json")) as f:
        return json.load(f)


def asic_period_ns():
    with open(_spec_path("asic_clock.json")) as f:
        return float(json.load(f)["clk_period_ns"])


def msg_words(msg, rng):
    """R-8/R-9：小端打包；末字超出 L 的字节填随机非零值。"""
    n = (len(msg) + 7) // 8
    b = msg + bytes(rng.randint(1, 255) for _ in range(8 * n - len(msg)))
    return [int.from_bytes(b[8 * k:8 * k + 8], "little") for k in range(n)]


def dwords(d):
    """R-10：摘要第 8j+i 字节在 DIGESTj 的 [8i+7:8i]。"""
    return [int.from_bytes(d[8 * j:8 * j + 8], "little") for j in range(4)]


def sha(msg):
    return dwords(hashlib.sha256(msg).digest())


def blocks_of(L):
    return (L + 8) // 64 + 1


def fmt_d(ws):
    return " ".join(f"{w:016x}" for w in ws)


class St:
    """STATUS 的各位（spec §3）。"""

    def __init__(self, v, edge):
        self.v, self.edge = v, edge
        self.writable = v & 1
        self.busy = (v >> 1) & 1
        self.done = (v >> 2) & 1
        self.err = (v >> 3) & 1
        self.reject = (v >> 4) & 1
        self.length = (v >> 5) & 1
        self.end_err = (v >> 6) & 1
        self.closing = (v >> 7) & 1
        self.free = (v >> 8) & 0xF
        self.errbits = (v >> 4) & 7

    def __str__(self):
        return (f"STATUS=0x{self.v:x} (read at edge {self.edge}: WRITABLE={self.writable} BUSY={self.busy} "
                f"DONE={self.done} ERR={self.err} REJECT={self.reject} LENGTH={self.length} "
                f"END={self.end_err} CLOSING={self.closing} FREE={self.free})")


class Bus:
    """softreg 总线主机。每次调用占一拍：下降沿驱动，上升沿采样，上升沿后（ReadOnly）检查 rvalid。"""

    def __init__(self, dut, strict=False):
        self.dut = dut
        self.edge = 0           # 本测试已过的上升沿数；读写返回其被采样的沿号
        self.in_reset = False
        self.strict = strict    # 每次 STATUS 读都核对 §3 的位间关系
        self.last_free = None
        self.data_end_since = True

    async def cycle(self, rd=0, wr=0, addr=0, data=0):
        d = self.dut
        d.reg_read.value = rd
        d.reg_write.value = wr
        d.reg_addr.value = addr
        d.reg_wdata.value = data & M64
        await RisingEdge(d.clk)
        self.edge += 1
        edge = self.edge
        await ReadOnly()
        rv = d.reg_rvalid.value
        assert rv.is_resolvable, f"edge {edge}: reg_rvalid is not 0/1 ({rv})"
        want = 1 if (rd and not self.in_reset) else 0
        if rd and self.in_reset:
            what = f"a read of index {addr:#x} sampled with rst_n=0 (R-5: dropped)"
        elif rd:
            what = f"a read of index {addr:#x} sampled at edge {edge}"
        else:
            what = "no read sampled at this edge"
        assert int(rv) == want, (
            f"edge {edge}: reg_rvalid={int(rv)} in the cycle after the edge, want {want} for {what} "
            f"(R-2: a read is answered exactly one cycle later, for exactly one cycle)")
        val = None
        if want:
            rd_v = d.reg_rdata.value
            assert rd_v.is_resolvable, f"edge {edge}: reg_rdata not resolvable ({rd_v}) reading {addr:#x}"
            val = int(rd_v)
        await FallingEdge(d.clk)
        d.reg_read.value = 0
        d.reg_write.value = 0
        return val

    async def read(self, addr):
        return await self.cycle(rd=1, addr=addr)

    async def write(self, addr, data):
        if addr in (DATA, END):
            self.data_end_since = True
        await self.cycle(wr=1, addr=addr, data=data)
        return self.edge

    async def idle(self, n=1):
        for _ in range(n):
            await self.cycle()

    async def status(self):
        v = await self.read(STATUS)
        s = St(v, self.edge)
        assert (v >> 12) == 0, f"STATUS[63:12] must read 0: {s}"
        assert s.writable == (1 if s.free else 0), f"WRITABLE must equal (FREE != 0): {s}"
        if self.strict:
            assert s.err == (1 if s.errbits else 0), f"ERR must be bit4|bit5|bit6: {s}"
            if s.closing:
                assert s.free == 0 and s.busy == 1, f"CLOSING=1 needs FREE=0 and BUSY=1 (R-6, §3): {s}"
            assert not (s.done and s.busy), f"DONE and BUSY both 1: {s}"
            if (not self.data_end_since) and self.last_free is not None:
                assert s.free >= self.last_free, (
                    f"FREE fell from {self.last_free} to {s.free} with no DATA/END write in between "
                    f"(R-6: only accepting DATA or END lowers FREE): {s}")
            if not s.busy:
                assert s.free >= 8, f"no message in progress (BUSY=0) but FREE={s.free} < 8 (R-6): {s}"
        self.last_free = s.free
        self.data_end_since = False
        return s

    async def digest(self):
        return [await self.read(DIGEST0 + j) for j in range(4)]

    async def reset(self, cycles=4, read_in_reset=False):
        d = self.dut
        d.rst_n.value = 0
        self.in_reset = True
        if read_in_reset:
            await self.read(STATUS)    # 复位沿采样到的读：不应答（R-5），cycle() 检查 rvalid=0
            cycles -= 1
        await self.idle(cycles)
        d.rst_n.value = 1
        self.in_reset = False
        self.last_free = None
        self.data_end_since = True
        await self.idle(1)


async def start(dut, period_ns=BOARD_PERIOD_NS, strict=False):
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.rst_n.value = 0
    ps = int(round(period_ns * 1000))
    ps += ps % 2
    Clock(dut.clk, ps, unit="ps").start(start_high=True)
    bus = Bus(dut, strict=strict)
    await FallingEdge(dut.clk)
    await bus.reset()
    return bus


async def send_words(bus, words, tag, free=0, mode="free", between=None, gaps=None, allow_err=False):
    """按 FREE（mode="free"）或只看 WRITABLE（mode="writable"）全速写这些 DATA 字（不写 END）。

    free：最近一次 STATUS 快照（其后没有别的写）报告的 FREE；为 0 时先读 STATUS。
    between：每次 STATUS 读之后调用（只读，不写）。gaps：{字下标: 空闲拍数}。"""
    i = 0
    zero_polls = 0
    while i < len(words):
        if gaps and gaps.get(i):
            await bus.idle(gaps[i])
        if free == 0:
            s = await bus.status()
            if not allow_err:
                assert s.errbits == 0, f"{tag}: an error bit is set while writing word {i} by FREE/WRITABLE: {s}"
            assert not s.closing, f"{tag}: CLOSING=1 before END, at word {i}: {s}"
            if between:
                await between()
            if s.free == 0:
                zero_polls += 1
                assert zero_polls < HANG, f"{tag}: FREE stayed 0 for {zero_polls} STATUS reads at word {i}: {s}"
                continue
            zero_polls = 0
            free = 1 if mode == "writable" else s.free
        await bus.write(DATA, words[i])
        i += 1
        free -= 1
    return free


async def send(bus, msg, rng, tag, **kw):
    """写一条消息的 ceil(L/8) 个字，再写 END=L；返回 END 被采样的沿号。"""
    await send_words(bus, msg_words(msg, rng), tag, **kw)
    return await bus.write(END, len(msg))


async def poll_done(bus, e, tag, closing_checks=False, bound=HANG):
    """END 在沿 e 被接收后每拍读一次 STATUS；返回 (第一次 DONE=1 的读的沿号 - e, 那次 St)。"""
    while True:
        s = await bus.status()
        if s.done:
            return s.edge - e, s
        if closing_checks:
            assert s.closing == 1 and s.busy == 1 and s.free == 0 and s.writable == 0, (
                f"{tag}: between END (edge {e}) and DONE, STATUS must show CLOSING=1 BUSY=1 FREE=0 "
                f"WRITABLE=0: {s}")
        assert s.edge - e < bound, f"{tag}: no DONE {s.edge - e} cycles after END at edge {e}: {s}"


async def run_message(bus, msg, rng, tag, expect=None, mode="free", gaps=None):
    """写一条消息、等 DONE、读回摘要。返回 (got, want, done 延迟, St)。"""
    want = dwords(expect) if expect is not None else sha(msg)
    e = await send(bus, msg, rng, tag, mode=mode, gaps=gaps)
    lat, s = await poll_done(bus, e, tag)
    got = await bus.digest()
    return got, want, lat, s


class DigestTracker:
    """R-16/R-19：DIGEST 与 DONE 在同一沿换成新值；在此之前读到的都是旧值。

    每次读给 DONE 置位的沿 d 一个约束：DONE=0 于沿 s => d >= s；DONE=1 于沿 s => d <= s-1；
    DIGESTj 读到旧值（≠新值）=> d >= s；读到新值（≠旧值）=> d <= s-1；两者都不是 => 失败。"""

    def __init__(self, tag, old, new):
        self.tag, self.old, self.new = tag, old, new
        self.lo, self.hi = -1, 1 << 60
        self.seen_old, self.seen_new = set(), set()

    def _ok(self, what):
        assert self.lo <= self.hi, (
            f"{self.tag}: {what}: the reads so far put DONE's edge at >= {self.lo} and <= {self.hi}: "
            f"DIGEST0..3 and DONE did not change on the same edge (R-16)")

    def status(self, s):
        if s.done:
            self.hi = min(self.hi, s.edge - 1)
        else:
            self.lo = max(self.lo, s.edge)
        self._ok(str(s))

    def word(self, j, v, edge):
        o, n = self.old[j], self.new[j]
        if v == o:
            self.seen_old.add(j)
        if v == n:
            self.seen_new.add(j)
        assert v in (o, n), (
            f"{self.tag}: edge {edge}: DIGEST{j}=0x{v:016x}, neither the previous message's 0x{o:016x} "
            f"nor this one's 0x{n:016x}")
        if o != n:
            if v == o:
                self.lo = max(self.lo, edge)
            else:
                self.hi = min(self.hi, edge - 1)
        self._ok(f"DIGEST{j}=0x{v:016x} read at edge {edge}")


async def poll_done_tracking(bus, e, tr, bound=HANG):
    """END 后轮流读 DIGEST0..3 与 STATUS，直到 STATUS 显示 DONE=1；返回那次 St。"""
    while True:
        for j in range(4):
            v = await bus.read(DIGEST0 + j)
            tr.word(j, v, bus.edge)
        s = await bus.status()
        tr.status(s)
        if s.done:
            return s
        assert s.edge - e < bound, f"{tr.tag}: no DONE {s.edge - e} cycles after END at edge {e}: {s}"


# =========================================================================== KAT
@cocotb.test()
async def test_kat(dut):
    """KAT：spec/kat.json 的四条，每条复位后算一次，再在连续消息中（正序、倒序）各算一次；
    另加 9 条 NIST 补充向量、三条负向对照（翻转一位、多一个字节）和 R-9（同一个字配 END=3）。"""
    bus = await start(dut)
    kat = load_kat()
    rng = random.Random(1)
    vecs = []
    for v in kat["vectors"]:
        msg = v["message_ascii"].encode("ascii")
        assert len(msg) == v["length_bytes"], f"kat.json {v['name']}: length {len(msg)} != {v['length_bytes']}"
        vecs.append((v["name"], msg, bytes.fromhex(v["digest_hex"])))
    assert len(vecs) == 4, f"spec/kat.json has {len(vecs)} vectors, want 4"
    # 1) 每条在复位之后单独算
    for name, msg, d in vecs:
        await bus.reset()
        got, want, _, _ = await run_message(bus, msg, rng, f"KAT {name} after reset", expect=d)
        assert got == want, (f"KAT {name} (L={len(msg)}) after reset: DIGEST0..3 = {fmt_d(got)}, "
                             f"want {fmt_d(want)} (spec/kat.json {d.hex()})")
    # 2) 连续消息中：读到 DONE 的下一拍写下一条；摘要与 DONE 同沿替换
    await bus.reset()
    prev = [0, 0, 0, 0]
    free = 0
    for k, (name, msg, d) in enumerate(vecs + list(reversed(vecs))):
        tag = f"KAT {name} (L={len(msg)}) back-to-back #{k}"
        want = dwords(d)
        await send_words(bus, msg_words(msg, rng), tag, free=free)
        e = await bus.write(END, len(msg))
        tr = DigestTracker(tag, prev, want)
        s = await poll_done_tracking(bus, e, tr)
        got = await bus.digest()
        assert got == want, f"{tag}: DIGEST0..3 = {fmt_d(got)}, want {fmt_d(want)} (spec/kat.json)"
        prev, free = want, 0
    # 3) NIST 补充向量（SHA2_Additional.pdf）
    for v in kat["extra_nist_vectors"]["vectors"]:
        if "message_hex" in v:
            msg = bytes.fromhex(v["message_hex"])
        else:
            msg = bytes.fromhex(v["message_repeat"]["byte"]) * v["message_repeat"]["count"]
        got, want, _, _ = await run_message(bus, msg, rng, f"NIST extra {v['name']}",
                                            expect=bytes.fromhex(v["digest_hex"]))
        assert got == want, f"NIST extra '{v['name']}' (L={len(msg)}): DIGEST0..3 = {fmt_d(got)}, want {fmt_d(want)}"
    # 4) 负向对照
    kat_abc = dwords(vecs[1][2])
    for name, msg in (("abc with one bit flipped (b->c)", b"acc"), ("abc plus one byte", b"abcd"),
                      ("abc with bit 7 of byte 2 flipped", b"ab\xe3")):
        got, want, _, _ = await run_message(bus, msg, rng, f"control {name}")
        assert got == want, f"control '{name}': DIGEST0..3 = {fmt_d(got)}, want hashlib {fmt_d(want)}"
        assert got != kat_abc, f"control '{name}': digest equals the 'abc' KAT {fmt_d(kat_abc)}"
    # R-9：数据字 "abcd"+垃圾 配 END=3，必须得到 "abc" 的 KAT
    await bus.write(DATA, 0x1122334464636261)
    e = await bus.write(END, 3)
    await poll_done(bus, e, "word 0x1122334464636261 with END=3")
    got = await bus.digest()
    assert got == kat_abc, (f"word 0x1122334464636261 with END=3: DIGEST0..3 = {fmt_d(got)}, want the 'abc' "
                            f"KAT {fmt_d(kat_abc)} (R-9: bytes beyond L are ignored)")


# =========================================================================== LENGTHS
@cocotb.test()
async def test_lengths(dut):
    """LENGTHS：L = 0..256 每个长度一条随机消息（末字超出 L 的字节随机非零），连续送、不复位。
    写入节奏按 L mod 3 轮换：按 FREE 全速；只看 WRITABLE 全速；带随机空闲，且每凑满一块后下一个字
    （或 END）晚 150 拍才来（R-12：满块在下一个字或 END 之前不能当作末块压缩）。"""
    bus = await start(dut)
    rng = random.Random(256)
    passed = set()
    bad = []
    for L in range(257):
        msg = bytes(rng.getrandbits(8) for _ in range(L))
        words = msg_words(msg, rng)
        mode = ("free", "writable", "gap")[L % 3]
        gaps = None
        end_gap = 0
        if mode == "gap":
            gaps = {k: rng.randint(0, 3) for k in range(len(words))}
            for k in range(8, len(words), 8):
                gaps[k] = 150
            if len(words) % 8 == 0 and words:
                end_gap = 150
        tag = f"LENGTHS L={L} ({mode})"
        await send_words(bus, words, tag, mode=("writable" if mode == "writable" else "free"), gaps=gaps)
        if end_gap:
            await bus.idle(end_gap)
        e = await bus.write(END, L)
        await poll_done(bus, e, tag)
        got = await bus.digest()
        want = sha(msg)
        if got == want:
            passed.add(L)
        else:
            bad.append((L, mode, got, want))
    METRICS["lengths"] = len(passed)
    assert not bad, (f"{len(bad)} of 257 lengths wrong; first: L={bad[0][0]} ({bad[0][1]}): DIGEST0..3 = "
                     f"{fmt_d(bad[0][2])}, want hashlib {fmt_d(bad[0][3])}; wrong L: {[b[0] for b in bad][:40]}")


# =========================================================================== B2B
async def b2b_sequence(bus, msgs, rng, tag0, delays=None):
    """连续消息，不复位、不写 CTRL。每条的第一次写在读到上一条 DONE=1 的那次应答之后的下一拍（或延迟
    delays[k] 拍），用那次快照的 FREE 接着全速写。检查：
      R-18 第一次写之后的下一拍 STATUS 是 DONE=0、BUSY=1；
      R-19 写入期间每次 STATUS 读之后读一个 DIGEST 字或 MSG_COUNT，必须还是上一条的；
      R-16 END 之后 DigestTracker：DIGEST 与 DONE 同沿替换；每条的 4 个摘要字都在被替换前核对过；
      MSG_COUNT 每条 +1。"""
    prev = [0, 0, 0, 0]
    verified = {}
    s = await bus.status()
    assert s.done == 0 and s.busy == 0, f"{tag0}: unit not idle at start: {s}"
    free = s.free
    for k, msg in enumerate(msgs):
        tag = f"{tag0} msg #{k} (L={len(msg)})"
        want = sha(msg)
        if delays and delays[k]:
            await bus.idle(delays[k])
            free = 0 if free == 0 else free
        words = msg_words(msg, rng)
        rot = [0]

        async def between(pv=prev, pk=k - 1, tag=tag, cnt=k):
            j = rot[0] % 5
            rot[0] += 1
            if j < 4:
                v = await bus.read(DIGEST0 + j)
                assert v == pv[j], (f"{tag}: edge {bus.edge}: while this message is being written DIGEST{j}="
                                    f"0x{v:016x}, want the previous message's 0x{pv[j]:016x} (R-19)")
                verified.setdefault(pk, set()).add(j)
            else:
                v = await bus.read(MSG_COUNT)
                assert v == cnt, f"{tag}: edge {bus.edge}: MSG_COUNT={v} while writing, want {cnt}"

        if words:
            assert free >= 1, f"{tag}: the DONE snapshot had FREE={free}; R-6 promises FREE >= 8 when idle"
            fe = await bus.write(DATA, words[0])
            first = "DATA"
        else:
            fe = await bus.write(END, 0)
            first = "END=0"
        s = await bus.status()
        assert s.done == 0 and s.busy == 1, (
            f"{tag}: the STATUS read right after the first write ({first} at edge {fe}) must show "
            f"DONE=0 BUSY=1 (R-18), got {s}")
        await between()
        if words:
            await send_words(bus, words[1:], tag, free=s.free, between=between)
            e = await bus.write(END, len(msg))
        else:
            e = fe
        tr = DigestTracker(tag, prev, want)
        s = await poll_done_tracking(bus, e, tr)
        for j in tr.seen_old:
            verified.setdefault(k - 1, set()).add(j)
        for j in tr.seen_new:
            verified.setdefault(k, set()).add(j)
        prev, free = want, s.free
    got = await bus.digest()
    assert got == prev, f"{tag0}: last message: DIGEST0..3 = {fmt_d(got)}, want hashlib {fmt_d(prev)}"
    verified.setdefault(len(msgs) - 1, set()).update(range(4))
    mc = await bus.read(MSG_COUNT)
    assert mc == len(msgs), f"{tag0}: MSG_COUNT={mc} after {len(msgs)} messages (R-16: +1 per DONE)"
    for k in range(len(msgs)):
        miss = set(range(4)) - verified.get(k, set())
        assert not miss, (f"{tag0}: message #{k} (L={len(msgs[k])}): DIGEST words {sorted(miss)} were never "
                          f"read with its value before the next message replaced them")


@cocotb.test()
async def test_b2b(dut):
    """B2B：13 条长度各不相同的消息（含 done 之后紧接一条空消息、满块、55/56/57、跨多块），
    读到 DONE=1 的应答后下一拍就写下一条；后半段在 DONE 之后再隔 1..40 拍开始。"""
    bus = await start(dut)
    rng = random.Random(0xB2B)
    lengths = [200, 0, 64, 1, 119, 56, 513, 8, 57, 1024, 9, 63, 120]
    assert len(set(lengths)) == len(lengths)
    msgs = [bytes(rng.getrandbits(8) for _ in range(L)) for L in lengths]
    await b2b_sequence(bus, msgs, rng, "B2B immediate")
    lengths2 = [130, 0, 7, 300, 55, 72, 16]
    msgs2 = [bytes(rng.getrandbits(8) for _ in range(L)) for L in lengths2]
    await bus.reset()
    await b2b_sequence(bus, msgs2, rng, "B2B delayed", delays=[0, 1, 2, 5, 17, 40, 3])


@cocotb.test()
async def test_b2b__repeat(dut):
    """B2B：同一条消息连送两次、空消息连送两次（摘要不变）：每条都要 DONE 先清零再置位、MSG_COUNT 各 +1。"""
    bus = await start(dut)
    rng = random.Random(0xB2C)
    m = bytes(rng.getrandbits(8) for _ in range(100))
    msgs = [m, m, b"", b"", b"abc", m, b""]
    await b2b_sequence(bus, msgs, rng, "B2B repeat")


# =========================================================================== STATUS
@cocotb.test()
async def test_status(dut):
    """STATUS：复位值（R-25）、复位沿的读不应答（R-5）、连续每拍读（R-2）、读看到上一拍的写（R-3）、
    FREE 的保证（R-6，每次突发后核对 WORD_COUNT 与无拒收）、只看 STATUS 的两种全速主机（FREE 突发、
    只看 WRITABLE）、R-15 的最坏情形 (a)(b)(c) END→DONE ≤ 160 拍（每拍一次 STATUS 读），以及
    END 到 DONE 之间 CLOSING=1/BUSY=1/FREE=0、DONE 之后空闲（FREE ≥ 8）且保持。"""
    bus = await start(dut, strict=True)
    rng = random.Random(0x57)

    async def check_reset_values(when):
        s = await bus.status()
        assert (s.v & 0xFF) == 0x01 and s.free >= 8, (
            f"{when}: STATUS[7:0] must be 0x01 and FREE >= 8 (R-25), got {s}")
        for name, a in (("MSG_COUNT", MSG_COUNT), ("WORD_COUNT", WORD_COUNT), ("ERR_COUNT", ERR_COUNT),
                        ("LAST_LEN", LAST_LEN), ("DIGEST0", 8), ("DIGEST1", 9), ("DIGEST2", 10), ("DIGEST3", 11)):
            v = await bus.read(a)
            assert v == 0, f"{when}: {name} (index {a}) = 0x{v:x}, want 0 (R-25)"
        v = await bus.read(ID)
        assert v == ID_VAL, f"{when}: ID = 0x{v:016x}, want 0x{ID_VAL:016x}"

    # 1) 复位值
    await check_reset_values("after reset")
    # 2) R-2：每拍一次读，读的数据是那次读的地址的
    seq = [ID, STATUS, ID, LAST_LEN, ID, ID, STATUS, MSG_COUNT, ID, 13, ID]
    expect = {ID: ID_VAL, LAST_LEN: 0, MSG_COUNT: 0, 13: 0}
    for a in seq:
        v = await bus.read(a)
        if a == STATUS:
            assert (v & 0xFF) == 0x01, f"edge {bus.edge}: back-to-back read of STATUS = 0x{v:x}, want [7:0]=0x01"
        else:
            assert v == expect[a], (f"edge {bus.edge}: back-to-back reads: index {a} read 0x{v:x}, want "
                                    f"0x{expect[a]:x} (R-2: each read answered with its own data the next cycle)")
    # 3) R-3：读看到上一拍的写
    msg = bytes(rng.getrandbits(8) for _ in range(20))
    w = msg_words(msg, rng)
    fe = await bus.write(DATA, w[0])
    v = await bus.read(WORD_COUNT)
    assert v == 1, f"WORD_COUNT read at edge {bus.edge} right after the first DATA (edge {fe}) = {v}, want 1 (R-3)"
    s = await bus.status()
    assert s.busy == 1 and s.done == 0 and s.closing == 0, f"after the first DATA: want BUSY=1 DONE=0 CLOSING=0: {s}"
    await bus.write(DATA, w[1])
    v = await bus.read(WORD_COUNT)
    assert v == 2, f"WORD_COUNT right after the second DATA = {v}, want 2 (R-3)"
    await bus.write(DATA, w[2])
    e = await bus.write(END, 20)
    v = await bus.read(LAST_LEN)
    assert v == 20, f"LAST_LEN read at edge {bus.edge} right after END=20 (edge {e}) = {v}, want 20 (R-3)"
    lat, s = await poll_done(bus, e, "R-3 message L=20", closing_checks=True)
    got = await bus.digest()
    assert got == sha(msg), f"R-3 message L=20: DIGEST0..3 = {fmt_d(got)}, want {fmt_d(sha(msg))}"
    # DONE 之后保持：50 拍不写，DONE、DIGEST、MSG_COUNT 不变
    for _ in range(10):
        await bus.idle(4)
        s = await bus.status()
        assert s.done == 1 and s.busy == 0, f"DONE must stay 1 with no writes after it: {s}"
    assert await bus.read(MSG_COUNT) == 1, "MSG_COUNT must be 1 after one message"
    assert await bus.digest() == sha(msg), "DIGEST changed with no writes after DONE"

    # 4) R-15 最坏情形，两种全速主机
    cases = {
        "a": [64, 128, 192, 256, 57, 63, 121, 127, 185, 191, 1024, 1017],
        "b": [56, 120, 184, 248, 1016],
        "c": [65, 72, 129, 136, 193, 200, 1025],
    }
    maxlat = 0
    count = 1
    for cls, Ls in cases.items():
        for L in Ls:
            for mode in ("free", "writable"):
                tag = f"R-15 ({cls}) L={L} host={mode}"
                msg = bytes(rng.getrandbits(8) for _ in range(L))
                words = msg_words(msg, rng)
                # FREE 突发：每次突发后核对 WORD_COUNT（R-6：快照里的 FREE 个字全部被接收）
                i = 0
                polls = 0
                while i < len(words):
                    s = await bus.status()
                    polls += 1
                    assert polls < 20 * HANG, f"{tag}: {polls} STATUS reads and only {i} words accepted: {s}"
                    assert s.errbits == 0 and not s.closing, f"{tag}: before word {i}: {s}"
                    n = s.free if mode == "free" else (1 if s.writable else 0)
                    n = min(n, len(words) - i)
                    for _ in range(n):
                        await bus.write(DATA, words[i])
                        i += 1
                    if n and mode == "free" and i < len(words):
                        wc = await bus.read(WORD_COUNT)
                        assert wc == i, (f"{tag}: after a burst of {n} DATA writes on FREE={s.free} "
                                         f"(snapshot at edge {s.edge}) WORD_COUNT={wc}, want {i} (R-6)")
                e = await bus.write(END, L)
                lat, s = await poll_done(bus, e, tag, closing_checks=True)
                maxlat = max(maxlat, lat)
                assert lat <= DONE_LATENCY_MAX, (
                    f"{tag}: END accepted at edge {e}, first STATUS read with DONE=1 at edge {s.edge}: "
                    f"{lat} cycles > DONE_LATENCY_MAX {DONE_LATENCY_MAX} (R-15)")
                assert s.busy == 0 and s.closing == 0 and s.free >= 8 and s.errbits == 0, (
                    f"{tag}: at DONE want BUSY=0 CLOSING=0 FREE>=8 no error: {s}")
                got = await bus.digest()
                assert got == sha(msg), f"{tag}: DIGEST0..3 = {fmt_d(got)}, want hashlib {fmt_d(sha(msg))}"
                count += 1
                for name, a, want in (("WORD_COUNT", WORD_COUNT, len(words)), ("LAST_LEN", LAST_LEN, L),
                                      ("MSG_COUNT", MSG_COUNT, count), ("ERR_COUNT", ERR_COUNT, 0)):
                    v = await bus.read(a)
                    assert v == want, f"{tag}: after DONE {name} = {v}, want {want}"
    METRICS["done_latency_max_cycles"] = maxlat

    # 5) 消息进行中复位：之后回到复位值，并能算对下一条
    msg = bytes(rng.getrandbits(8) for _ in range(300))
    await send_words(bus, msg_words(msg, rng)[:12], "pre-reset partial message")
    await bus.reset(read_in_reset=True)
    await check_reset_values("after a reset in the middle of a message (12 words written)")
    msg = bytes(rng.getrandbits(8) for _ in range(77))
    got, want, lat, s = await run_message(bus, msg, rng, "first message after mid-message reset")
    assert got == want, f"first message after a mid-message reset: DIGEST0..3 = {fmt_d(got)}, want {fmt_d(want)}"
    # 6) DONE 之后复位：DIGEST 回到 0
    await bus.reset()
    await check_reset_values("after a reset that follows a DONE")


# =========================================================================== ERRORS
@cocotb.test()
async def test_errors(dut):
    """ERRORS（R-21..R-24）：CLOSING 时写 DATA（拒收）、CLOSING 时写 END（拒收）、FREE=0 时连写 DATA
    （拒收若干，同一个字组成的消息使得被收下的是哪几个都不影响摘要）、字数多一个/少一个/END 作为第一次写的
    字数不符（不出摘要、DONE 保持 0、收尾 ≤ 72 拍）、出错后不清除也能算对下一条、CTRL 清除。"""
    bus = await start(dut, strict=True)
    rng = random.Random(0xE77)
    cnt = {"err": 0, "msg": 0}
    digest_now = [0, 0, 0, 0]

    async def expect(tag, errbits=None, done=None, busy=None):
        s = await bus.status()
        if errbits is not None:
            assert s.errbits == errbits, f"{tag}: STATUS[6:4] = {s.errbits:03b}, want {errbits:03b}: {s}"
        if done is not None:
            assert s.done == done, f"{tag}: DONE={s.done}, want {done}: {s}"
        if busy is not None:
            assert s.busy == busy, f"{tag}: BUSY={s.busy}, want {busy}: {s}"
        ec = await bus.read(ERR_COUNT)
        assert ec == cnt["err"], f"{tag}: ERR_COUNT={ec}, want {cnt['err']}"
        mc = await bus.read(MSG_COUNT)
        assert mc == cnt["msg"], f"{tag}: MSG_COUNT={mc}, want {cnt['msg']}"
        d = await bus.digest()
        assert d == digest_now, f"{tag}: DIGEST0..3 = {fmt_d(d)}, want {fmt_d(digest_now)}"
        return s

    async def good(tag, L, errbits):
        msg = bytes(rng.getrandbits(8) for _ in range(L))
        e = await send(bus, msg, rng, tag, allow_err=True)
        await poll_done(bus, e, tag)
        cnt["msg"] += 1
        digest_now[:] = sha(msg)
        await expect(f"{tag}: normal message L={L} with error bits {errbits:03b} left set", errbits, done=1, busy=0)

    async def clear(tag):
        await bus.write(CTRL, 1)
        s = await bus.status()
        assert s.errbits == 0 and s.err == 0, f"{tag}: after CTRL=1, STATUS[6:3] must be 0 (R-24): {s}"

    # E1：CLOSING 时写 DATA -> 拒收，ERR_REJECT，消息照常算对（R-21）
    msg = bytes(rng.getrandbits(8) for _ in range(100))
    e = await send(bus, msg, rng, "E1")
    await bus.write(DATA, 0xDEADBEEFCAFEF00D)
    cnt["err"] += 1
    lat, s = await poll_done(bus, e, "E1 DATA during CLOSING")
    cnt["msg"] += 1
    digest_now[:] = sha(msg)
    await expect("E1 DATA written right after END (CLOSING=1)", 0b001, done=1, busy=0)
    wc = await bus.read(WORD_COUNT)
    assert wc == 13, f"E1: WORD_COUNT={wc} after 13 words and one rejected DATA, want 13 (R-21: the word is dropped)"
    # E2：不清除，下一条正常消息照样算对（R-24）
    await good("E2", 37, 0b001)
    # E3：CTRL bit0=0 不清除；CTRL=1 清除，不动 DONE/BUSY/DIGEST/ERR_COUNT（R-20、R-24）
    await bus.write(CTRL, 0xFFFFFFFFFFFFFFFE)
    await expect("E3 CTRL with bit0=0", 0b001, done=1, busy=0)
    await clear("E3")
    await expect("E3 after CTRL=1", 0b000, done=1, busy=0)
    # E4：CLOSING 时写 END -> 拒收，ERR_END，LAST_LEN 不变，消息照常算对、只计一条（R-23）
    msg = bytes(rng.getrandbits(8) for _ in range(64))
    e = await send(bus, msg, rng, "E4")
    await bus.write(END, 5)
    cnt["err"] += 1
    await poll_done(bus, e, "E4 END during CLOSING")
    cnt["msg"] += 1
    digest_now[:] = sha(msg)
    await expect("E4 END written right after END (CLOSING=1)", 0b100, done=1, busy=0)
    ll = await bus.read(LAST_LEN)
    assert ll == 64, f"E4: LAST_LEN={ll}, want 64 (R-23: a rejected END leaves LAST_LEN)"
    await bus.idle(100)
    await expect("E4 100 cycles later (the rejected END must not start a message)", 0b100, done=1, busy=0)
    await clear("E4")

    async def mismatch(tag, nwords, L, errbits_before, end_again=False):
        """写 nwords 个字后 END=L（ceil(L/8) != nwords）：ERR_LENGTH、ERR_COUNT+1、LAST_LEN=L、
        不出摘要、DONE=0；收尾（CLOSING=1、FREE=0）≤ 72 拍回到空闲（第一次读到空闲 ≤ END 后 73 拍）。
        end_again：END 的下一拍再写一个 END（此时 CLOSING=1，R-22），必须被拒收（R-23）。"""
        assert (L + 7) // 8 != nwords
        words = [rng.getrandbits(64) for _ in range(nwords)]
        await send_words(bus, words, tag, allow_err=True)
        e = await bus.write(END, L)
        cnt["err"] += 1
        if end_again:
            await bus.write(END, 8 * nwords)
            cnt["err"] += 1
        s = await bus.status()
        assert s.length == 1 and s.done == 0, (
            f"{tag}: right after END={L} with {nwords} words (edge {e}): want ERR_LENGTH=1 DONE=0 (R-22): {s}")
        if end_again:
            assert s.end_err == 1, f"{tag}: END written the cycle after the mismatched END: want ERR_END=1 (R-23): {s}"
        ll = await bus.read(LAST_LEN)
        assert ll == L, f"{tag}: LAST_LEN={ll}, want {L} (R-22 records a mismatched END; R-23: a rejected one does not)"
        while True:
            s = await bus.status()
            assert s.done == 0, f"{tag}: DONE=1 after a mismatched END (R-22: no digest): {s}"
            if not s.busy:
                break
            assert s.closing == 1 and s.free == 0, f"{tag}: while winding up want CLOSING=1 FREE=0: {s}"
            assert s.edge - e <= BLOCK_CYCLES_MAX + 4, f"{tag}: still winding up {s.edge - e} cycles after END: {s}"
        assert s.edge - e <= BLOCK_CYCLES_MAX + 1, (
            f"{tag}: first idle STATUS read at edge {s.edge}, {s.edge - e} cycles after END (edge {e}); "
            f"R-22: the wind-up takes at most BLOCK_CYCLES_MAX={BLOCK_CYCLES_MAX}: {s}")
        assert s.closing == 0 and s.free >= 8, f"{tag}: after the wind-up want CLOSING=0 FREE>=8 (R-22): {s}"
        want_bits = 0b010 | errbits_before | (0b100 if end_again else 0)
        await expect(f"{tag} after the wind-up", want_bits, done=0, busy=0)
        ll = await bus.read(LAST_LEN)
        assert ll == L, f"{tag}: LAST_LEN={ll} after a rejected END in the wind-up, want {L} (R-23)"
        await bus.idle(200)
        await expect(f"{tag} 200 cycles later (no digest ever)", want_bits, done=0, busy=0)
        return want_bits

    # E5：多一个字（5 个字，L=32 -> 4 个）
    bits = await mismatch("E5 one word too many", 5, 32, 0)
    await good("E5 next", 77, bits)
    # E6：少一个字（2 个字，L=17 -> 3 个）
    bits = await mismatch("E6 one word too few", 2, 17, bits)
    await good("E6 next", 8, bits)
    await clear("E6")
    # E7：压缩进行中字数不符（20 个字，L=150 -> 19 个），下一条从初始 H 开始：用 "abc" 的 KAT
    bits = await mismatch("E7 mismatch with blocks in flight", 20, 150, 0, end_again=True)
    kat = load_kat()
    abc = kat["vectors"][1]
    e = await send(bus, b"abc", rng, "E7 next", allow_err=True)
    await poll_done(bus, e, "E7 next")
    cnt["msg"] += 1
    digest_now[:] = dwords(bytes.fromhex(abc["digest_hex"]))
    await expect("E7 next: 'abc' after an aborted message must give the KAT (R-22: from the initial H)",
                 bits, done=1, busy=0)
    await clear("E7")
    # E8：END 是这条的第一次写且字数不符（0 个字，L=3）：DONE 先被清零（R-18），不出摘要
    bits = await mismatch("E8 END=3 with no DATA as the first write", 0, 3, 0)
    await good("E8 next", 200, bits)
    await clear("E8")
    # E9：FREE=0 时 DATA 被拒收（R-21）。消息由同一个字 X 组成：先按 FREE 写 9 个字（启动第一块的压缩），
    # 再每拍连写 48 个不看 STATUS；WORD_COUNT 给出被收下的个数 W，ERR_COUNT 必须正好加上拒收的个数。
    X = 0x0123456789ABCDEF
    xb = X.to_bytes(8, "little")
    await send_words(bus, [X] * 9, "E9 first 9 words")
    for _ in range(48):
        await bus.write(DATA, X)
    W = await bus.read(WORD_COUNT)
    rejected = 57 - W
    assert 9 <= W <= 57, f"E9: WORD_COUNT={W} after 9 guaranteed + 48 blasted DATA writes"
    assert rejected >= 1, (
        f"E9: all 48 DATA writes blasted one per cycle right after word 9 were accepted (WORD_COUNT={W}); "
        f"R-13/R-14 (<= 72 cycles a block, at most 2 blocks open at END) imply some must meet FREE=0")
    cnt["err"] += rejected
    s = await bus.status()
    assert s.reject == 1 and s.length == 0 and s.end_err == 0 and not s.closing, (
        f"E9: after {rejected} rejected DATA writes want ERR_REJECT=1 only, CLOSING=0: {s}")
    ec = await bus.read(ERR_COUNT)
    assert ec == cnt["err"], f"E9: ERR_COUNT={ec}, want {cnt['err']} ({rejected} rejected = 57 written - WORD_COUNT {W})"
    L = 8 * W - 3
    e = await bus.write(END, L)
    await poll_done(bus, e, "E9 END")
    cnt["msg"] += 1
    m = xb * (W - 1) + xb[:5]
    digest_now[:] = sha(m)
    await expect(f"E9: the {W} accepted copies of X with END={L} must hash as such", 0b001, done=1, busy=0)
    await clear("E9")
    await good("E9 next", 129, 0)


# =========================================================================== 寄存器译码（另加）
@cocotb.test()
async def test_regmap(dut):
    """R-3、R-4：ID 常数；未定义地址（含高位别名）读 0；只写寄存器读 0；只读寄存器和未定义地址的写被忽略；
    同一沿读写 DATA 两者都执行；之后消息照样算对。"""
    bus = await start(dut, strict=True)
    rng = random.Random(0x4E9)
    msg = bytes(rng.getrandbits(8) for _ in range(90))
    got, want, _, _ = await run_message(bus, msg, rng, "regmap message 1")
    assert got == want, f"regmap message 1: DIGEST0..3 = {fmt_d(got)}, want {fmt_d(want)}"
    regs = [ID, STATUS, MSG_COUNT, WORD_COUNT, ERR_COUNT, 8, 9, 10, 11, LAST_LEN]
    before = {a: await bus.read(a) for a in regs}
    assert before[ID] == ID_VAL, f"ID = 0x{before[ID]:016x}, want 0x{ID_VAL:016x}"
    for a in (DATA, END, CTRL):
        v = await bus.read(a)
        assert v == 0, f"write-only index {a} reads 0x{v:x}, want 0 (R-4)"
    for a in (13, 14, 15, 16, 31, 0x100, 0x1000, 0x10000, 0x10001, 0x10008, 0x20000, 0x20008,
              0x3FFF0, 0x3FFF1, 0x3FFF8, 0x3FFFF):
        v = await bus.read(a)
        assert v == 0, f"undefined index {a:#x} reads 0x{v:x}, want 0 (R-4: all 18 bits decoded)"
    # 写只读寄存器、未定义地址、DATA/END/CTRL 的高位别名：全部忽略
    for a in regs + [13, 0x100, 0x3FFFF, 0x10002, 0x20002, 0x10003, 0x20003, 0x10004]:
        await bus.write(a, rng.getrandbits(64) | 1)
    after = {a: await bus.read(a) for a in regs}
    for a in regs:
        assert after[a] == before[a], (f"index {a} changed from 0x{before[a]:x} to 0x{after[a]:x} after writes to "
                                       f"read-only and undefined indexes (R-4: ignored)")
    # 有错误位时，CTRL 的别名不清除
    e = await bus.write(END, 9)            # 0 个字、L=9：字数不符
    await bus.idle(BLOCK_CYCLES_MAX + 4)
    s = await bus.status()
    assert s.length == 1, f"END=9 with no DATA must set ERR_LENGTH: {s}"
    await bus.write(0x10004, 1)
    await bus.write(0x3FFC4, 1)
    s = await bus.status()
    assert s.length == 1, f"writes to 0x10004/0x3FFC4 (not CTRL) cleared ERR_LENGTH (R-4): {s}"
    await bus.write(CTRL, 1)
    s = await bus.status()
    assert s.errbits == 0, f"CTRL=1 must clear the error bits: {s}"
    # 同一沿读写 DATA：读 0，写被接收（R-3）
    msg = bytes(rng.getrandbits(8) for _ in range(16))
    w = msg_words(msg, rng)
    v = await bus.cycle(rd=1, wr=1, addr=DATA, data=w[0])
    assert v == 0, f"a read of DATA in the same edge as a DATA write read 0x{v:x}, want 0"
    wc = await bus.read(WORD_COUNT)
    assert wc == 1, f"WORD_COUNT={wc} after a DATA write with a read in the same edge, want 1 (R-3: both happen)"
    await bus.write(DATA, w[1])
    e = await bus.write(END, 16)
    await poll_done(bus, e, "regmap message 2")
    got = await bus.digest()
    assert got == sha(msg), f"regmap message 2: DIGEST0..3 = {fmt_d(got)}, want {fmt_d(sha(msg))}"


# =========================================================================== ENERGY
@cocotb.test()
async def test_energy(dut):
    """ENERGY 的负载（§11）：时钟周期取 spec/asic_clock.json；复位后连续送 5 条长消息（固定种子），
    按 FREE 全速写、读到 DONE 后下一拍写下一条，逐条比对摘要；METRICS["blocks"] = 摘要正确的消息的
    Σ(floor((L+8)/64)+1)。只经端口；测试从时钟上升沿开始，在上升沿结束。窗口含复位、写入、等待和读回的拍。"""
    period = asic_period_ns()
    bus = await start(dut, period_ns=period)
    rng = random.Random(0xE4E)
    lengths = [600, 1000, 1337, 800, 900]
    blocks = 0
    bad = []
    free = 0
    for k, L in enumerate(lengths):
        msg = bytes(rng.getrandbits(8) for _ in range(L))
        tag = f"ENERGY msg #{k} (L={L})"
        await send_words(bus, msg_words(msg, rng), tag, free=free)
        e = await bus.write(END, L)
        lat, s = await poll_done(bus, e, tag)
        free = s.free
        got = await bus.digest()
        free = 0  # 读摘要之后用新的 STATUS 快照
        if got == sha(msg):
            blocks += blocks_of(L)
        else:
            bad.append((k, L, got, sha(msg)))
    METRICS["blocks"] = blocks
    assert not bad, (f"ENERGY: {len(bad)} digests wrong; first msg #{bad[0][0]} L={bad[0][1]}: "
                     f"DIGEST0..3 = {fmt_d(bad[0][2])}, want {fmt_d(bad[0][3])}")
    assert blocks == sum(blocks_of(L) for L in lengths)
    await RisingEdge(dut.clk)
