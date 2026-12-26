"""REGS：softreg 寄存器总线与寄存器表（合同 REGS，spec 第 2、3、5 节）。

总线监视全程严格：每个读恰好应答一次、延迟恰好 2 拍（spec 第 2 节；合同上限 1023 拍），没有读时 reg_rvalid 不能为 1，
复位期间和复位释放那半拍 reg_rvalid=0，复位沿之前或之时采到的读不应答。
寄存器表：复位值、未定义地址（含 18 位地址的高位，防别名）读 0 写无效、只读寄存器写无效、表外的位读 0、
同拍读写、CMD 各位；走字进行中（busy）对可写寄存器的写被忽略并置 wr_ignored，判据是沿之前的 busy（完成沿 f 的写也忽略，f+1 接受）。
"""
import random

import cocotb
from cocotb.triggers import FallingEdge

from prbs_bench import Dut, done_cond, rand_mask, rand_seed
from prbs_model import *  # noqa: F401,F403

V = 1 << 32
BASE = [ID, GEN_CFG, GEN_SEED, GEN_STATE, WALK_N, GEN_WORDS, STATUS, CMD, ABORT, CHK_CFG, ERR_CNT, CHK_WORDS, CAP_COUNT]
INJ_ALL = [INJ_K + e for e in range(64)] + [INJ_MASK + e for e in range(64)]
UNDEFINED = [0x00D, 0x00E, 0x00F, 0x010, 0x080, 0x0F0, 0x0FF, 0x180, 0x1C0, 0x1FF, 0x600, 0x601, 0x7FF, 0x800, 0x801,
             0x806, 0x900, 0x940, 0xA00, 0xC00, 0x1000, 0x1001, 0x2002, 0x4006, 0x8009, 0x10000, 0x10001, 0x10002, 0x10004,
             0x10006, 0x10007, 0x1000A, 0x10100, 0x10140, 0x10200, 0x10400, 0x20009, 0x2000A, 0x20140, 0x3F000,
             0x3FC00, 0x3FE00, 0x3FF00, 0x3FFFF, 0x1FF00, 0x1FF06, 0x30200, 0x30400]


async def full_check(dv, what, caps=True):
    addrs = BASE + INJ_ALL
    if caps:
        c = len(dv.m.cap)
        addrs += [CAP + i for i in range(min(c + 2, 512))] + [CAPX + i for i in range(min(c + 2, 512))] + [CAP + 511, CAPX + 511]
    await dv.expect_regs(addrs, what)


async def make_state(dv, rng):
    """把可见状态弄成非复位值：多项式、种子、检查器锁定、计数、注入表、一次走字的采集。"""
    await dv.write(GEN_CFG, 2)
    await dv.write(GEN_SEED, 0x2BCDEF)
    await dv.write(CHK_CFG, 2)
    await dv.write(ERR_CNT, 0x1000)
    for e in (0, 17, 63):
        await dv.write(INJ_K + e, V | (20 + e))
        await dv.write(INJ_MASK + e, rand_mask(rng, 5))
    await dv.write(INJ_K + 40, 0x1_2345_6789 & ~V)  # valid=0
    await dv.write(INJ_MASK + 40, rng.getrandbits(64))
    await dv.walk(100)


@cocotb.test()
async def test_regs__reset(dut):
    """复位值；复位期间和复位释放半拍 rvalid=0；复位前和复位沿采到的读不应答；走字中途复位后全部回到复位值。"""
    rng = random.Random(1)
    dv = Dut(dut, strict=True)
    await dv.start()
    await full_check(dv, "第一次复位后：")
    b = dv.bus
    d = dut
    for low in (1, 3):
        await make_state(dv, rng)
        t = await b.write(WALK_N, 1000)
        await b.goto(t + 50)
        # 复位前两拍和复位沿本身都采到读：都不能应答
        for _ in range(2):
            d.reg_addr.value = ID
            d.reg_read.value = 1
            b.pending.append((b.e + 1, ID, []))
            await b.tick()
        d.reg_read.value = 1
        await dv.reset(low=low, pre=0)
        # 第一个读得到应答之前 rvalid 一直 0（监视器每拍查）；复位后几拍内不应有任何应答
        for _ in range(20):
            await b.tick()
        await full_check(dv, f"走字中途复位（rst_n 低 {low} 拍）后：")
        log = await b.read_many_se([STATUS] * 30)
        assert all(v == 0 for _, v in log), f"复位打断走字后 STATUS 应一直为 0（走字不再继续），读到 {[hex(v) for _, v in log]}"
        await dv.expect(GEN_WORDS, 0, "复位打断走字后：")
    # 复位后功能正常
    await dv.walk(1)
    got = await b.read(CAP)
    assert got == ANCHORS[0], f"复位后 PRBS7 种子全 1 第一个字 {got:#x}，应为 {ANCHORS[0]:#x}"


@cocotb.test()
async def test_regs__latency(dut):
    """随机的读写序列（单个读、背靠背的读、间隔、读写交错）：每个读恰好一次应答、延迟 2 拍、值正确；空闲时 rvalid=0。"""
    rng = random.Random(2)
    dv = Dut(dut, strict=True)
    await dv.start()
    b = dv.bus
    await make_state(dv, rng)
    pool = BASE + [INJ_K + e for e in (0, 17, 40, 63)] + [INJ_MASK + e for e in (0, 17, 40, 63)] + \
        [CAP + i for i in (0, 1, 99, 100, 511)] + [CAPX + i for i in (0, 20, 37)] + UNDEFINED[:10]
    for rnd in range(200):
        kind = rng.randrange(4)
        if kind == 0:
            addrs = [rng.choice(pool) for _ in range(rng.randint(1, 40))]
            await dv.expect_regs(addrs, f"第 {rnd} 轮背靠背读：")
        elif kind == 1:
            await dv.expect_regs([rng.choice(pool)], f"第 {rnd} 轮单个读：")
            for _ in range(rng.randint(0, 5)):
                await b.tick()
        elif kind == 2:
            e = rng.choice((0, 17, 40, 63))
            await dv.write(INJ_MASK + e, rng.getrandbits(64))
            await dv.expect_regs([INJ_MASK + e, ERR_CNT], f"第 {rnd} 轮写后读：")
        else:
            await dv.write(ERR_CNT, rng.getrandbits(32))
            await dv.expect_regs([ERR_CNT], f"第 {rnd} 轮写 ERR_CNT 后读：")
    for _ in range(300):
        await b.tick()  # 空闲：监视器每拍查 rvalid=0
    assert b.min_lat == 2 and b.max_lat == 2


@cocotb.test()
async def test_regs__undefined(dut):
    """未定义地址（含 0x10000+已定义索引、0x3FFFF 等高位）读 0；写无效、不置 wr_ignored，空闲时和走字中都一样。"""
    rng = random.Random(3)
    dv = Dut(dut, strict=True)
    await dv.start()
    b = dv.bus
    await make_state(dv, rng)
    extra = [rng.randrange(0x600, 0x40000) for _ in range(60)]
    extra += [(rng.randrange(1, 0x100) << 10) | rng.randrange(0x600) for _ in range(40)]  # 低位是已定义索引的别名
    undef = [a for a in UNDEFINED + extra if not (a <= 0xC or 0x100 <= a < 0x180 or 0x200 <= a < 0x600)]
    got = await b.read_many_se(undef)
    for a, (se, v) in zip(undef, got):
        assert v == 0, f"未定义地址 {a:#07x} 读到 {v:#x}，应为 0（沿 {se}）"
    for a in undef:
        await b.write(a, rng.choice([M64, rng.getrandbits(64), 0xF, 5]))
    await full_check(dv, "写过所有未定义地址之后（应全部不变，wr_ignored=0）：")
    got = await b.read_many(undef)
    assert all(v == 0 for v in got), "写过之后未定义地址仍应读 0"
    # 走字中写未定义地址：不置 wr_ignored，不打断（0x10008 不是 ABORT）
    t = await b.write(WALK_N, 300)
    for i, a in enumerate((0x10008, 0x10004, 0x10007, 0x10001, 0x3FFFF, 0x600)):
        await b.goto(t + 5 + 3 * i)
        await b.write(a, M64)
    await b.stream_until(STATUS, done_cond, limit=500)
    dv.m.walk(300)
    await full_check(dv, "走字中写未定义地址（应照常走完 300 个字、不置 wr_ignored）：")


@cocotb.test()
async def test_regs__readonly(dut):
    """只读寄存器（ID、GEN_STATE、GEN_WORDS、STATUS、CHK_WORDS、CAP_COUNT、CAP、CAPX）写无效、不置 wr_ignored；CMD、ABORT 读 0。"""
    rng = random.Random(4)
    dv = Dut(dut, strict=True)
    await dv.start()
    b = dv.bus
    await make_state(dv, rng)
    ro = [ID, GEN_STATE, GEN_WORDS, STATUS, CHK_WORDS, CAP_COUNT, CAP, CAP + 5, CAP + 511, CAPX, CAPX + 7, CAPX + 511]
    for a in ro:
        for v in (M64, 0, rng.getrandbits(64)):
            await b.write(a, v)
    await full_check(dv, "写过只读寄存器之后（应全部不变）：")
    # 走字中写只读寄存器：同样不置 wr_ignored
    t = await b.write(WALK_N, 200)
    for i, a in enumerate(ro):
        await b.goto(t + 3 + 2 * i)
        await b.write(a, M64)
    await b.stream_until(STATUS, done_cond, limit=400)
    dv.m.walk(200)
    await full_check(dv, "走字中写只读寄存器之后（wr_ignored 应为 0）：")
    for v in (M64, 0x5, 0xFFF0):
        await dv.write(CMD, v & ~0xF if v != 0x5 else 0)  # 只写无效位：CMD 什么也不做
        await dv.expect_regs([CMD, ABORT], "CMD/ABORT 读 0：")
    await full_check(dv, "CMD 只写 [63:4] 之后（应全部不变）：")


@cocotb.test()
async def test_regs__fields(dut):
    """表外的位读 0、写入被忽略：各 RW 寄存器写全 1 和随机值后读回表中的位宽；WALK_N 只取 [31:0]。"""
    rng = random.Random(5)
    dv = Dut(dut, strict=True)
    await dv.start()
    b = dv.bus
    for v in (M64, rng.getrandbits(64), rng.getrandbits(64), 0):
        for a in (GEN_CFG, GEN_SEED, CHK_CFG, ERR_CNT, INJ_K + 3, INJ_MASK + 3, INJ_K + 60, INJ_MASK + 60):
            await dv.write(a, v)
        await dv.expect_regs([GEN_CFG, GEN_SEED, GEN_STATE, CHK_CFG, ERR_CNT, INJ_K + 3, INJ_MASK + 3, INJ_K + 60, INJ_MASK + 60],
                             f"写 {v:#x} 后：")
    await dv.write(GEN_SEED, 0x7FFFFFFF)
    t = await b.write(WALK_N, 0xFFFFFFFF_00000005)  # 高 32 位不是 N 的一部分：N = 5
    found, _ = await b.stream_until(STATUS, done_cond, limit=100)
    assert found[0] - t <= 5 + 16, f"WALK_N 写 0xFFFFFFFF00000005：应走 5 个字，沿 {found[0]}（t+{found[0] - t}）才完成"
    dv.m.walk(5)
    await full_check(dv, "WALK_N 写 0xFFFFFFFF00000005（N=5）之后：")


@cocotb.test()
async def test_regs__busy_writes(dut):
    """走字中写每个可写寄存器（t+1、t+2、中途、最后一个字的沿 t+N）：被忽略（值和走字结果都不变）、置 wr_ignored；CLR_FLAGS 清；之后的写被接受。"""
    rng = random.Random(6)
    dv = Dut(dut, strict=True)
    await dv.start()
    b = dv.bus
    await make_state(dv, rng)
    await dv.write(CMD, CMD_CLR_CNT)
    writable = [(GEN_CFG, 1), (GEN_SEED, 0x1234), (WALK_N, 77), (CMD, CMD_RESYNC), (CMD, CMD_CLR_CNT),
                (CMD, CMD_CLR_FLAGS), (CMD, CMD_INJ_CLEAR), (CMD, 0xF), (CHK_CFG, 1), (ERR_CNT, 0x999),
                (INJ_K + 17, V | 5), (INJ_MASK + 17, 0xFF), (INJ_K + 2, V | 30), (INJ_MASK + 2, 0xF0F0)]
    n = 60
    for a, v in writable:
        for off in (1, 2, 30, n):
            t = await b.write(WALK_N, n)
            await b.goto(t + off)
            st0 = await b.read(STATUS) if off == 30 else None
            if st0 is not None:
                await b.goto(t + off + 3)
            e = await b.write(a, v)
            log = await b.read_many_se([STATUS] * 2)
            for se, sv in log:
                if se < t + n + 1:
                    assert sv & ST_WRIGN, (f"走字（沿 {t} 接受，N={n}）中在沿 {e}（t+{e - t}）写 {reg_name(a)}={v:#x}："
                                           f"沿 {se} 的 STATUS={sv:#x}，wr_ignored 应已为 1")
            if st0 is not None:
                assert not st0 & ST_WRIGN, f"走字中尚未有写被忽略时 STATUS={st0:#x}，wr_ignored 应为 0"
            await b.stream_until(STATUS, done_cond, limit=200)
            dv.m.walk(n)
            dv.m.wrign = 1
            await full_check(dv, f"走字中 t+{off} 写 {reg_name(a)}={v:#x}（应被忽略）后：")
            await dv.write(CMD, CMD_CLR_FLAGS)
            await dv.expect(STATUS, dv.m.status(), "CLR_FLAGS 之后：")
    # 走字之后这些写都被接受
    for a, v in writable:
        if a == WALK_N:
            await dv.walk(v)
        else:
            await dv.write(a, v)
        await full_check(dv, f"空闲时写 {reg_name(a)}={v:#x}（应被接受）后：", caps=False)


@cocotb.test()
async def test_regs__busy_edge(dut):
    """完成沿边界：先量出这个 N 的完成沿 f，再走一次、从 t+N−6 到 f+4 每拍写一个 INJ_MASK：f 及之前的被忽略，f+1 起被接受；
    完成沿 f 写 WALK_N 被忽略，f+1 写 WALK_N 开始新的走字。"""
    dv = Dut(dut, strict=True)
    await dv.start()
    b = dv.bus
    await dv.write(GEN_CFG, 3)
    await dv.write(CHK_CFG, 3)
    for n in (1, 2, 50, 513):
        await dv.write(CMD, CMD_INJ_CLEAR | CMD_CLR_FLAGS)
        t = await b.write(WALK_N, n)
        found, _ = await b.stream_until(STATUS, done_cond, limit=n + 100)
        lat = found[0] - t
        dv.m.walk(n)
        t = await b.write(WALK_N, n)
        first = max(t + 1, t + n - 6)
        last = t + lat + 4
        await b.goto(first)
        marks = {}
        for i, e in enumerate(range(first, last + 1)):
            got_e = await b.write(INJ_MASK + i, 0xA5A50000_00000000 | (e - t))
            assert got_e == e
            marks[i] = e
        await b.stream_until(STATUS, done_cond, limit=200)
        dv.m.walk(n)
        vals = await b.read_many([INJ_MASK + i for i in marks])
        f = t + lat
        for i, v in zip(marks, vals):
            e = marks[i]
            want = 0 if e <= f else 0xA5A50000_00000000 | (e - t)
            assert v == want, (f"N={n}：完成沿 f=t+{lat}（同一 N 刚量过）；沿 t+{e - t} 写 INJ_MASK[{i}]，读回 {v:#x}，应为 {want:#x}"
                               f"（spec 第 5 节：S(e−1) 中 busy=1 的写被忽略，f 的写也忽略，f+1 起接受）")
            if e > f:
                dv.m.inj_m[i] = want
        dv.m.wrign = 1
        await full_check(dv, f"N={n} 完成沿两侧的写之后：")
        # 完成沿 f 写 WALK_N：被忽略；f+1 写：开始新的走字
        for d_, accepted in ((0, False), (1, True)):
            await dv.write(CMD, CMD_CLR_FLAGS | CMD_INJ_CLEAR)
            t = await b.write(WALK_N, n)
            await b.goto(t + lat + d_)
            await b.write(WALK_N, 7)
            found, _ = await b.stream_until(STATUS, done_cond, limit=200)
            dv.m.walk(n)
            if accepted:
                dv.m.walk(7)
            else:
                dv.m.wrign = 1
            await full_check(dv, f"N={n}：沿 f+{d_} 写 WALK_N=7（{'应开始新走字' if accepted else '应被忽略'}）后：")


@cocotb.test()
async def test_regs__rw_same_cycle(dut):
    """同一沿采到读和写（同一地址）：两者都执行，读返回包含这次写的 S(t)（spec 第 2 节）。"""
    rng = random.Random(8)
    dv = Dut(dut, strict=True)
    await dv.start()
    b = dv.bus
    d = dut
    for a in (GEN_SEED, ERR_CNT, INJ_MASK + 7, INJ_K + 3, GEN_CFG, CHK_CFG, CMD, ID, UNDEFINED[0], UNDEFINED[-1]):
        for _ in range(3):
            v = rng.getrandbits(64)
            if a == CMD:
                v &= ~0xF
            d.reg_addr.value = a
            d.reg_wdata.value = v
            d.reg_write.value = 1
            d.reg_read.value = 1
            sink = []
            b.pending.append((b.e + 1, a, sink))
            if a not in (ID, UNDEFINED[0], UNDEFINED[-1]):
                dv.m.write(a, v)
            await b.tick()
            d.reg_write.value = 0
            d.reg_read.value = 0
            while not sink:
                await b.tick()
            got = sink[0][2]
            want = dv.m.reg(a)
            assert got == want, f"同拍读写 {reg_name(a)}（写 {v:#x}）：读到 {got:#x}，应为包含这次写的值 {want:#x}"
    await full_check(dv, "同拍读写之后：", caps=False)


@cocotb.test()
async def test_regs__cmd(dut):
    """CMD 各位单独和同时写：RESYNC、CLR_CNT、CLR_FLAGS、INJ_CLEAR 互不冲突；其他位忽略。"""
    rng = random.Random(9)
    dv = Dut(dut, strict=True)
    await dv.start()
    b = dv.bus
    for v in (CMD_RESYNC, CMD_CLR_CNT, CMD_CLR_FLAGS, CMD_INJ_CLEAR, 0xF, 0x5, 0xA, 0xFFFFFFFF_FFFFFFF0, 0xFFFF_FFFF_FFFF_FFFF):
        await make_state(dv, rng)
        # 让 wr_ignored=1
        t = await b.write(WALK_N, 30)
        await b.goto(t + 5)
        await b.write(ERR_CNT, 0)
        await b.stream_until(STATUS, done_cond, limit=100)
        dv.m.walk(30)
        dv.m.wrign = 1
        await full_check(dv, "CMD 之前：", caps=False)
        await dv.write(CMD, v)
        await full_check(dv, f"写 CMD={v:#x} 之后：", caps=False)
