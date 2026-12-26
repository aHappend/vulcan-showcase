"""irq_ctrl 的 cocotb 测试（Verifier 独立编写，依据合同 v1 与 spec/architecture.md）。

每个测试只通过顶层端口驱动；每拍的 reg_rvalid、每次应答的 reg_rdata 都与 irq_model 逐拍比较（A-1：选通拍 +8 应答），
关键结论再用不依赖模型的字面期望断言一次。
"""

import random

import cocotb

from irq_bench import Bench, expect, status_str, describe
from irq_model import (
    MASK32, MASK64, ID_VALUE, IDX_ID, IDX_BUS_ADDR, IDX_BUS_SIZE, IDX_BUS_DATA, IDX_IRQ_LINES,
    IDX_IRQ_STATUS, IDX_BUS_COUNT, NUM_INDEX, ST_MSIP, ST_MTIP, ST_MEIP, SRC_MASK,
    A_MSIP, A_MTIMECMP, A_MTIMECMP_HI, A_MTIME, A_MTIME_HI, A_PENDING, A_ENABLE, A_THRESHOLD, A_CLAIM,
    CLINT_BASE, PLIC_BASE, a_prio, select_claim,
)

METRICS = {}


async def boot(dut, n=4):
    b = Bench(dut)
    await b.start()
    await b.reset(n)
    b.R = b.t          # 复位后 rst_n 为高的第一拍（A-7 的 R）
    return b


async def stream_status(b, n):
    """从下一拍起连续 n 拍每拍读一次 IRQ_STATUS（A-1 允许每拍都读）。"""
    return [await b.rd(IDX_IRQ_STATUS) for _ in range(n)]


def check_bit_edge(reads, bit, t_change, before, after, what):
    """reads 覆盖 t_change 前后；该位在 t < t_change 时为 before，t >= t_change 时为 after。"""
    ticks = [r.t for r in reads]
    assert min(ticks) <= t_change - 1 and max(ticks) >= t_change, \
        f"台架自身错误：{what} 的读没有覆盖拍 {t_change} 前后（{min(ticks)}..{max(ticks)}）"
    for r in reads:
        want = after if r.t >= t_change else before
        got = 1 if (r.got & bit) else 0
        assert got == want, (f"{what}：拍 {r.t} 读到 IRQ_STATUS={status_str(r.got)}，该位期望 {want}"
                             f"（spec：从拍 {t_change} 起为 {after}，之前为 {before}）")


async def write_then_status(b, addr, data, size=4, n=12):
    """BUS_DATA 写（选通拍 T），随后拍 T+1..T+n 每拍读 IRQ_STATUS。
    返回 (T, reads, pre)：pre 是拍 T 的 IRQ_STATUS（写之前的值；它本身也被每次读与模型比较）。"""
    await b.setup(addr, size)
    await b.wait_free()
    T = b.t
    pre = b.m.irq_status()
    await b.wr(IDX_BUS_DATA, data)
    reads = await stream_status(b, n)
    await b.drain()
    return T, reads, pre


def bit(v, mask):
    return 1 if v & mask else 0


async def plic_init(b, prio=None, en=SRC_MASK, thr=0):
    if prio is None:
        prio = {i: 1 for i in range(1, 17)}
    for i, p in prio.items():
        await b.bus_wr(a_prio(i), p)
    await b.bus_wr(A_ENABLE, en)
    await b.bus_wr(A_THRESHOLD, thr)


async def plic_clear(b):
    """线全低，全部使能，优先级 1；反复 claim 直到 0，再 complete 1..16：待处理与在服务全部清零。"""
    await b.lines(0)
    await plic_init(b)
    await b.settle()
    for _ in range(18):
        r = await b.bus_rd(A_CLAIM)
        await b.drain()
        if r.got == 0:
            break
    for i in range(1, 17):
        await b.bus_wr(A_CLAIM, i)
    await b.settle()
    assert b.m.pend == 0 and b.m.insvc == 0, "台架自身错误：plic_clear 之后模型仍有待处理或在服务的源"


# =====================================================================================
@cocotb.test()
async def test_regmap(dut):
    """REGMAP：softreg 寄存器表、8 拍应答（每拍连读也成立）、未定义索引、A-2..A-8。"""
    b = await boot(dut)
    m = b.m

    # 1) 复位后各寄存器，每拍连读
    rs = [await b.rd(i) for i in (IDX_ID, IDX_BUS_ADDR, IDX_BUS_SIZE, IDX_IRQ_LINES, IDX_IRQ_STATUS,
                                  IDX_BUS_COUNT, 7, NUM_INDEX - 1)]
    await b.drain()
    for r, want in zip(rs, (ID_VALUE, 0, 4, 0, 0, 0, 0, 0)):
        expect(r, want, "复位后 softreg 寄存器（spec §3）")

    # 2) BUS_ADDR：[31:0] 存，[63:32] 丢；写在 T，T+1 起读到，读在 T 看不到 T 的写
    r0 = await b.rd(IDX_BUS_ADDR)
    await b.wr(IDX_BUS_ADDR, 0xDEAD_BEEF_8765_4321)
    r1 = await b.rd(IDX_BUS_ADDR)
    r2 = await b.rd(IDX_BUS_ADDR)
    await b.wr(IDX_BUS_ADDR, MASK64)
    r3 = await b.rd(IDX_BUS_ADDR)
    await b.drain()
    expect(r0, 0, "BUS_ADDR 写之前")
    expect(r1, 0x8765_4321, "BUS_ADDR 写后下一拍读（A-2/A-3），[63:32] 丢弃")
    expect(r2, 0x8765_4321, "BUS_ADDR 保持")
    expect(r3, 0xFFFF_FFFF, "BUS_ADDR 写全 1 读回 [31:0]")

    # 3) BUS_SIZE：存 [3:0]
    for v, want in ((0xFFFF_FFFF_FFFF_FFF3, 3), (0x18, 8), (0xF, 0xF), (4, 4)):
        await b.wr(IDX_BUS_SIZE, v)
        r = await b.rd(IDX_BUS_SIZE)
        await b.drain()
        expect(r, want, f"BUS_SIZE 写 {v:#x}")

    # 4) 只读寄存器写入无效
    await b.wr(IDX_ID, 0x1234)
    await b.wr(IDX_IRQ_STATUS, MASK64)
    await b.wr(IDX_BUS_COUNT, 0x5555)
    rs = [await b.rd(i) for i in (IDX_ID, IDX_IRQ_STATUS, IDX_BUS_COUNT)]
    await b.drain()
    expect(rs[0], ID_VALUE, "ID 写入无效")
    expect(rs[1], 0, "IRQ_STATUS 写入无效")
    expect(rs[2], 0, "BUS_COUNT 写入无效")

    # 5) 未定义索引：写全 1 后读 0；18 位全部译码，别名索引写入不影响已定义寄存器
    await b.wr(IDX_BUS_ADDR, 0x0200_0000)
    await b.wr(IDX_IRQ_LINES, 0x0000_0000_0000_0AA4)
    rng = random.Random(1)
    undef = [7, 8, 15, 16, 31, 32, 63, 64, 255, 256, 0x1000, 0x10000, 0x20000, 0x3FFFE, 0x3FFFF]
    undef += list(range(0x1FF00, 0x1FF09))
    for k in range(3, 18):
        undef += [IDX_BUS_ADDR | (1 << k), IDX_BUS_SIZE | (1 << k), IDX_BUS_DATA | (1 << k),
                  IDX_IRQ_LINES | (1 << k), IDX_BUS_COUNT | (1 << k)]
    undef += [rng.randrange(7, NUM_INDEX) for _ in range(60)]
    for i in undef:
        await b.wr(i, MASK64)
    reads = [await b.rd(i) for i in undef]
    after = [await b.rd(i) for i in (IDX_BUS_ADDR, IDX_BUS_SIZE, IDX_IRQ_LINES, IDX_BUS_COUNT, IDX_ID)]
    await b.drain()
    for r in reads:
        expect(r, 0, "未定义索引读 0")
    for r, want in zip(after, (0x0200_0000, 4, 0x0AA4, 0, ID_VALUE)):
        expect(r, want, "写未定义（别名）索引之后已定义寄存器不变")

    # 6) BUS_COUNT 与 A-6：msip=1；在 T 写 msip=0，T+1..T+7 每拍写 msip=0（丢弃）... 这里先确认 msip=1
    await b.lines(0)
    await b.bus_wr(A_MSIP, 1)
    c0 = await b.rd(IDX_BUS_COUNT)
    await b.wait_free()
    T = b.t
    await b.wr(IDX_BUS_DATA, 1)                       # 执行（msip 仍 1）
    for _ in range(7):
        await b.wr(IDX_BUS_DATA, 0)                   # T+1..T+7：丢弃
    assert b.t == T + 8
    r_ms = await b.rd(IDX_BUS_DATA)                   # T+8：执行，读 msip
    c1 = await b.rd(IDX_BUS_COUNT)                    # T+9：计入 2 次
    await b.drain()
    expect(c0, 1, "BUS_COUNT 计入 1 次 BUS_DATA 写")
    expect(r_ms, 1, "A-6：占用期 T+1..T+7 的 BUS_DATA 写被丢弃，msip 仍为 1")
    expect(c1, 3, "A-6：被丢弃的访问不计入 BUS_COUNT")

    # 7) 丢弃不延长占用期；每拍连读 BUS_DATA：只有 T、T+8、T+16 … 执行，其余读回 0
    await b.wait_free()
    T = b.t
    rs = [await b.rd(IDX_BUS_DATA) for _ in range(25)]
    c2 = await b.rd(IDX_BUS_COUNT)
    await b.drain()
    for r in rs:
        k = r.t - T
        want = 1 if k % 8 == 0 else 0
        expect(r, want, f"A-6：每拍连读 BUS_DATA（msip=1），T+{k} 选通的读{'执行' if want else '被丢弃'}")
    expect(c2, 3 + 4, "每拍连读 25 次只执行 4 次（T, T+8, T+16, T+24）")
    await b.wait_free()
    T = b.t
    await b.rd(IDX_BUS_DATA)                           # T 执行
    await b.idle(2)
    rdrop = await b.rd(IDX_BUS_DATA)                   # T+3 丢弃
    await b.idle(4)
    assert b.t == T + 8
    rnext = await b.rd(IDX_BUS_DATA)                   # T+8：不受 T+3 的丢弃影响
    await b.drain()
    expect(rdrop, 0, "A-6：T+3 的 BUS_DATA 读被丢弃读 0")
    expect(rnext, 1, "A-6：被丢弃的访问不延长占用期，T+8 的读正常执行")

    # 8) A-4：BUS_ADDR/BUS_SIZE 在 T-1 写，T 的 BUS_DATA 用新值
    await b.bus_wr(A_MTIMECMP, 0x0123_4567_89AB_CDEF, size=8)
    await b.wait_free()
    await b.wr(IDX_BUS_ADDR, A_MTIMECMP_HI)
    await b.wr(IDX_BUS_SIZE, 4)
    r_hi = await b.rd(IDX_BUS_DATA)
    await b.wait_free()
    await b.wr(IDX_BUS_ADDR, A_MTIMECMP)
    await b.wr(IDX_BUS_SIZE, 8)
    r_64 = await b.rd(IDX_BUS_DATA)
    await b.drain()
    expect(r_hi, 0x0123_4567, "A-4/A-5：前一拍写的 BUS_ADDR/BUS_SIZE 生效，4 字节读 [63:32]=0")
    expect(r_64, 0x0123_4567_89AB_CDEF, "A-5：8 字节读放在 [63:0]")

    # 9) A-5：4 字节写只取 [31:0]
    await b.bus_wr(A_MTIMECMP, 0xDEAD_BEEF_1111_2222, size=4)
    r = await b.bus_rd(A_MTIMECMP, size=8)
    await b.drain()
    expect(r, 0x0123_4567_1111_2222, "A-5：4 字节写忽略 wdata[63:32]，另一半不变")

    # 10) A-8：非法宽度、未对齐、窗口外、PLIC 的 8 字节访问：读 0、写无效、仍计数
    c_before = m.bus_count
    for sz in (0, 1, 2, 3, 5, 6, 7, 9, 10, 11, 12, 13, 14, 15):
        r = await b.bus_rd(A_MSIP, size=sz)
        await b.bus_wr(A_MSIP, 0, size=sz)
        await b.drain()
        expect(r, 0, f"A-8：BUS_SIZE={sz} 的读")
    r = await b.bus_rd(A_MSIP, size=4)
    await b.drain()
    expect(r, 1, "A-8：非法宽度的写 msip=0 无效")
    for a, sz in ((A_MSIP + 1, 4), (A_MSIP + 2, 4), (A_MSIP + 3, 4), (A_MTIME_HI, 8), (A_MTIMECMP + 4, 8),
                  (A_MTIME + 2, 8), (A_MTIMECMP + 1, 4)):
        r = await b.bus_rd(a, size=sz)
        await b.bus_wr(a, 0, size=sz)
        await b.drain()
        expect(r, 0, f"A-8：未对齐 {a:#x}/{sz}")
    r1 = await b.bus_rd(A_MSIP)
    r2 = await b.bus_rd(A_MTIMECMP, size=8)
    await b.drain()
    expect(r1, 1, "A-8：未对齐写不改 msip")
    expect(r2, 0x0123_4567_1111_2222, "A-8：未对齐写不改 mtimecmp")
    for a in (0x0, 0x01FF_FFFC, 0x01FF_FFF8, 0x0201_0000, 0x0BFF_FFFC, 0x1000_0000, 0xFFFF_FFF8, 0x8200_0000,
              0x0A00_0000, 0x1C00_0000):
        for sz in (4, 8):
            r = await b.bus_rd(a, size=sz)
            await b.bus_wr(a, MASK64, size=sz)
            await b.drain()
            expect(r, 0, f"A-8：窗口外 {a:#x}/{sz}")
    # PLIC 的 8 字节访问：不 claim、不 complete、不写（先清掉第 5 步线 0xAA4 留下的待处理）
    await plic_clear(b)
    await plic_init(b, prio={5: 3}, en=1 << 5, thr=1)
    await b.lines(1 << 5)
    await b.settle()
    r8 = await b.bus_rd(A_THRESHOLD, size=8)           # 0x0C20_0000 按 8 对齐：含 claim 寄存器
    await b.bus_wr(A_THRESHOLD, (5 << 32) | 6, size=8)
    r8p = await b.bus_rd(A_PENDING, size=8)
    rp = await b.bus_rd(A_PENDING)
    rt = await b.bus_rd(A_THRESHOLD)
    rc = await b.bus_rd(A_CLAIM)
    await b.drain()
    expect(r8, 0, "A-8：PLIC 8 字节读 0x0C200000 读 0")
    expect(r8p, 0, "A-8：PLIC 8 字节读 pending 读 0")
    expect(rp, 1 << 5, "A-8：PLIC 8 字节读不 claim，源 5 仍待处理")
    expect(rt, 1, "A-8：PLIC 8 字节写不改阈值")
    expect(rc, 5, "A-8 之后 claim 仍得到源 5")
    c_after = await b.rd(IDX_BUS_COUNT)
    await b.drain()
    assert c_after.got > c_before, f"非法访问应计入 BUS_COUNT：{c_before} -> {c_after.got}"

    # 11) A-6 的被丢弃 claim 不产生副作用
    await b.bus_wr(A_CLAIM, 5)                          # complete 5，线仍高 → 重新待处理
    await b.settle()
    await b.setup(A_CLAIM, 4)
    await b.wait_free()
    await b.bus_wr(a_prio(5), 3)                         # 执行，占用 T+1..T+7
    await b.wr(IDX_BUS_ADDR, A_CLAIM)
    rdc = await b.rd(IDX_BUS_DATA)                       # 落在占用期：丢弃
    rc2 = await b.bus_rd(A_CLAIM)
    await b.drain()
    expect(rdc, 0, "A-6：占用期内的 claim 读被丢弃读 0")
    expect(rc2, 5, "A-6：被丢弃的 claim 不 claim，下一次 claim 得到 5")

    # 12) 随机寄存器流量（含每拍连读、占用期内访问），全部与模型逐拍比较
    rng = random.Random(12)
    await b.lines(0)
    addrs = [A_MSIP, A_MTIMECMP, A_MTIMECMP_HI, A_MTIME, A_MTIME_HI, A_PENDING, A_ENABLE, A_THRESHOLD,
             a_prio(rng.randrange(0, 17)), CLINT_BASE + 0x4008, PLIC_BASE + 0x44, 0x0]
    for _ in range(4000):
        x = rng.random()
        if x < 0.35:
            await b.rd(rng.choice((IDX_ID, IDX_BUS_ADDR, IDX_BUS_SIZE, IDX_IRQ_LINES, IDX_IRQ_STATUS,
                                   IDX_BUS_COUNT, rng.randrange(7, NUM_INDEX))))
        elif x < 0.50:
            await b.rd(IDX_BUS_DATA)
        elif x < 0.60:
            await b.wr(IDX_BUS_ADDR, rng.choice(addrs))
        elif x < 0.65:
            await b.wr(IDX_BUS_SIZE, rng.choice((4, 4, 8, 8, 2, 0)))
        elif x < 0.72:
            v = rng.getrandbits(64)
            if m.bus_addr in (A_MTIME, A_MTIME_HI):
                v &= 0x0000_FFFF_0000_FFFF
            await b.wr(IDX_BUS_DATA, v)
        elif x < 0.77:
            await b.wr(IDX_IRQ_LINES, rng.getrandbits(64))
        elif x < 0.80:
            await b.wr(rng.choice((IDX_ID, IDX_IRQ_STATUS, IDX_BUS_COUNT, rng.randrange(7, NUM_INDEX))),
                       rng.getrandbits(64))
        else:
            await b.idle(rng.randrange(1, 10))
    await b.drain()
    b.finish()


# =====================================================================================
@cocotb.test()
async def test_clint(dut):
    """CLINT：SiFive 布局、msip 只 bit 0、64 位寄存器的 8/4 字节访问、其他偏移读 0 写无效。"""
    b = await boot(dut)

    # msip
    for v, want in ((0xFFFF_FFFF, 1), (0x2, 0), (0x8000_0001, 1), (0, 0)):
        await b.bus_wr(A_MSIP, v)
        r = await b.bus_rd(A_MSIP)
        await b.drain()
        expect(r, want, f"msip 写 {v:#x}（只有 bit 0 可写）")
    # msip 偏移上的 8 字节访问 = {reg32(0x4)=0, msip}
    await b.bus_wr(A_MSIP, MASK64, size=8)
    r = await b.bus_rd(A_MSIP, size=8)
    await b.drain()
    expect(r, 1, "msip 偏移的 8 字节读 = {0, msip}")

    # mtimecmp：复位全 1；8 字节、4 字节两半
    r = await b.bus_rd(A_MTIMECMP, size=8)
    await b.drain()
    expect(r, MASK64, "mtimecmp 复位值全 1")
    await b.bus_wr(A_MTIMECMP, 0x0123_4567_89AB_CDEF, size=8)
    rs = [await b.bus_rd(A_MTIMECMP, size=8), await b.bus_rd(A_MTIMECMP), await b.bus_rd(A_MTIMECMP_HI)]
    await b.drain()
    for r, want in zip(rs, (0x0123_4567_89AB_CDEF, 0x89AB_CDEF, 0x0123_4567)):
        expect(r, want, "mtimecmp 8 字节写后读")
    await b.bus_wr(A_MTIMECMP, 0x1111_1111)
    r1 = await b.bus_rd(A_MTIMECMP, size=8)
    await b.bus_wr(A_MTIMECMP_HI, 0x2222_2222)
    r2 = await b.bus_rd(A_MTIMECMP, size=8)
    await b.drain()
    expect(r1, 0x0123_4567_1111_1111, "mtimecmp 低半 4 字节写")
    expect(r2, 0x2222_2222_1111_1111, "mtimecmp 高半 4 字节写")

    # mtime：8 字节写 W（选通拍 T），在 T' 选通的读得 W + (T' - T - 1)（A-10 推论）
    W = 0x0000_0123_4567_0000
    await b.setup(A_MTIME, 8)
    await b.wait_free()
    T = b.t
    await b.wr(IDX_BUS_DATA, W)
    r64 = await b.bus_rd(A_MTIME, size=8)
    rlo = await b.bus_rd(A_MTIME, size=4)
    rhi = await b.bus_rd(A_MTIME_HI, size=4)
    await b.drain()
    expect(r64, W + (r64.t - T - 1), "mtime 8 字节写后 8 字节读")
    expect(rlo, (W + (rlo.t - T - 1)) & MASK32, "mtime 低 32 位 4 字节读")
    expect(rhi, (W + (rhi.t - T - 1)) >> 32, "mtime 高 32 位 4 字节读")
    # mtime 8 字节读在 0xBFF8 = {reg(0xBFFC), reg(0xBFF8)}：两半一致（同一拍）
    r = await b.bus_rd(A_MTIME, size=8)
    await b.drain()
    expect(r, W + (r.t - T - 1), "mtime 8 字节读两半取自同一拍")

    # 其他偏移：读 0，写入无效（含 hart 1 的 msip/mtimecmp、mtime 前后的字）
    others = [0x4, 0x8, 0xC, 0xFFC, 0x1000, 0x3FF8, 0x3FFC, 0x4008, 0x400C, 0x4010, 0x7FF8, 0x8000, 0xBFF0,
              0xBFF4, 0xC000, 0xC004, 0xFFF8, 0xFFFC]
    rng = random.Random(3)
    while len(others) < 60:
        o = rng.randrange(0, 0x10000, 4)
        if o not in (0x0, 0x4000, 0x4004, 0xBFF8, 0xBFFC) and o not in others:
            others.append(o)
    await b.bus_wr(A_MSIP, 1)
    for o in others:
        await b.bus_wr(CLINT_BASE + o, MASK32, size=4)
    reads = [await b.bus_rd(CLINT_BASE + o) for o in others]
    for o in (0x8, 0x3FF8, 0x4008, 0xBFF0, 0xC000, 0xFFF8):
        await b.bus_wr(CLINT_BASE + o, MASK64, size=8)
        reads.append(await b.bus_rd(CLINT_BASE + o, size=8))
    rs = [await b.bus_rd(A_MSIP), await b.bus_rd(A_MTIMECMP, size=8), await b.bus_rd(A_MTIME, size=8)]
    await b.drain()
    for r in reads:
        expect(r, 0, "CLINT 窗口内其他偏移读 0")
    expect(rs[0], 1, "写其他偏移不改 msip")
    expect(rs[1], 0x2222_2222_1111_1111, "写其他偏移不改 mtimecmp")
    expect(rs[2], W + (rs[2].t - T - 1), "写其他偏移不改 mtime（继续从 W 计数）")

    # 窗口只有 64 KiB：0x0201_xxxx（含 msip/mtimecmp/mtime 的 64 KiB 别名）和 0x01FF_xxxx 读 0、写无效
    outside = [(0x0201_0000, 4), (0x0201_4000, 8), (0x0201_BFF8, 8), (0x0201_BFFC, 4), (0x0202_0000, 4),
               (0x0204_BFF8, 8), (0x0280_0000, 4), (0x01FF_FFFC, 4), (0x01FF_BFF8, 8), (0x0300_0000, 4)]
    reads = []
    for a, sz in outside:
        reads.append(await b.bus_rd(a, size=sz))
        await b.bus_wr(a, 0 if a % 0x10000 == 0 else 0x5A5A_5A5A_5A5A_5A5A, size=sz)
    rs = [await b.bus_rd(A_MSIP), await b.bus_rd(A_MTIMECMP, size=8), await b.bus_rd(A_MTIME, size=8)]
    await b.drain()
    for r in reads:
        expect(r, 0, "CLINT 窗口（64 KiB）之外读 0")
    expect(rs[0], 1, "写 CLINT 窗口之外不改 msip")
    expect(rs[1], 0x2222_2222_1111_1111, "写 CLINT 窗口之外不改 mtimecmp")
    expect(rs[2], W + (rs[2].t - T - 1), "写 CLINT 窗口之外不改 mtime")
    b.finish()


# =====================================================================================
@cocotb.test()
async def test_mtime(dut):
    """MTIME：每拍加 1（相隔 K 拍的两次 64 位读恰好差 K），写整个或一半后从写入值继续，64 位回绕。"""
    b = await boot(dut)

    # 复位后从 0 走：在拍 T 选通的 64 位读得 mtime(T+2) = T+2-R
    r = await b.bus_rd(A_MTIME, size=8)
    await b.drain()
    expect(r, r.t + 2 - b.R, "复位后 mtime 从 0 计数（A-11）")

    # 相隔 K 拍的两次 64 位读恰好差 K
    for K in (8, 9, 10, 15, 16, 31, 100, 1000, 4097, 70001):
        await b.setup(A_MTIME, 8)
        await b.wait_free()
        r1 = await b.rd(IDX_BUS_DATA)
        if K > 40:
            await b.skip(K - 1)
        else:
            await b.idle(K - 1)
        r2 = await b.rd(IDX_BUS_DATA)
        await b.drain()
        assert r2.t - r1.t == K, "台架自身错误：读间隔"
        assert (r2.got - r1.got) & MASK64 == K, \
            f"相隔 {K} 拍（选通拍 {r1.t}、{r2.t}）的两次 64 位 mtime 读差 {(r2.got - r1.got) & MASK64}，期望 {K}"
    # 低 32 位 4 字节读也每拍加 1
    await b.setup(A_MTIME, 4)
    await b.wait_free()
    r1 = await b.rd(IDX_BUS_DATA)
    await b.idle(11)
    r2 = await b.rd(IDX_BUS_DATA)
    await b.drain()
    assert (r2.got - r1.got) & MASK32 == 12, f"相隔 12 拍的 mtime 低 32 位读差 {(r2.got - r1.got) & MASK32}，期望 12"

    async def write_mtime(v, addr=A_MTIME, size=8):
        await b.setup(addr, size)
        await b.wait_free()
        T = b.t
        await b.wr(IDX_BUS_DATA, v)
        return T

    # 8 字节写后：T' = T+8, T+9, T+20 选通的读得 W + (T' - T - 1)
    for W in (0x0000_0000_0000_1000, 0x1234_5678_9ABC_DEF0, 0x7FFF_FFFF_FFFF_FFF0):
        for gap in (8, 9, 20):
            T = await write_mtime(W)
            await b.setup(A_MTIME, 8)
            while b.t < T + gap:
                await b.cycle()
            r = await b.rd(IDX_BUS_DATA)
            await b.drain()
            assert r.t == T + gap
            expect(r, (W + gap - 1) & MASK64, f"A-10：mtime 8 字节写 {W:#x} 后第 {gap} 拍选通的读")

    # 低半写：mtime(T+3) = {mtime(T+2)[63:32], L}；向高半进位照常
    T0 = await write_mtime(0x0000_0005_0000_0000)
    T = await write_mtime(0xFFFF_FFF0, A_MTIME, 4)
    m_t2 = 0x0000_0005_0000_0000 + (T + 2 - T0 - 3)
    base = ((m_t2 >> 32) << 32) | 0xFFFF_FFF0
    rs = []
    await b.setup(A_MTIME, 8)
    await b.wait_free()
    rs.append(await b.rd(IDX_BUS_DATA))
    await b.idle(30)
    await b.wait_free()
    rs.append(await b.rd(IDX_BUS_DATA))
    await b.bus_rd(A_MTIME_HI)
    hi_r = await b.bus_rd(A_MTIME_HI)
    await b.drain()
    for r in rs:
        expect(r, base + (r.t + 2 - (T + 3)), "A-10：mtime 低半写后从写入值计数，回绕向高半进位")
    expect(hi_r, (base + (hi_r.t + 2 - (T + 3))) >> 32, "低半回绕后高 32 位已加 1")
    assert (rs[1].got >> 32) == 6, f"低半 0xFFFFFFF0 走 30 多拍后高半应为 6，读到 {rs[1].got:#x}"

    # 高半写：mtime(T+3) = {H, mtime(T+2)[31:0]}，低半照常计数
    T0 = await write_mtime(0x0000_0000_1234_0000)
    T = await write_mtime(0xABCD_0001, A_MTIME_HI, 4)
    lo_t2 = (0x1234_0000 + (T + 2 - T0 - 3)) & MASK32
    base = (0xABCD_0001 << 32) | lo_t2
    r = await b.bus_rd(A_MTIME, size=8)
    rl = await b.bus_rd(A_MTIME)
    await b.drain()
    expect(r, base + (r.t + 2 - (T + 3)), "A-10：mtime 高半写后低半照常计数")
    expect(rl, (base + (rl.t + 2 - (T + 3))) & MASK32, "A-10：mtime 高半写后低 32 位读")

    # 4 字节低半写的数据只取 [31:0]
    T = await write_mtime(0xFFFF_FFFF_0000_0100, A_MTIME, 4)
    r = await b.bus_rd(A_MTIME_HI)
    await b.drain()
    expect(r, 0xABCD_0001, "A-5：mtime 低半 4 字节写忽略 wdata[63:32]，高半不变")

    # 64 位回绕
    W = MASK64 - 15
    T = await write_mtime(W)
    rs = []
    await b.setup(A_MTIME, 8)
    for _ in range(4):
        await b.wait_free()
        rs.append(await b.rd(IDX_BUS_DATA))
    await b.drain()
    for r in rs:
        expect(r, (W + (r.t - T - 1)) & MASK64, "A-11：mtime 满了回绕")
    assert rs[-1].got < 32, f"写 {W:#x} 后 30 多拍 mtime 应已回绕到小值，读到 {rs[-1].got:#x}"
    b.finish()


# =====================================================================================
@cocotb.test()
async def test_mtip(dut):
    """MTIP：mtime ≥ mtimecmp（64 位无符号）；走过时在 t+1 由 0 变 1（A-12）；改写后从 T+4 反映。"""
    b = await boot(dut)

    async def set_mtime(v):
        await b.setup(A_MTIME, 8)
        await b.wait_free()
        T = b.t
        await b.wr(IDX_BUS_DATA, v)
        return T

    async def crossing(W, D):
        """mtimecmp 先置全 1，mtime 写 W（拍 Tw），mtimecmp 写 W + D；MTIP 应在 Tw + 4 + D 由 0 变 1。"""
        await b.bus_wr(A_MTIMECMP, MASK64, size=8)
        Tw = await set_mtime(W)
        await b.bus_wr(A_MTIMECMP, (W + D) & MASK64, size=8)
        t_on = Tw + 4 + D            # mtime(Tw+3+D) = W+D，MTIP(t+1)
        assert b.t < t_on - 3, "台架自身错误：D 太小"
        await b.skip(t_on - 6 - b.t)
        reads = await stream_status(b, 12)
        await b.drain()
        check_bit_edge(reads, ST_MTIP, t_on, 0, 1, f"mtime 走过 mtimecmp（W={W:#x}，D={D}）")

    await crossing(0x100, 40)
    await crossing(0x0000_0000_FFFF_FFC0, 0x60)          # 跨低 32 位回绕：比较必须是 64 位的
    await crossing(0x7FFF_FFFF_FFFF_FFE0, 0x40)          # 跨 2^63：无符号比较
    await crossing(0x0000_0001_0000_0000, 1000)

    # 改写 mtimecmp：从 T+4 起反映（≤ mtime 变 1，> mtime 变 0），含相等
    await set_mtime(0x0000_0010_0000_0000)
    await b.idle(10)
    prev = 1
    for cmpv, want in ((0x0000_0000_0000_0001, 1), (0x0000_0011_0000_0000, 0), (0x0000_000F_FFFF_FFFF, 1),
                       (MASK64, 0), (0x0000_0010_0000_0000, 1), (0x8000_0000_0000_0000, 0)):
        T, reads, pre = await write_then_status(b, A_MTIMECMP, cmpv, size=8, n=8)
        await b.drain()
        assert bit(pre, ST_MTIP) == prev, "台架自身错误：写之前的 MTIP"
        check_bit_edge(reads, ST_MTIP, T + 4, prev, want, f"写 mtimecmp={cmpv:#x}（选通拍 {T}）")
        prev = want
    # 相等：mtimecmp 写成拍 T+3 时 mtime 的值
    await b.setup(A_MTIMECMP, 8)
    await b.wait_free()
    T = b.t
    eq = b.m.mtime + 3              # mtime(T+3)：拍 T 时 mtime(T) + 3（中间无写）
    await b.wr(IDX_BUS_DATA, eq)
    reads = await stream_status(b, 8)
    await b.drain()
    check_bit_edge(reads, ST_MTIP, T + 4, 0, 1, "mtimecmp 写成等于 mtime（≥ 含相等）")

    # 改写 mtime：从 T+4 起反映
    await b.bus_wr(A_MTIMECMP, 0x0000_0100_0000_0000, size=8)
    await b.settle()
    prev = 0
    for mv, want in ((0x0000_0200_0000_0000, 1), (0x0000_00FF_FFFF_0000, 0), (0x0000_0100_0000_0000, 1),
                     (0, 0), (MASK64 - 100_000, 1)):
        T, reads, pre = await write_then_status(b, A_MTIME, mv, size=8, n=8)
        await b.drain()
        assert bit(pre, ST_MTIP) == prev, "台架自身错误：写之前的 MTIP"
        check_bit_edge(reads, ST_MTIP, T + 4, prev, want, f"写 mtime={mv:#x}（选通拍 {T}）")
        prev = want

    # 64 位无符号比较的边界（写之前的值取自拍 T 的模型，写之后的值是字面期望）
    async def cmp_case(cmpv, mv, want, what, addr=A_MTIME, size=8):
        await b.bus_wr(A_MTIMECMP, cmpv, size=8)
        T, reads, pre = await write_then_status(b, addr, mv, size=size, n=8)
        await b.drain()
        check_bit_edge(reads, ST_MTIP, T + 4, bit(pre, ST_MTIP), want, what)

    await cmp_case(0x7FFF_FFFF_FFFF_FFFF, 0x8000_0000_0000_0000, 1, "mtime=2^63 ≥ mtimecmp=2^63-1（无符号）")
    await cmp_case(0x8000_0000_0000_0001, 5, 0, "mtime=5 < mtimecmp=2^63+1（无符号）")
    await cmp_case(0x0000_0000_FFFF_FFFF, 0x0000_0001_0000_0000, 1, "mtime={1,0} ≥ mtimecmp={0,FFFFFFFF}（高半比较）")
    await cmp_case(0x0000_0001_0000_0000, 0x0000_0000_FFFF_0000, 0, "mtime={0,FFFF0000} < mtimecmp={1,0}（高半比较）")
    await cmp_case(0x0000_0002_0000_0010, 0x0000_0003_0000_0000, 1, "mtime 高半大、低半小 ≥ mtimecmp")

    # mtimecmp / mtime 的半写也随之更新：mtime 约 3·2^32
    await b.bus_wr(A_MTIMECMP, MASK64, size=8)
    await b.settle()
    T, reads, pre = await write_then_status(b, A_MTIMECMP_HI, 0, size=4, n=8)
    check_bit_edge(reads, ST_MTIP, T + 4, 0, 1, "mtimecmp 高半 4 字节写 0（cmp=0x0000_0000_FFFF_FFFF）")
    T, reads, pre = await write_then_status(b, A_MTIMECMP_HI, 5, size=4, n=8)
    check_bit_edge(reads, ST_MTIP, T + 4, 1, 0, "mtimecmp 高半 4 字节写 5")
    T, reads, pre = await write_then_status(b, A_MTIME_HI, 6, size=4, n=8)
    check_bit_edge(reads, ST_MTIP, T + 4, 0, 1, "mtime 高半 4 字节写 6")
    T, reads, pre = await write_then_status(b, A_MTIMECMP, 0x0000_0000, size=4, n=8)
    check_bit_edge(reads, ST_MTIP, T + 4, 1, 1, "mtimecmp 低半 4 字节写 0（cmp=0x5_00000000 ≤ mtime）")
    T, reads, pre = await write_then_status(b, A_MTIME_HI, 4, size=4, n=8)
    check_bit_edge(reads, ST_MTIP, T + 4, 1, 0, "mtime 高半 4 字节写 4（< cmp）")
    await b.drain()
    b.finish()


# =====================================================================================
@cocotb.test()
async def test_msip(dut):
    """MSIP = msip bit 0；写（选通拍 T）后从 T+3 起取新值（A-13）。"""
    b = await boot(dut)
    rs = await stream_status(b, 3)
    await b.drain()
    for r in rs:
        expect(r, 0, "复位后 IRQ_STATUS")
    prev = 0
    for v, size in ((1, 4), (0, 4), (0xFFFF_FFFF, 4), (0xFFFF_FFFE, 4), (3, 4), (0x2, 8), (0xFFFF_FFFF_0000_0001, 8),
                    (0x1_0000_0000, 8), (0x8000_0001, 4)):
        want = v & 1
        T, reads, _ = await write_then_status(b, A_MSIP, v, size=size, n=8)
        await b.drain()
        check_bit_edge(reads, ST_MSIP, T + 3, prev, want, f"写 msip={v:#x}（{size} 字节，选通拍 {T}）")
        for r in reads:
            assert r.got & ~ST_MSIP == 0, f"只动 msip 时 IRQ_STATUS 其他位应为 0：拍 {r.t} 读到 {status_str(r.got)}"
        r = await b.bus_rd(A_MSIP)
        await b.drain()
        expect(r, want, f"msip 写 {v:#x} 后读回")
        prev = want
    b.finish()


# =====================================================================================
@cocotb.test()
async def test_plic_regs(dut):
    """PLIC_REGS：priority WARL、priority[0]、pending 只读、enable、threshold、其他偏移、网关置待处理（A-14/A-15）。"""
    b = await boot(dut)

    # priority[1..16]：3 位 WARL
    for i in range(1, 17):
        for v, want in ((0xFFFF_FFFF, 7), (i % 8, i % 8), (0x8, 0), (0xFFFF_FFF5, 5)):
            await b.bus_wr(a_prio(i), v)
            r = await b.bus_rd(a_prio(i))
            await b.drain()
            expect(r, want, f"priority[{i}] 写 {v:#x}")
    await b.bus_wr(a_prio(0), 7)
    r = await b.bus_rd(a_prio(0))
    rs = [await b.bus_rd(a_prio(i)) for i in range(1, 17)]
    await b.drain()
    expect(r, 0, "priority[0] 读 0、写入无效")
    for i, r in zip(range(1, 17), rs):
        expect(r, 5, f"写 priority[0] 不影响 priority[{i}]")
    # enable：bit 1..16
    for v, want in ((MASK32, SRC_MASK), (0x0001_5555, 0x0001_5554), (0x1, 0), (0x0000_AAAA, 0x0000_AAAA)):
        await b.bus_wr(A_ENABLE, v)
        r = await b.bus_rd(A_ENABLE)
        await b.drain()
        expect(r, want, f"enable 写 {v:#x}")
    # threshold：3 位 WARL
    for v, want in ((MASK32, 7), (0x9, 1), (0x6, 6), (0, 0)):
        await b.bus_wr(A_THRESHOLD, v)
        r = await b.bus_rd(A_THRESHOLD)
        await b.drain()
        expect(r, want, f"threshold 写 {v:#x}")
    # pending 只读
    await b.bus_wr(A_PENDING, MASK32)
    r = await b.bus_rd(A_PENDING)
    await b.drain()
    expect(r, 0, "pending 写入无效（线全低时读 0）")

    # 网关：线高 → 待处理，与使能、优先级无关；线变低不清待处理位
    await b.bus_wr(A_ENABLE, 0)
    for i in range(1, 17):
        await b.bus_wr(a_prio(i), 0)
    await b.lines(SRC_MASK)
    await b.settle()
    await b.lines(0)
    await b.settle()
    r = await b.bus_rd(A_PENDING)
    await b.drain()
    expect(r, SRC_MASK, "A-14：线高即置待处理（使能 0、优先级 0），线变低不清")

    # 待处理置位的拍数：IRQ_LINES 写在 T，S(T+3) 里待处理；pending 读在 T' 看 S(T'+1)
    # 先清掉：使能全部、优先级 1、claim 16 次、complete
    await plic_clear(b)
    for src, gap, want in ((3, 1, 0), (3, 2, 1 << 3), (9, 1, 0), (9, 2, 1 << 9), (16, 2, 1 << 16), (1, 1, 0)):
        await b.setup(A_PENDING, 4)
        await b.wait_free()
        T = b.t
        await b.lines(1 << src)
        await b.idle(gap - 1)
        r = await b.rd(IDX_BUS_DATA)
        await b.lines(0)
        await b.drain()
        await b.settle()
        expect(r, want, f"A-14/A-15：IRQ_LINES 写（拍 {T}）后拍 T+{gap} 选通的 pending 读（看 S(T+{gap + 1})）")
        await plic_clear(b)

    # 其他偏移：读 0、写入无效（含 context 1 的 threshold/claim：不得 claim、不得 complete）
    await plic_init(b, prio={i: (i % 7) + 1 for i in range(1, 17)}, en=0x0000_F0F0, thr=3)
    await b.lines(1 << 4)
    await b.settle()
    others = [0x44, 0x48, 0x7C, 0x80, 0xFFC, 0x1004, 0x107C, 0x1080, 0x1FFC, 0x2004, 0x207C, 0x2080, 0x2100,
              0x1F_FFFC, 0x20_0008, 0x20_000C, 0x20_1000, 0x20_1004, 0x20_2000, 0x20_2004, 0x3F_FF000, 0x3F_FF004,
              0x3FF_FFFC, 0x100_0000, 0x200_0004]
    rng = random.Random(7)
    while len(others) < 60:
        o = rng.randrange(0, 0x400_0000, 4)
        if not (o <= 0x40 or o in (0x1000, 0x2000, 0x20_0000, 0x20_0004)) and o not in others:
            others.append(o)
    reads = []
    for o in others:
        reads.append(await b.bus_rd(PLIC_BASE + o))
        await b.bus_wr(PLIC_BASE + o, 4 if o % 0x1000 == 4 else MASK32)
    rs = [await b.bus_rd(a_prio(i)) for i in range(1, 17)]
    re_ = await b.bus_rd(A_ENABLE)
    rt = await b.bus_rd(A_THRESHOLD)
    rp = await b.bus_rd(A_PENDING)
    await b.drain()
    for r in reads:
        expect(r, 0, "PLIC 窗口内其他偏移读 0")
    for i, r in zip(range(1, 17), rs):
        expect(r, (i % 7) + 1, f"写其他偏移不改 priority[{i}]")
    expect(re_, 0x0000_F0F0, "写其他偏移不改 enable")
    expect(rt, 3, "写其他偏移不改 threshold")
    expect(rp, 1 << 4, "读写其他偏移（含 0x201004）不 claim：源 4 仍待处理")

    # 窗口只有 64 MiB（0x0C00_0000..0x0FFF_FFFF）：之外的地址（含各寄存器的别名）读 0、写无效、不 claim
    outside = [0x1000_0000, 0x1000_0004, 0x1000_2000, 0x1020_0000, 0x1020_0004, 0x1C20_0004, 0x0BFF_FFFC,
               0x0B20_0004, 0x0800_2000, 0x4C20_0004, 0x8C00_0004]
    reads = []
    for a in outside:
        reads.append(await b.bus_rd(a))
        await b.bus_wr(a, 4 if a % 0x1000 == 4 else MASK32)
    rs = [await b.bus_rd(a_prio(i)) for i in range(1, 17)]
    re_ = await b.bus_rd(A_ENABLE)
    rt = await b.bus_rd(A_THRESHOLD)
    rp = await b.bus_rd(A_PENDING)
    rc = await b.bus_rd(A_CLAIM)
    await b.drain()
    for r in reads:
        expect(r, 0, "PLIC 窗口（64 MiB）之外读 0")
    for i, r in zip(range(1, 17), rs):
        expect(r, (i % 7) + 1, f"写 PLIC 窗口之外不改 priority[{i}]")
    expect(re_, 0x0000_F0F0, "写 PLIC 窗口之外不改 enable")
    expect(rt, 3, "写 PLIC 窗口之外不改 threshold")
    expect(rp, 1 << 4, "读 PLIC 窗口之外（含 claim 的别名）不 claim：源 4 仍待处理")
    expect(rc, 4, "窗口之外的访问之后 claim 得到源 4")
    b.finish()


# =====================================================================================
@cocotb.test()
async def test_plic_claim(dut):
    """PLIC_CLAIM：最高优先级、同级 ID 最小、优先级 0/未使能不选、与阈值无关、complete 的各种情况、电平网关。"""
    b = await boot(dut)
    m = b.m

    async def claim():
        r = await b.bus_rd(A_CLAIM)
        await b.drain()
        return r

    async def pending():
        r = await b.bus_rd(A_PENDING)
        await b.drain()
        return r.got

    # 没有待处理：claim 读 0、状态不变
    await plic_init(b, thr=0)
    r = await claim()
    expect(r, 0, "无待处理时 claim 读 0")

    # 3(p2) 7(p5) 9(p5) 12(p0) 14(p7 未使能)；阈值 7：claim 不看阈值
    prio = {i: 1 for i in range(1, 17)}
    prio.update({3: 2, 7: 5, 9: 5, 12: 0, 14: 7})
    en = SRC_MASK & ~(1 << 14)
    await plic_init(b, prio=prio, en=en, thr=7)
    srcs = (1 << 3) | (1 << 7) | (1 << 9) | (1 << 12) | (1 << 14)
    await b.lines(srcs)
    await b.settle()
    await b.lines(0)
    await b.settle()
    expect_seq = [7, 9, 3, 0]
    for want in expect_seq:
        r = await claim()
        expect(r, want, "claim 顺序：优先级高者先、同级 ID 小者先、优先级 0 和未使能不选、阈值 7 不影响")
    p = await pending()
    assert p == (1 << 12) | (1 << 14), f"claim 之后 pending 应只剩 12、14（0x{(1 << 12) | (1 << 14):x}），读到 {p:#x}"
    r = await claim()
    expect(r, 0, "没有可选的源时 claim 读 0，状态不变")
    p2 = await pending()
    assert p2 == p, f"返回 0 的 claim 不应改变 pending：{p:#x} -> {p2:#x}"

    # 在服务中的源不再进入待处理；complete 结束服务后线仍高则立即重新待处理
    await b.lines(1 << 7)
    await b.settle()
    p = await pending()
    assert not (p >> 7) & 1, f"源 7 在服务中，线高也不应待处理：pending={p:#x}"
    # 无效 complete：ID 0、17、0xFFFFFFFF、0x10007
    for bad in (0, 17, MASK32, 0x1_0007, 0x8000_0007):
        await b.bus_wr(A_CLAIM, bad)
        await b.settle()
        p = await pending()
        assert not (p >> 7) & 1, f"complete {bad:#x}（不在 1..16）应被忽略，源 7 仍在服务：pending={p:#x}"
    # 未使能时 complete 被忽略
    await b.bus_wr(A_ENABLE, en & ~(1 << 7))
    await b.bus_wr(A_CLAIM, 7)
    await b.bus_wr(A_ENABLE, en)
    await b.settle()
    p = await pending()
    assert not (p >> 7) & 1, f"源 7 未使能时的 complete 应被忽略（仍在服务）：pending={p:#x}"
    # 使能后 complete：结束服务，线仍高 → 重新待处理
    await b.bus_wr(A_CLAIM, 7)
    await b.settle()
    p = await pending()
    assert (p >> 7) & 1, f"complete 7 之后线仍高，源 7 应重新待处理（电平网关）：pending={p:#x}"
    r = await claim()
    expect(r, 7, "重新待处理的源 7 被 claim")
    # 已使能但不在服务中的 complete：不起作用（源 12 待处理、不在服务）
    await b.bus_wr(a_prio(12), 4)
    await b.bus_wr(A_CLAIM, 12)
    await b.settle()
    p = await pending()
    assert (p >> 12) & 1, f"源 12 不在服务中，complete 12 不应影响其待处理位：pending={p:#x}"
    r = await claim()
    expect(r, 12, "源 12 仍可 claim")
    # 线低时 complete：不重新待处理；之后线高 → 待处理
    await b.lines(0)
    await b.settle()
    await b.bus_wr(A_CLAIM, 7)
    await b.bus_wr(A_CLAIM, 12)
    await b.settle()
    p = await pending()
    assert p & ((1 << 7) | (1 << 12)) == 0, f"线低时 complete 不应重新待处理：pending={p:#x}"
    await b.lines((1 << 7) | (1 << 12))
    await b.settle()
    p = await pending()
    assert p & ((1 << 7) | (1 << 12)) == (1 << 7) | (1 << 12), f"服务结束后线高应待处理：pending={p:#x}"
    # 未使能的待处理源 14：使能后可 claim
    await b.lines(0)
    await plic_clear(b)
    await b.lines(1 << 14)
    await b.settle()
    await b.lines(0)
    await b.bus_wr(A_ENABLE, 0)
    r = await claim()
    expect(r, 0, "未使能的待处理源不被 claim")
    await b.bus_wr(A_ENABLE, 1 << 14)
    r = await claim()
    expect(r, 14, "使能后可 claim")

    # 随机优先级配置：全部 16 个待处理，claim 17 次，顺序按 (-优先级, ID)，优先级 0 不出现
    rng = random.Random(5)
    for k in range(24):
        await plic_clear(b)
        pr = {i: rng.randrange(0, 8) for i in range(1, 17)}
        if k == 0:
            pr = {i: 3 for i in range(1, 17)}
        if k == 1:
            pr = {i: (i % 8) for i in range(1, 17)}
        enk = rng.getrandbits(17) & SRC_MASK if k >= 4 else SRC_MASK
        await plic_init(b, prio=pr, en=enk, thr=rng.randrange(0, 8))
        await b.lines(SRC_MASK)
        await b.settle()
        await b.lines(0)
        await b.settle()
        order = sorted([i for i in range(1, 17) if pr[i] and (enk >> i) & 1], key=lambda i: (-pr[i], i))
        got = []
        for _ in range(len(order) + 1):
            r = await claim()
            got.append(r.got)
        assert got == order + [0], f"配置 {k}：优先级 {pr}，使能 {enk:#x}：claim 顺序 {got}，期望 {order + [0]}"
    b.finish()


# =====================================================================================
@cocotb.test()
async def test_meip(dut):
    """MEIP：pend & en & prio > thr；更新拍数 A-18（线 T+5，PLIC 写/claim T+9，complete 后重新待处理 T+10）。"""
    b = await boot(dut)

    # 源 4：prio 3，thr 2，使能；线在 T 写 → MEIP 从 T+5
    await plic_init(b, prio={4: 3, 6: 2, 8: 0}, en=(1 << 4) | (1 << 6) | (1 << 8), thr=2)
    await b.settle()
    T = b.t
    await b.lines(1 << 4)
    reads = await stream_status(b, 10)
    await b.drain()
    check_bit_edge(reads, ST_MEIP, T + 5, 0, 1, f"IRQ_LINES 写（拍 {T}）→ MEIP")
    for r in reads:
        assert r.got & ~ST_MEIP == 0, f"只有 MEIP 时 IRQ_STATUS 其他位应为 0：拍 {r.t} 读到 {status_str(r.got)}"
    # 线变低：待处理保持 → MEIP 保持
    await b.lines(0)
    reads = await stream_status(b, 10)
    await b.drain()
    for r in reads:
        assert r.got & ST_MEIP, f"线变低不清待处理位，MEIP 应保持 1：拍 {r.t} 读到 {status_str(r.got)}"

    # 阈值写（T）→ T+9：thr=3（prio == thr → 0），thr=2 → 1
    T, reads, _ = await write_then_status(b, A_THRESHOLD, 3, n=14)
    await b.drain()
    check_bit_edge(reads, ST_MEIP, T + 9, 1, 0, f"threshold 写 3（拍 {T}，prio 3 不大于 3）")
    T, reads, _ = await write_then_status(b, A_THRESHOLD, 2, n=14)
    await b.drain()
    check_bit_edge(reads, ST_MEIP, T + 9, 0, 1, f"threshold 写 2（拍 {T}）")
    # 优先级写 → T+9
    T, reads, _ = await write_then_status(b, a_prio(4), 2, n=14)
    await b.drain()
    check_bit_edge(reads, ST_MEIP, T + 9, 1, 0, f"priority[4] 写 2（拍 {T}，等于阈值）")
    T, reads, _ = await write_then_status(b, a_prio(4), 7, n=14)
    await b.drain()
    check_bit_edge(reads, ST_MEIP, T + 9, 0, 1, f"priority[4] 写 7（拍 {T}）")
    # 使能写 → T+9
    T, reads, _ = await write_then_status(b, A_ENABLE, (1 << 6) | (1 << 8), n=14)
    await b.drain()
    check_bit_edge(reads, ST_MEIP, T + 9, 1, 0, f"enable 去掉源 4（拍 {T}）")
    T, reads, _ = await write_then_status(b, A_ENABLE, (1 << 4) | (1 << 6) | (1 << 8), n=14)
    await b.drain()
    check_bit_edge(reads, ST_MEIP, T + 9, 0, 1, f"enable 加上源 4（拍 {T}）")

    # claim（拍 T）→ MEIP 从 T+9 为 0
    await b.setup(A_CLAIM, 4)
    await b.wait_free()
    T = b.t
    rc = await b.rd(IDX_BUS_DATA)
    reads = await stream_status(b, 14)
    await b.drain()
    expect(rc, 4, "claim 源 4")
    check_bit_edge(reads, ST_MEIP, T + 9, 1, 0, f"claim（拍 {T}）→ MEIP")
    # 线保持高；complete（拍 T）→ 重新待处理 → MEIP 从 T+10
    await b.lines(1 << 4)
    await b.settle()
    T, reads, _ = await write_then_status(b, A_CLAIM, 4, n=14)
    await b.drain()
    check_bit_edge(reads, ST_MEIP, T + 10, 0, 1, f"complete 4（拍 {T}），线仍高 → 重新待处理 → MEIP")

    # 优先级 0 从不置 MEIP（阈值 0）；未使能不置；源 6 prio 2 == thr 2 不置
    await b.bus_rd(A_CLAIM)
    await b.lines(0)
    await b.bus_wr(A_CLAIM, 4)
    await b.bus_wr(A_THRESHOLD, 0)
    await b.bus_wr(A_ENABLE, 1 << 8)
    await b.settle()
    await b.lines((1 << 8) | (1 << 10))
    reads = await stream_status(b, 12)
    await b.drain()
    for r in reads:
        assert not r.got & ST_MEIP, f"源 8 优先级 0、源 10 未使能：MEIP 应为 0，拍 {r.t} 读到 {status_str(r.got)}"
    T, reads, _ = await write_then_status(b, A_ENABLE, 1 << 10, n=14)       # 源 10 prio 0（未设）
    await b.drain()
    for r in reads:
        assert not r.got & ST_MEIP, f"源 10 优先级 0：MEIP 应为 0，拍 {r.t} 读到 {status_str(r.got)}"
    T, reads, _ = await write_then_status(b, a_prio(10), 1, n=14)
    await b.drain()
    check_bit_edge(reads, ST_MEIP, T + 9, 0, 1, f"priority[10] 写 1 > 阈值 0（拍 {T}）")

    # 两个源：claim 一个，另一个仍满足 → MEIP 保持
    await b.bus_wr(a_prio(8), 5)
    await b.bus_wr(A_ENABLE, (1 << 8) | (1 << 10))
    await b.settle()
    await b.setup(A_CLAIM, 4)
    await b.wait_free()
    rc = await b.rd(IDX_BUS_DATA)
    reads = await stream_status(b, 14)
    await b.drain()
    expect(rc, 8, "claim 源 8（优先级 5 > 1）")
    for r in reads:
        assert r.got & ST_MEIP, f"源 10 仍满足，MEIP 应保持 1：拍 {r.t} 读到 {status_str(r.got)}"
    # 阈值 7：没有源能置 MEIP
    T, reads, _ = await write_then_status(b, A_THRESHOLD, 7, n=14)
    await b.drain()
    check_bit_edge(reads, ST_MEIP, T + 9, 1, 0, f"threshold 写 7（拍 {T}）")
    b.finish()


# =====================================================================================
@cocotb.test()
async def test_irq_io(dut):
    """IRQ_IO：IRQ_LINES bit i 驱动源 i、可读回、bit 0 与 [63:17] 读 0；IRQ_STATUS 位 3/7/11。"""
    b = await boot(dut)
    for v, want in ((MASK64, SRC_MASK), (1, 0), (1 << 17, 0), (0xFFFF_FFFF_FFFE_0001, 0), (0x0000_0000_0001_0002,
                                                                                         0x0001_0002)):
        await b.lines(v)
        r = await b.rd(IDX_IRQ_LINES)
        await b.drain()
        expect(r, want, f"IRQ_LINES 写 {v:#x}")
    await b.lines(0)
    await plic_clear(b)
    # 逐位：只拉高线 i，pending 恰为 1<<i，claim 得 i
    for i in range(1, 17):
        await b.lines(1 << i)
        rl = await b.rd(IDX_IRQ_LINES)
        await b.settle()
        rp = await b.bus_rd(A_PENDING)
        rc = await b.bus_rd(A_CLAIM)
        await b.lines(0)
        await b.drain()
        await b.bus_wr(A_CLAIM, i)
        await b.settle()
        expect(rl, 1 << i, f"IRQ_LINES 读回 bit {i}")
        expect(rp, 1 << i, f"IRQ_LINES bit {i} 只驱动源 {i}")
        expect(rc, i, f"IRQ_LINES bit {i} → claim 得 {i}")

    # IRQ_STATUS 的位位置
    async def status():
        await b.settle()
        r = await b.rd(IDX_IRQ_STATUS)
        await b.drain()
        return r

    await b.bus_wr(A_MSIP, 1)
    expect(await status(), ST_MSIP, "只有 MSIP：IRQ_STATUS = bit 3")
    await b.bus_wr(A_MSIP, 0)
    await b.bus_wr(A_MTIMECMP, 0, size=8)
    expect(await status(), ST_MTIP, "只有 MTIP：IRQ_STATUS = bit 7")
    await b.bus_wr(A_MTIMECMP, MASK64, size=8)
    await plic_init(b, prio={2: 1}, en=1 << 2, thr=0)
    await b.lines(1 << 2)
    expect(await status(), ST_MEIP, "只有 MEIP：IRQ_STATUS = bit 11")
    await b.bus_wr(A_MSIP, 1)
    await b.bus_wr(A_MTIMECMP, 0, size=8)
    expect(await status(), ST_MSIP | ST_MTIP | ST_MEIP, "三个都为 1：IRQ_STATUS = 0x888")
    await b.wr(IDX_IRQ_STATUS, 0)
    expect(await status(), ST_MSIP | ST_MTIP | ST_MEIP, "IRQ_STATUS 写入无效")
    await b.bus_wr(A_MSIP, 0)
    await b.bus_wr(A_MTIMECMP, MASK64, size=8)
    await b.bus_rd(A_CLAIM)
    expect(await status(), 0, "三个都为 0：IRQ_STATUS = 0")
    b.finish()


# =====================================================================================
@cocotb.test()
async def test_reset(dut):
    """RESET：复位值；复位在途的读不应答；复位期间的访问被忽略；复位清掉 MTIP/MSIP/MEIP、在服务、待处理、占用期。"""
    b = await boot(dut)

    async def check_reset_values(what):
        R = b.t
        rs = await stream_status(b, 3)                   # 拍 R, R+1, R+2
        soft = [await b.rd(i) for i in (IDX_ID, IDX_BUS_ADDR, IDX_BUS_SIZE, IDX_IRQ_LINES, IDX_BUS_COUNT)]
        await b.drain()
        for r in rs:
            expect(r, 0, f"{what}：复位后拍 {r.t - R} 的 IRQ_STATUS（MTIP/MSIP/MEIP 为 0）")
        for r, want in zip(soft, (ID_VALUE, 0, 4, 0, 0)):
            expect(r, want, f"{what}：softreg 复位值")
        rt = await b.bus_rd(A_MTIME, size=8)
        rc = await b.bus_rd(A_MTIMECMP, size=8)
        rm = await b.bus_rd(A_MSIP)
        pr = [await b.bus_rd(a_prio(i)) for i in range(1, 17)]
        rp = await b.bus_rd(A_PENDING)
        re_ = await b.bus_rd(A_ENABLE)
        rth = await b.bus_rd(A_THRESHOLD)
        await b.drain()
        expect(rt, rt.t + 2 - R, f"{what}：mtime 从 0 计数（拍 R 为 0）")
        expect(rc, MASK64, f"{what}：mtimecmp 复位全 1")
        expect(rm, 0, f"{what}：msip 复位 0")
        for i, r in zip(range(1, 17), pr):
            expect(r, 0, f"{what}：priority[{i}] 复位 0")
        expect(rp, 0, f"{what}：pending 复位 0")
        expect(re_, 0, f"{what}：enable 复位 0")
        expect(rth, 0, f"{what}：threshold 复位 0")

    await check_reset_values("上电复位")

    async def make_busy():
        """让所有状态离开复位值：MTIP/MSIP/MEIP=1，源 5 在服务、源 9 待处理，线高，寄存器非 0。"""
        await b.bus_wr(A_MTIME, 0x0000_0001_0000_0000, size=8)
        await b.bus_wr(A_MTIMECMP, 0x10, size=8)
        await b.bus_wr(A_MSIP, 1)
        pr = {i: 1 for i in range(1, 17)}
        pr.update({5: 6, 9: 3})
        await plic_init(b, prio=pr, en=SRC_MASK, thr=1)
        await b.lines((1 << 5) | (1 << 9))
        await b.settle()
        r = await b.bus_rd(A_CLAIM)
        await b.drain()
        expect(r, 5, "复位前准备：claim 源 5（优先级 6 > 源 9 的 3）")
        await b.settle()
        st = await b.rd(IDX_IRQ_STATUS)
        await b.wr(IDX_BUS_SIZE, 8)
        await b.wr(IDX_BUS_ADDR, A_MTIME)
        await b.drain()
        expect(st, ST_MSIP | ST_MTIP | ST_MEIP, "复位前准备：三个中断输出都为 1")

    # 1 拍复位脉冲，复位前每拍都有读在途（应答拍 ≥ L 的读被丢弃，≤ L-1 的照常应答）
    for pulse in (1, 2, 5):
        await make_busy()
        await b.wait_free()
        await b.rd(IDX_BUS_DATA)                      # BUS_DATA 读在途（mtime）
        for k in range(9):
            await b.rd(IDX_IRQ_STATUS if k % 2 else IDX_BUS_COUNT)
        # 复位期间选通的访问应被忽略
        for k in range(pulse):
            if k % 3 == 0:
                await b.cycle(rst_n=0, write=1, addr=IDX_IRQ_LINES, wdata=MASK64)
            elif k % 3 == 1:
                await b.cycle(rst_n=0, read=1, addr=IDX_ID)
            else:
                await b.cycle(rst_n=0, write=1, addr=IDX_BUS_DATA, wdata=MASK64)
        await check_reset_values(f"{pulse} 拍复位脉冲")
        # 复位后源 5 不在服务中：线高 → 待处理
        await plic_init(b)
        await b.lines(1 << 5)
        await b.settle()
        r = await b.bus_rd(A_CLAIM)
        await b.drain()
        expect(r, 5, f"{pulse} 拍复位后源 5 不再处于服务状态（线高即重新待处理并可 claim）")
        await b.lines(0)
        await b.settle()
        await b.bus_wr(A_CLAIM, 5)
        await b.settle()

    # 复位清除占用期：BUS_DATA 写在 L-1 选通，复位 1 拍，R 选通的 BUS_DATA 访问正常执行（计入 BUS_COUNT）
    await b.bus_wr(A_MSIP, 0)
    await b.wait_free()
    await b.wr(IDX_BUS_DATA, 1)                         # 拍 L-1：执行，占用期延到 L+6；在途的写在复位后不应生效
    await b.reset(1)
    R = b.t
    await b.rd(IDX_BUS_DATA)                            # 拍 R：BUS_ADDR=0 → 非法，但应执行并计数
    c = await b.rd(IDX_BUS_COUNT)
    await b.drain()
    expect(c, 1, "A-7：复位清除占用期，拍 R 选通的 BUS_DATA 访问被执行（BUS_COUNT=1）")
    # 复位期间写的 msip 在途写不生效（复位值 0）
    r = await b.bus_rd(A_MSIP)
    await b.drain()
    expect(r, 0, "A-7：复位期间的在途写不生效，msip 为复位值 0")
    b.finish()


# =====================================================================================
@cocotb.test()
async def test_random_sim(dut):
    """RANDOM_SIM：≥ 50,000 次随机操作（寄存器读写、中断线变化、claim/complete、偶尔复位），
    每次读回值和每拍的 reg_rvalid 都与模型逐拍比较；IRQ_STATUS 读出的 MTIP/MSIP/MEIP 精确比较；mtime 按 A-10/A-11 精确比较。"""
    b = await boot(dut)
    m = b.m
    rng = random.Random(20261225)
    N_OPS = 52_000
    claimed = []
    stats = {}

    def bump(k):
        stats[k] = stats.get(k, 0) + 1

    plic_r_addrs = [A_PENDING, A_ENABLE, A_THRESHOLD, a_prio(0)] + [a_prio(i) for i in range(1, 17)]

    async def maybe_gap():
        x = rng.random()
        if x < 0.55:
            return
        if x < 0.9:
            await b.idle(rng.randrange(1, 4))
        else:
            await b.idle(rng.randrange(4, 14))

    async def bus_rd_any(addr, size=4):
        """大多数等到占用期结束，少数故意落在占用期内（A-6）。"""
        await b.setup(addr, size)
        if rng.random() < 0.97:
            await b.wait_free()
        else:
            bump("drop_window")
        return await b.rd(IDX_BUS_DATA)

    async def bus_wr_any(addr, v, size=4):
        await b.setup(addr, size)
        if rng.random() < 0.97:
            await b.wait_free()
        else:
            bump("drop_window")
        await b.wr(IDX_BUS_DATA, v)

    await plic_init(b, prio={i: rng.randrange(0, 8) for i in range(1, 17)}, en=SRC_MASK, thr=rng.randrange(0, 4))
    ops = 0
    while ops < N_OPS:
        x = rng.random()
        if x < 0.14:
            bump("lines")
            cur = m.irq_lines
            if rng.random() < 0.6:
                v = cur ^ (1 << rng.randrange(1, 17))
            elif rng.random() < 0.5:
                v = rng.getrandbits(17) << rng.choice((0, 0, 0, 47))
            else:
                v = rng.choice((0, SRC_MASK, MASK64))
            await b.lines(v)
        elif x < 0.25:
            bump("claim")
            r = await bus_rd_any(A_CLAIM)
            claimed.append(r)
        elif x < 0.33:
            bump("complete")
            done = [r for r in claimed if r.got]
            if done and rng.random() < 0.75:
                r = done[rng.randrange(len(done))]
                claimed.remove(r)
                cid = r.got
            else:
                cid = rng.choice((0, 17, 0xFFFF_FFFF, rng.randrange(1, 17), rng.randrange(1, 17), 0x10003))
            claimed[:] = [r for r in claimed if r.got is None or r.got]
            if len(claimed) > 40:
                del claimed[:20]
            await bus_wr_any(A_CLAIM, cid)
        elif x < 0.43:
            bump("plic_w")
            y = rng.random()
            if y < 0.6:
                await bus_wr_any(a_prio(rng.randrange(0, 17)), rng.choice((rng.randrange(0, 8), rng.getrandbits(32))))
            elif y < 0.8:
                await bus_wr_any(A_ENABLE, rng.getrandbits(32) | (SRC_MASK if rng.random() < 0.3 else 0))
            else:
                await bus_wr_any(A_THRESHOLD, rng.choice((0, 0, 1, 2, 3, 7, rng.getrandbits(32))))
        elif x < 0.51:
            bump("plic_r")
            await bus_rd_any(rng.choice(plic_r_addrs))
        elif x < 0.59:
            bump("clint_w")
            y = rng.random()
            if y < 0.25:
                await bus_wr_any(A_MSIP, rng.getrandbits(32))
            elif y < 0.65:
                near = (m.mtime + rng.randrange(-60, 120)) & MASK64
                z = rng.random()
                if z < 0.6:
                    await bus_wr_any(A_MTIMECMP, near, 8)
                elif z < 0.8:
                    await bus_wr_any(A_MTIMECMP, near & MASK32, 4)
                else:
                    await bus_wr_any(A_MTIMECMP_HI, rng.choice((near >> 32, (near >> 32) + 1, rng.getrandbits(32))), 4)
            else:
                z = rng.random()
                if z < 0.6:
                    v = rng.choice((rng.getrandbits(64), rng.getrandbits(36), (m.mtimecmp + rng.randrange(-60, 60)) & MASK64,
                                    MASK64 - rng.randrange(0, 200)))
                    await bus_wr_any(A_MTIME, v, 8)
                elif z < 0.8:
                    await bus_wr_any(A_MTIME, rng.choice((rng.getrandbits(32), MASK32 - rng.randrange(0, 100))), 4)
                else:
                    await bus_wr_any(A_MTIME_HI, rng.getrandbits(32), 4)
        elif x < 0.67:
            bump("clint_r")
            a, s = rng.choice(((A_MSIP, 4), (A_MTIMECMP, 8), (A_MTIMECMP, 4), (A_MTIMECMP_HI, 4), (A_MTIME, 8),
                               (A_MTIME, 4), (A_MTIME_HI, 4), (A_MSIP, 8)))
            await bus_rd_any(a, s)
        elif x < 0.84:
            bump("status")
            await b.rd(IDX_IRQ_STATUS)
        elif x < 0.92:
            bump("soft")
            y = rng.random()
            if y < 0.6:
                await b.rd(rng.choice((IDX_ID, IDX_BUS_ADDR, IDX_BUS_SIZE, IDX_IRQ_LINES, IDX_BUS_COUNT,
                                       rng.randrange(7, 1 << 18))))
            elif y < 0.8:
                await b.wr(rng.choice((IDX_ID, IDX_IRQ_STATUS, IDX_BUS_COUNT, rng.randrange(7, 1 << 18))),
                           rng.getrandbits(64))
            else:
                await b.wr(rng.choice((IDX_BUS_ADDR, IDX_BUS_SIZE)), rng.getrandbits(64))
        elif x < 0.9995:
            bump("illegal")
            y = rng.random()
            if y < 0.3:
                a, s = rng.choice((A_MSIP, A_MTIME, A_PENDING, A_CLAIM)), rng.choice((0, 1, 2, 3, 5, 7, 9, 15))
            elif y < 0.5:
                a, s = rng.choice((A_MSIP + 2, A_MTIME_HI, A_MTIMECMP + 4, A_CLAIM + 1)), rng.choice((4, 8))
                if a in (A_MTIME_HI, A_MTIMECMP + 4):
                    s = 8
            elif y < 0.7:
                a, s = rng.choice((A_THRESHOLD, A_PENDING, A_ENABLE, a_prio(2))), 8
            elif y < 0.85:
                a, s = rng.choice((0, 0x01FF_FFFC, 0x0201_0000, 0x0BFF_FFFC, 0x1000_0000, rng.getrandbits(30) << 2)), 4
            else:
                a, s = rng.choice((CLINT_BASE + 0x4008, CLINT_BASE + 0x8000, PLIC_BASE + 0x44, PLIC_BASE + 0x20_1004,
                                   PLIC_BASE + 0x1004)), 4
            if rng.random() < 0.5:
                await bus_rd_any(a, s)
            else:
                await bus_wr_any(a, rng.getrandbits(64), s)
        else:
            bump("reset")
            await b.reset(rng.randrange(1, 4))
            claimed.clear()
            await plic_init(b, prio={i: rng.randrange(0, 8) for i in range(1, 17)}, en=SRC_MASK, thr=rng.randrange(0, 4))
        ops += 1
        if rng.random() < 0.35:
            await b.rd(IDX_IRQ_STATUS)
        await maybe_gap()
    await b.drain()
    b.finish()
    METRICS["random_ops"] = ops
    dut._log.info(f"random_ops={ops} cycles={m.t} executed BUS_DATA={m.executed} dropped={m.dropped} "
                  f"answered={b.answered} stats={stats}")
    assert ops >= 50_000, f"随机操作数 {ops} < 50000"
    assert stats.get("reset", 0) >= 1 and m.dropped > 0, f"台架自身错误：随机序列没有覆盖复位或占用期丢弃：{stats}"
