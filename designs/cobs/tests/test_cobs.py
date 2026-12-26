"""cobs 的 cocotb 测试（Verifier）：全部经顶层 cobs 的端口、经 softreg 寄存器总线驱动。

测试按合同的要求命名（spec V-1）：
- test_enc、test_enc__reject_mask    ENC
- test_loop                          LOOP
- test_dec_direct、test_dec_direct__split_ovf   DEC_DIRECT
- test_err                           ERR

期望值来自 tests/cobs_ref.py（论文的 StuffData / UnStuffData 加 D-4 的检查）和 tests/cobs_model.py（寄存器级模型）。
总线：下降沿给输入、下降沿采样输出；每次读最多等 1100 拍 rvalid；每次 busy 的等待按 E-5 / D-7 的上限加余量设界。
"""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, RisingEdge, First, Timer
from cocotb.utils import get_sim_time

import cobs_cases as cases
from cobs_ref import encode, decode_stream, ERR_TRUNC, ERR_LONG, ERR_EMPTY
from cobs_model import (Role, reg_name, words_of, enc_bound, dec_bound, M64,
                        ID, STATUS, MODE, STICKY_CLEAR, ENC_COMMIT, DEC_GO, RES_CLEAR, ENC_LEN, RES_COUNT,
                        RES_LEN0, ENC_COUNT, GOOD_COUNT, ERR_COUNT, ERR_TRUNC_R, ERR_LONG_R, ERR_EMPTY_R,
                        OVF_COUNT, REJ_COUNT, DEC_BYTES, TX_DATA, DIN_DATA, ENC_DATA, RES_DATA, WAIT,
                        RES_WORDS_PER_SLOT)

TOP = "cobs"
METRICS = {}

READ_LIMIT = 1100          # 每次读等 rvalid 的上限（拍）
BUSY_SLACK = 4             # WAIT 采样粒度带来的余量（拍）


class Bus:
    """softreg 寄存器总线的主机端。约定：每个操作开始时都在 clk 的下降沿。"""

    def __init__(self, dut):
        self.d = dut
        self.last_write_edge = None

    def cyc(self):
        """当前下降沿之前最近一个上升沿的序号（上升沿 k 在 10k+5 ns）。"""
        return int(get_sim_time("ns")) // 10 - 1

    def _quiet(self, what):
        if int(self.d.reg_rvalid.value) == 1:
            raise AssertionError(f"cycle {self.cyc()}: reg_rvalid=1 after {what} with no read waiting for it "
                                 f"(a read is answered by reg_rvalid high for exactly one cycle, 2 cycles after it, R-1)")

    async def write(self, a, v):
        d = self.d
        d.reg_addr.value = a
        d.reg_wdata.value = v & M64
        d.reg_write.value = 1
        await FallingEdge(d.clk)
        d.reg_write.value = 0
        self.last_write_edge = self.cyc()
        self._quiet(f"write {reg_name(a)}")

    async def read(self, a, limit=READ_LIMIT):
        """返回 (值, 延迟拍数)。延迟 n：读在沿 t 被采样，rvalid 在沿 t+n 被采样到。"""
        d = self.d
        d.reg_addr.value = a
        d.reg_read.value = 1
        await FallingEdge(d.clk)
        t = self.cyc()                    # 采样读脉冲的沿
        d.reg_read.value = 0
        if int(d.reg_rvalid.value) == 1:
            raise AssertionError(f"cycle {t}: read of {reg_name(a)}: reg_rvalid already 1 one cycle after the read "
                                 f"(answered in 1 cycle, or the previous answer held more than one cycle; R-1 says 2)")
        n = 1
        while True:
            await FallingEdge(d.clk)
            n += 1
            if int(d.reg_rvalid.value) == 1:
                break
            if n >= 3:
                rest = limit - n
                if rest > 0:
                    await First(RisingEdge(d.reg_rvalid), Timer(rest * 10, "ns"))
                    await FallingEdge(d.clk)
                    n = self.cyc() - t
                    if int(d.reg_rvalid.value) == 1 and n <= limit:
                        break
                raise AssertionError(f"cycle {self.cyc()}: read of {reg_name(a)} issued at cycle {t} not answered "
                                     f"within {limit} cycles (reg_rvalid never 1)")
        return int(d.reg_rdata.value), n


class Ctx:
    """总线 + 模型：每个写同时作用于 DUT 和模型；每个读和模型比对。"""

    def __init__(self, dut, name):
        self.d = dut
        self.bus = Bus(dut)
        self.m = Role()
        self.name = name
        self.alias = 0x123
        self.op_edge = None
        self.op_bound = None
        self.max_busy = {"enc": 0, "dec": 0}
        self.max_busy_ratio = 0.0
        self.max_lat = 0

    async def start(self):
        d = self.d
        Clock(d.clk, 10, unit="ns").start(start_high=False)
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.reg_addr.value = 0
        d.reg_wdata.value = 0
        d.rst_n.value = 0
        await FallingEdge(d.clk)
        await self.reset(6)

    async def reset(self, n):
        d = self.d
        d.reg_read.value = 0
        d.reg_write.value = 0
        d.rst_n.value = 0
        for _ in range(n):
            await FallingEdge(d.clk)
            if int(d.reg_rvalid.value) == 1:
                raise AssertionError(f"cycle {self.bus.cyc()}: reg_rvalid=1 while rst_n=0 (R-4)")
        d.rst_n.value = 1
        await FallingEdge(d.clk)
        self.bus._quiet("reset")
        self.m.reset()
        self.op_edge = None

    async def wr(self, a, v):
        await self.bus.write(a, v)
        was = self.m.pending
        self.m.write(a, v)
        if was is None and self.m.pending is not None:
            self.op_edge = self.bus.last_write_edge
            kind, n = self.m.pending
            self.op_bound = enc_bound(n) if kind == "enc" else dec_bound(n)

    async def rd(self, a, ctx=""):
        got, n = await self.bus.read(a)
        self.max_lat = max(self.max_lat, n)
        want = self.m.read(a)
        if got != want:
            raise AssertionError(f"cycle {self.bus.cyc()}: {ctx}: {reg_name(a)} read {got:#018x}, want {want:#018x}"
                                 + _byte_diff(a, got, want))
        return got

    async def rd_raw(self, a):
        got, n = await self.bus.read(a)
        self.max_lat = max(self.max_lat, n)
        return got

    async def write_bytes(self, base, data, rng):
        pad = [rng.randint(1, 255) for _ in range(8)]       # 最后一个字里多余的字节：照写，不应被使用（§2）
        for w, v in enumerate(words_of(data, pad)):
            await self.wr(base + w, v)

    async def wait_idle(self, ctx):
        """W-2：连读 WAIT（每次不同别名）直到 busy=0，再读 STATUS；断言 E-5 / D-7 的上限。"""
        assert self.m.pending is not None, "wait_idle without an accepted operation"
        kind, n = self.m.pending
        bound = self.op_bound
        tries = (bound + 64 + 959) // 960 + 3
        for i in range(tries):
            self.alias = (self.alias * 7 + 13) % 0x20000
            v, _ = await self.bus.read(WAIT + self.alias)
            if v & 1 == 0:
                break
        else:
            raise AssertionError(f"cycle {self.bus.cyc()}: {ctx}: STATUS.busy still 1 {self.bus.cyc() - self.op_edge} "
                                 f"cycles after the {kind} of {n} bytes was accepted (bound {bound}, "
                                 f"{'E-5' if kind == 'enc' else 'D-7'})")
        elapsed = self.bus.cyc() - self.op_edge
        self.m.finish()
        want = self.m.status()
        if v != want:
            raise AssertionError(f"cycle {self.bus.cyc()}: {ctx}: WAIT answered busy=0 with STATUS {v:#x}, want {want:#x}"
                                 f" (the results must all be updated when busy clears, E-5/D-7)")
        if elapsed > bound + BUSY_SLACK:
            raise AssertionError(f"cycle {self.bus.cyc()}: {ctx}: busy cleared {elapsed} cycles after the {kind} of "
                                 f"{n} bytes was accepted, bound {bound} ({'E-5' if kind == 'enc' else 'D-7'})")
        self.max_busy[kind] = max(self.max_busy[kind], elapsed)
        self.max_busy_ratio = max(self.max_busy_ratio, elapsed / bound)
        await self.rd(STATUS, ctx + " (STATUS after the operation)")
        return elapsed

    async def check_words(self, base, nwords, ctx):
        for w in range(nwords):
            await self.rd(base + w, ctx)

    async def check_enc(self, ctx, extra=0):
        await self.rd(ENC_LEN, ctx)
        n = (self.m.enc_len + 7) // 8
        await self.check_words(ENC_DATA, min(256, n + extra), ctx)

    async def check_res(self, ctx, extra=0):
        await self.rd(RES_COUNT, ctx)
        for k in range(4):
            await self.rd(RES_LEN0 + k, ctx)
        for k in range(self.m.res_count):
            n = (self.m.res_len[k] + 7) // 8
            await self.check_words(RES_DATA + RES_WORDS_PER_SLOT * k, min(RES_WORDS_PER_SLOT, n + extra), ctx)

    async def check_counters(self, regs, ctx):
        for a in regs:
            await self.rd(a, ctx)


ALL_COUNTERS = (ENC_COUNT, GOOD_COUNT, ERR_COUNT, ERR_TRUNC_R, ERR_LONG_R, ERR_EMPTY_R, OVF_COUNT, REJ_COUNT, DEC_BYTES)


def _byte_diff(a, got, want):
    if not ((ENC_DATA <= a < ENC_DATA + 256) or (RES_DATA <= a < RES_DATA + 512)):
        return ""
    w = (a - ENC_DATA) if a < RES_DATA else (a - RES_DATA) % RES_WORDS_PER_SLOT
    for i in range(8):
        g, x = (got >> 8 * i) & 0xFF, (want >> 8 * i) & 0xFF
        if g != x:
            return f"; first differing byte: position {8 * w + i} read {g:#04x}, want {x:#04x}"
    return ""


def hexs(b, n=24):
    s = " ".join(f"{x:02x}" for x in b[:n])
    return s + (" ..." if len(b) > n else "")


async def start(dut, name):
    c = Ctx(dut, name)
    await c.start()
    await c.rd(ID, "ID after reset")
    return c


async def check_reset_values(c, ctx):
    """复位后的值（R-4）、未定义索引和只写寄存器读 0（§3）。"""
    for a in (STATUS, MODE, ENC_LEN, RES_COUNT, RES_LEN0, RES_LEN0 + 3) + ALL_COUNTERS:
        await c.rd(a, ctx)
    for a in (0x7, 0xE, 0xF, 0x19, 0x1F, 0x100, 0xFFF, 0x1080, 0x2400, 0x4100, 0x5200, 0x1FFFF,
              STICKY_CLEAR, ENC_COMMIT, DEC_GO, RES_CLEAR, TX_DATA, TX_DATA + 127, DIN_DATA, DIN_DATA + 1023,
              ENC_DATA, RES_DATA):
        await c.rd(a, ctx + " (undefined, write-only or masked index reads 0)")


# =====================================================================================================================
# ENC


@cocotb.test()
async def test_enc(dut):
    """ENC：指定类别 + 3,000 个随机包，直接模式下逐字节比对 ENC_LEN 和 ENC_DATA（与论文写法的参考编码）。"""
    c = await start(dut, "test_enc")
    await check_reset_values(c, "reset values")
    pk = cases.enc_packets()
    cats = {}
    for cat, _ in pk:
        cats[cat] = cats.get(cat, 0) + 1
    dut._log.info(f"test_enc packets by category: {cats}")
    assert cats.get("random", 0) >= 3000, f"only {cats.get('random', 0)} random packets, want >= 3000"
    for cat in cases.SPEC_CATS:
        assert cats.get(cat, 0) >= 1, f"specified category {cat} missing"
    rng = random.Random(11)
    await c.wr(MODE, 0)
    for i, (cat, p) in enumerate(pk):
        ctx = f"packet {i} ({cat}, L={len(p)}, bytes {hexs(p)})"
        await c.write_bytes(TX_DATA, p, rng)
        await c.wr(ENC_COMMIT, len(p))
        await c.wait_idle(ctx)
        await c.check_enc(ctx, extra=1 if i % 16 == 0 else 0)
        await c.rd(ENC_COUNT, ctx)
        if i % 50 == 0:
            await c.check_counters((REJ_COUNT, GOOD_COUNT, DEC_BYTES, RES_COUNT), ctx + " (direct mode: decoder idle)")
    METRICS["enc_packets"] = len(pk)
    METRICS["enc_busy_cycles_max"] = c.max_busy["enc"]
    METRICS["read_latency_cycles_max"] = c.max_lat
    dut._log.info(f"test_enc: {len(pk)} packets, busy max {c.max_busy['enc']} cycles, "
                  f"max busy/bound {c.max_busy_ratio:.3f}")


@cocotb.test()
async def test_enc__reject_mask(dut):
    """ENC（合同的拒绝假设、R-3、R-5、R-4）：L=0、L>1024、64 位全宽的 L、忙时写入的拒绝，REJ_COUNT、STATUS.rej，
    ENC_LEN / ENC_DATA 的屏蔽，以及编码中途复位后重新编码正确。"""
    c = await start(dut, "test_enc__reject_mask")
    rng = random.Random(12)
    await c.wr(MODE, 0)
    # 一个被接受的包，ENC_LEN 不为 0
    p0 = [rng.randint(0, 255) for _ in range(300)]
    await c.write_bytes(TX_DATA, p0, rng)
    await c.wr(ENC_COMMIT, len(p0))
    await c.wait_idle("first packet")
    await c.check_enc("first packet")
    # 空闲时被拒绝的 L（含 64 位全宽）：ENC_LEN、ENC_DATA、ENC_COUNT 不变，REJ_COUNT +1，STATUS.rej
    for L in (0, 1025, 1026, 2048, 0xFFFF, (1 << 32) | 1, (1 << 32) | 0x400, 1 << 63, (1 << 63) | 1, M64):
        ctx = f"ENC_COMMIT L={L:#x} (must be rejected)"
        await c.wr(ENC_COMMIT, L)
        assert c.m.pending is None
        for a in (STATUS, REJ_COUNT, ENC_COUNT, ENC_LEN):
            await c.rd(a, ctx)
        await c.check_words(ENC_DATA, 3, ctx)
        await c.wr(STICKY_CLEAR, rng.getrandbits(64))
        await c.rd(STATUS, ctx + " then STICKY_CLEAR")
    await c.check_enc("after the rejected commits: ENCBUF unchanged")
    # 边界上接受：L=1 和 L=1024
    for L in (1, 1024):
        p = [rng.randint(0, 255) for _ in range(L)]
        await c.write_bytes(TX_DATA, p, rng)
        await c.wr(ENC_COMMIT, L)
        await c.wait_idle(f"L={L}")
        await c.check_enc(f"L={L}")
    # 屏蔽（R-5）：长包后编一个短包，ENC_DATA 位置 ≥ ENC_LEN 的字节读 0（旧内容不能露出来）
    big = [0x11] * 1024
    await c.write_bytes(TX_DATA, big, rng)
    await c.wr(ENC_COMMIT, 1024)
    await c.wait_idle("1024 x 0x11")
    await c.check_enc("1024 x 0x11")
    for L in (1, 2, 5, 6, 7, 13):
        p = [rng.randint(1, 255) for _ in range(L)]
        await c.write_bytes(TX_DATA, p, rng)
        await c.wr(ENC_COMMIT, L)
        await c.wait_idle(f"short L={L} after a long one")
        await c.check_enc(f"masking: short L={L} after 1024 bytes", extra=3)
    await c.check_words(ENC_DATA, 256, "masking: every ENC_DATA word after a 3..15-byte encoding")
    # 忙时写入（R-3）：先在 DINBUF 放 02 33 00，RESBUF 存一个包
    await c.wr(DIN_DATA, 0x003302)
    await c.wr(DEC_GO, 3)
    await c.wait_idle("DEC_GO 02 33 00")
    await c.check_res("DEC_GO 02 33 00")
    p = [rng.randint(1, 255) for _ in range(1024)]
    await c.write_bytes(TX_DATA, p, rng)
    await c.wr(ENC_COMMIT, 1024)
    assert c.m.pending is not None
    rej0 = c.m.cnt[REJ_COUNT]
    busy_writes = [(TX_DATA + 127, 0x0101010101010101), (TX_DATA, 0), (MODE, 1), (ENC_COMMIT, 5), (DEC_GO, 3),
                   (RES_CLEAR, 1), (DIN_DATA, 0x004402), (TX_DATA + 64, 0)]
    for a, v in busy_writes:
        await c.wr(a, v)
    got = await c.rd_raw(STATUS)
    want = c.m.status()
    assert got & 0x7 == want & 0x7 == 0x5, (f"cycle {c.bus.cyc()}: STATUS while encoding with {len(busy_writes)} "
                                            f"rejected writes: bits[2:0] {got & 7:#x}, want busy=1 loop=0 rej=1 (0x5)")
    got = await c.rd_raw(REJ_COUNT)
    assert got == rej0 + len(busy_writes), (f"cycle {c.bus.cyc()}: REJ_COUNT {got} after {len(busy_writes)} writes "
                                            f"during busy, want {rej0 + len(busy_writes)} (R-3)")
    await c.wr(STICKY_CLEAR, 0)               # STICKY_CLEAR 忙时也接受
    got = await c.rd_raw(STATUS)
    assert got & 0x7 == 0x1, (f"cycle {c.bus.cyc()}: STATUS {got:#x} after STICKY_CLEAR during busy, "
                              f"want bits[2:0] = 0x1 (busy, rej cleared)")
    await c.wr(TX_DATA + 3, 0)                # 再被拒绝一次
    await c.wait_idle("1024 bytes with rejected writes during busy")
    await c.check_enc("encoding unchanged by the writes rejected during busy")
    await c.check_counters((REJ_COUNT, ENC_COUNT, MODE, RES_COUNT, GOOD_COUNT), "after busy rejections")
    await c.check_res("RES_CLEAR during busy rejected")
    await c.wr(DEC_GO, 3)                     # DINBUF 仍是 02 33 00
    await c.wait_idle("DEC_GO after the rejected DIN_DATA write")
    await c.check_res("DINBUF unchanged by the DIN_DATA write rejected during busy")
    # 编码中途复位（R-4）：在途的 WAIT 不应答，复位后寄存器为复位值，再编码正确
    await c.write_bytes(TX_DATA, big, rng)
    await c.wr(ENC_COMMIT, 1024)
    d = dut
    d.reg_addr.value = WAIT + 0x77
    d.reg_read.value = 1
    await FallingEdge(d.clk)
    d.reg_read.value = 0
    for _ in range(20):
        await FallingEdge(d.clk)
        assert int(d.reg_rvalid.value) == 0, f"cycle {c.bus.cyc()}: WAIT answered while busy only 20 cycles in"
    await c.reset(4)
    for _ in range(1100):
        await FallingEdge(d.clk)
        assert int(d.reg_rvalid.value) == 0, (f"cycle {c.bus.cyc()}: reg_rvalid=1 after reset for a WAIT issued "
                                              f"before it (R-4: reads in flight at reset are not answered)")
    await check_reset_values(c, "reset during an encode")
    p = [rng.randint(0, 255) for _ in range(777)]
    await c.write_bytes(TX_DATA, p, rng)
    await c.wr(ENC_COMMIT, len(p))
    await c.wait_idle("first encode after the reset")
    await c.check_enc("first encode after the reset")
    await c.check_counters((ENC_COUNT, REJ_COUNT), "after reset")


# =====================================================================================================================
# LOOP


@cocotb.test()
async def test_loop(dut):
    """LOOP：与 test_enc 相同的包，环回模式；比对 ENC_DATA、RES_COUNT、RES_LEN、RES_DATA、GOOD_COUNT、ERR_COUNT、DEC_BYTES。
    每次 RES_CLEAR 之后连编 1..4 个包（用到槽 0..3）；最后 5 个包不清：第 5 个计 OVF。"""
    c = await start(dut, "test_loop")
    pk = cases.enc_packets()
    n_random = sum(1 for cat, _ in pk if cat == "random")
    assert n_random >= 3000, f"only {n_random} random packets"
    rng = random.Random(21)
    await c.wr(MODE, 1)
    await c.rd(STATUS, "MODE=1")
    i, batch = 0, 0
    while i < len(pk):
        k = rng.randint(1, 4)
        await c.wr(RES_CLEAR, 1)
        for j in range(k):
            if i >= len(pk):
                break
            cat, p = pk[i]
            ctx = f"packet {i} ({cat}, L={len(p)}, slot {j}, bytes {hexs(p)})"
            await c.write_bytes(TX_DATA, p, rng)
            await c.wr(ENC_COMMIT, len(p))
            await c.wait_idle(ctx)
            await c.check_enc(ctx)
            await c.rd(RES_COUNT, ctx)
            await c.rd(RES_LEN0 + j, ctx)
            n = (len(p) + 7) // 8
            await c.check_words(RES_DATA + RES_WORDS_PER_SLOT * j, n + (1 if n < 128 and i % 8 == 0 else 0), ctx)
            await c.check_counters((GOOD_COUNT, ERR_COUNT, DEC_BYTES), ctx)
            i += 1
        if batch % 8 == 0:
            await c.check_res(f"batch {batch}: every slot re-read at its end")
            await c.check_counters(ALL_COUNTERS, f"batch {batch}")
        batch += 1
    # 满了之后的包计 OVF（D-6）
    await c.wr(RES_CLEAR, 1)
    for j in range(6):
        p = [rng.randint(0, 255) for _ in range(rng.randint(1, 200))]
        await c.write_bytes(TX_DATA, p, rng)
        await c.wr(ENC_COMMIT, len(p))
        await c.wait_idle(f"overflow packet {j}")
        await c.check_enc(f"overflow packet {j}")
        await c.check_counters((RES_COUNT, GOOD_COUNT, OVF_COUNT), f"loop overflow packet {j}")
    await c.check_res("loop: 4 slots kept after 2 overflowed packets")
    await c.rd(STATUS, "loop: ovf and res_full")
    METRICS["loop_packets"] = len(pk)
    METRICS["loop_busy_cycles_max"] = c.max_busy["enc"]


# =====================================================================================================================
# DEC_DIRECT


async def run_stream(c, s, ctx, rng, clear=True, extra=0):
    if clear:
        await c.wr(STICKY_CLEAR, 0)
        await c.wr(RES_CLEAR, 1)
    await c.write_bytes(DIN_DATA, s, rng)
    await c.wr(DEC_GO, len(s))
    assert c.m.pending is not None, ctx + ": DEC_GO not accepted by the model"
    await c.wait_idle(ctx)
    await c.check_res(ctx, extra=extra)
    await c.check_counters(ALL_COUNTERS, ctx)


@cocotb.test()
async def test_dec_direct(dut):
    """DEC_DIRECT：直接模式下的合法流：两种 254 结尾写法、包间多余的 00、一次 GO 多包、1024 字节边界。"""
    c = await start(dut, "test_dec_direct")
    rng = random.Random(31)
    ds = cases.direct_streams()
    cats = {}
    for cat, _, _ in ds:
        cats[cat] = cats.get(cat, 0) + 1
    dut._log.info(f"test_dec_direct streams by category: {cats}")
    for need in ("end254_paper", "end254_short", "extra_zeros", "multi"):
        assert cats.get(need, 0) >= 4, f"category {need} has {cats.get(need, 0)} streams"
    await c.wr(MODE, 0)
    for i, (cat, s, pk) in enumerate(ds):
        ctx = f"stream {i} ({cat}, {len(s)} bytes, {len(pk)} packets of {[len(p) for p in pk]}, bytes {hexs(s)})"
        await run_stream(c, s, ctx, rng, extra=1 if i % 4 == 0 else 0)
        assert c.m.res_count == len(pk)
    METRICS["dec_direct_streams"] = len(ds)
    METRICS["dec_busy_cycles_max"] = c.max_busy["dec"]


@cocotb.test()
async def test_dec_direct__split_ovf(dut):
    """DEC_DIRECT（D-1、D-8、D-9、R-3）：一个包拆在两次（三次）DEC_GO 里、STATUS.in_frame；RES_CLEAR 和写 MODE
    复位分帧；一次 GO 超过 4 个正确包时 OVF_COUNT 和 STATUS.ovf/res_full；DEC_GO 的拒绝（N=0、N>8192、64 位全宽、环回模式）。"""
    c = await start(dut, "test_dec_direct__split_ovf")
    rng = random.Random(32)
    await c.wr(MODE, 0)
    # 拆在两次 GO 里
    splits = 0
    for i in range(40):
        pk = [cases._good(rng, rng.choice((20, 300, 1024))) for _ in range(rng.randint(1, 3))]
        s = []
        for p in pk:
            s += cases._zeros(rng, 1) + (encode(p) if rng.random() < 0.5 else cases.encode_short(p))
        nparts = 2 if i < 30 else 3
        cuts = sorted(rng.sample(range(1, len(s)), min(nparts - 1, len(s) - 1)))
        if i % 10 == 9:
            cuts = [len(s) - 1]                     # 停在结束包的 00 之前
        await c.wr(STICKY_CLEAR, 0)
        await c.wr(RES_CLEAR, 1)
        prev = 0
        for j, cut in enumerate(cuts + [len(s)]):
            part = s[prev:cut]
            ctx = f"split stream {i} part {j} (bytes {prev}..{cut - 1} of {len(s)}, packets {[len(p) for p in pk]})"
            await c.write_bytes(DIN_DATA, part, rng)
            await c.wr(DEC_GO, len(part))
            await c.wait_idle(ctx)
            await c.check_res(ctx)
            await c.check_counters((GOOD_COUNT, ERR_COUNT, DEC_BYTES), ctx)
            prev = cut
            splits += 1
        assert c.m.res_count == len(pk) and c.m.cnt[ERR_COUNT] == 0
    # 包进行中写 MODE / RES_CLEAR：分帧复位，进行中的包丢掉、不计好包也不计错（D-8）
    for a in (MODE, RES_CLEAR, MODE, RES_CLEAR):
        p = [rng.randint(1, 255) for _ in range(40)]
        e = encode(p)
        await run_stream(c, e[:20], f"D-8: first 20 bytes before writing {reg_name(a)}", rng)
        assert c.m.dec.in_frame
        await c.wr(a, 0)
        await c.rd(STATUS, f"D-8: in_frame cleared by writing {reg_name(a)}")
        q = [rng.randint(0, 255) for _ in range(30)]
        await run_stream(c, encode(q), f"D-8: a fresh packet after writing {reg_name(a)}", rng, clear=False)
        await run_stream(c, e[20:], f"D-8: the rest of the dropped packet after writing {reg_name(a)}", rng,
                         clear=False)
    # 溢出（D-9）
    for cat, s, pk in cases.overflow_streams():
        await run_stream(c, s, f"{cat}: {len(pk)} good packets in one GO", rng)
        await c.rd(STATUS, cat)
    q = [rng.randint(0, 255) for _ in range(50)]
    await run_stream(c, encode(q), "after the overflow: RES_CLEAR then a good packet is stored", rng)
    # DEC_GO 的拒绝（R-3）
    for N in (0, 8193, 0x10000, (1 << 32) | 1, (1 << 32) | 3, M64):
        await c.wr(DEC_GO, N)
        assert c.m.pending is None
        await c.check_counters((REJ_COUNT, DEC_BYTES, RES_COUNT), f"DEC_GO N={N:#x} (must be rejected)")
        await c.rd(STATUS, f"DEC_GO N={N:#x}")
        await c.wr(STICKY_CLEAR, 0)
    await c.wr(MODE, 1)
    await c.wr(DEC_GO, 3)
    assert c.m.pending is None
    await c.check_counters((REJ_COUNT, DEC_BYTES), "DEC_GO in loop mode (must be rejected)")
    await c.rd(STATUS, "DEC_GO in loop mode")
    await c.wr(MODE, 0)
    # N = 8192：整个 DINBUF
    pk = [[rng.randint(1, 255) for _ in range(1024)] for _ in range(4)]
    s = sum((encode(p) for p in pk), [])
    s += [0] * (8192 - len(s))
    await run_stream(c, s, "N=8192: 4 packets of 1024 nonzero bytes then zeros", rng)
    METRICS["dec_split_gos"] = splits


# =====================================================================================================================
# ERR


def _special_err_streams(rng):
    """截断坏包的部分字节写进了槽，之后紧跟一个更短的好包：读到好包长度之外的字都要是 0。"""
    out = []
    for npre in range(4):
        pre = [cases._good(rng, 100) for _ in range(npre)]
        s = sum((encode(p) for p in pre), [])
        bad = [0xFF] + [rng.randint(1, 255) for _ in range(200)] + [0]        # 截断，200 字节已还原
        q = [rng.randint(1, 255) for _ in range(3)]
        out.append((f"trunc_then_short_good_slot{npre}", s + bad + encode(q), 26))
        longf = [0xFF] + [0x5A] * 254
        longf = longf * 6 + [0]                                              # 过长，1524 字节
        out.append((f"long_after_{npre}_good", s + longf + encode(q), 2))
    out.append(("user_example_03_11_00_22_00", [0x03, 0x11, 0x00, 0x22, 0x00], 0))
    out.append(("spec_03_11_00_02_22_00", [0x03, 0x11, 0x00, 0x02, 0x22, 0x00], 1))
    out.append(("spec_00_00_01_00_02_33_00", [0, 0, 1, 0, 2, 0x33, 0], 1))
    out.append(("ones_1026_long", [1] * 1026 + [0] + encode([7]), 1))
    out.append(("ones_1025_good_boundary", [1] * 1025 + [0] + encode([7]), 1))
    return out


@cocotb.test()
async def test_err(dut):
    """ERR：≥100 条坏流（截断、过长、空包，三类都有，含多余 00、坏包后紧跟好包、RES_COUNT 为 0..3 时的坏包）：
    ERR_COUNT、ERR_TRUNC/LONG/EMPTY、STATUS.err 和 last_err、坏包不进结果、已存的槽不变、之后的好包完整读出。"""
    c = await start(dut, "test_err")
    rng = random.Random(41)
    bs = cases.bad_streams()
    by_cls = {}
    for b in bs:
        by_cls[b["cls"]] = by_cls.get(b["cls"], 0) + 1
    dut._log.info(f"test_err streams by class: {by_cls} (1 trunc, 2 long, 3 empty)")
    assert len(bs) >= 100, f"only {len(bs)} bad streams"
    for cls in (ERR_TRUNC, ERR_LONG, ERR_EMPTY):
        assert by_cls.get(cls, 0) >= 50, f"class {cls}: {by_cls.get(cls, 0)} streams"
    await c.wr(MODE, 0)
    bad_frames = 0
    for i, b in enumerate(bs):
        s = b["stream"]
        ctx = (f"bad stream {i} (class {b['cls']}, {b['kind']}, {len(s)} bytes, {b['prefix_good']} good before, "
               f"{'a good packet after' if b['follow_good'] else 'nothing after'}, bytes {hexs(s)})")
        e0 = c.m.cnt[ERR_COUNT]
        await run_stream(c, s, ctx, rng, extra=1)
        assert c.m.cnt[ERR_COUNT] - e0 == b["n_bad"]
        bad_frames += b["n_bad"]
    for name, s, extra in _special_err_streams(rng):
        await run_stream(c, s, f"{name} ({len(s)} bytes, frames {[(e, len(d)) for e, d in decode_stream(s)]})",
                         rng, extra=extra)
    # 不清 RES 的连续坏流：重新同步跨 GO 也成立
    await c.wr(RES_CLEAR, 1)
    for i in range(8):
        b = bs[i * 7]
        await run_stream(c, b["stream"], f"chained bad stream {i * 7} without RES_CLEAR ({b['kind']})", rng,
                         clear=False)
    METRICS["err_streams"] = len(bs)
    METRICS["err_bad_frames"] = bad_frames
