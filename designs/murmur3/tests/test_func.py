"""FUNC：经寄存器总线算 MurmurHash3_x86_32，与参考模型逐位相同，只取决于种子和前 LEN 个字节。

期望值全部来自 tests/mmh3_ref.py（按原作者 MurmurHash3.cpp 逐行写，模块载入时先自检
VerificationTest = 0xB0F57EE3、"test"/0 = 0xBA6BD213）。寄存器与时序按 spec/architecture.md。

test_func          长度 0..64、4033..4096 每个长度，几百段随机长度（0..4096 均匀），种子 0/1/0xFFFFFFFF/随机；
                   每段 START 后紧跟的读 STATUS=0x1，完成后 STATUS=0x2、HASH[63:32]=0、COUNT 加 1、1≤CYCLES≤LEN+64。
test_func__stale   先长后短：缓冲里留下旧字节（以及多写的字、末字里第 LEN 字节后的字节），结果不受影响。
test_func__regmap  复位值、ID、SEED 高位被忽略、LEN 64 位原样读回、只读/只写/未映射索引（18 位全译码）。
test_cycles        （不挂需求）spec §3 的 CYCLES 确切定义。
test_reset         （不挂需求）复位行为：复位值、复位期间不出 rvalid、计算中途复位后归零、之后算对。
"""

import random

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge

from mmh3_bus import (BUSY, CONTROL, COUNT, CYCLES, DATA0, DONE, HASH, ID, ID_VALUE, IGN_COUNT, LEN,
                      M64, REJ_COUNT, SEED, START, STATUS, Bus)
from mmh3_ref import TEST_VALUE, murmur3_x86_32, pack_words, selfcheck

TOP = "murmur3"
METRICS = {}

selfcheck()  # 参考模型不对就不跑

SEEDS = [0x00000000, 0x00000001, 0xFFFFFFFF]


def rand_bytes(rng, n):
    return bytes(rng.getrandbits(8) for _ in range(n))


def nonzero_pad(rng):
    return bytes(rng.randrange(1, 256) for _ in range(8))


@cocotb.test()
async def test_func(dut):
    bus = Bus(dut)
    bus.start_clock()
    try:
        await bus.reset()
        rng = random.Random(0x4D4D4833)
        count = 0
        worst = 0          # max(CYCLES - LEN)
        cyc_by_len = {}

        async def seg(data, seed, ctx):
            nonlocal count, worst
            h, cyc = await bus.segment(data, seed, pad=nonzero_pad(rng), ctx=ctx, count_before=count)
            count += 1
            worst = max(worst, cyc - len(data))
            cyc_by_len[len(data)] = cyc
            return h

        # 先放一段满长度的随机数据，让后面的短段身后有非零的旧字节
        await seg(rand_bytes(rng, 4096), rng.getrandbits(32), "预填 ")

        # 合同里的装法例子："test"，种子 0 -> 0xBA6BD213（常数，独立于模型）
        h = await seg(b"test", 0, '"test" ')
        assert h == TEST_VALUE, f'"test"/种子 0 读得 {h:#x}，应为 {TEST_VALUE:#x}'

        # 长度 0..64 与 4033..4096 每个长度各一段；种子轮流 0、1、0xFFFFFFFF、随机
        lengths = list(range(0, 65)) + list(range(4033, 4097))
        for n, L in enumerate(lengths):
            seed = SEEDS[n % 4] if n % 4 < 3 else rng.getrandbits(32)
            await seg(rand_bytes(rng, L), seed, f"边界 #{n} ")

        # 随机长度 0..4096 均匀，随机种子（每 4 段夹一个特殊种子）
        rems = [0, 0, 0, 0]
        for n in range(300):
            L = rng.randint(0, 4096)
            rems[L & 3] += 1
            seed = SEEDS[n % 3] if n % 4 == 0 else rng.getrandbits(32)
            await seg(rand_bytes(rng, L), seed, f"随机 #{n} ")

        # 特殊内容：全 0、全 0xFF，满长度和非 4 倍数长度
        for L in (4096, 4095, 1, 3):
            for b in (0x00, 0xFF):
                await seg(bytes([b]) * L, 0xFFFFFFFF if b else 0, f"常数字节 {b:#04x} ")

        c = await bus.rd(COUNT)
        assert c == count, f"cycle {bus.cycle}: 结束时 COUNT = {c}，应为 {count}"
        dut._log.info(f"FUNC: {count} 段全部与参考模型相同；随机段余数分布 {rems}；"
                      f"max(CYCLES-LEN) = {worst}；最大读延迟 {bus.max_read_latency} 拍")
        METRICS["segments"] = count
        METRICS["cycles_len0"] = cyc_by_len[0]
        METRICS["cycles_len4096"] = cyc_by_len[4096]
        METRICS["max_cycles_minus_len"] = worst
    finally:
        bus.stop_clock()


@cocotb.test()
async def test_func__stale(dut):
    bus = Bus(dut)
    bus.start_clock()
    try:
        await bus.reset()
        rng = random.Random(0x57A1E)
        count = 0

        async def seg(data, seed, ctx, pad=None, nwords=None):
            nonlocal count
            h, _ = await bus.segment(data, seed, pad=pad, ctx=ctx, count_before=count, nwords=nwords)
            count += 1
            return h

        short_lens = [0, 1, 2, 3, 4, 5, 7, 8, 9, 13, 31, 63, 64, 65, 255, 1001]
        for L in short_lens:
            short = rand_bytes(rng, L)
            seed = rng.getrandbits(32)
            hs = []
            for rep in range(2):
                # 每次先写一段不同的满长度数据（4096 字节）
                await seg(rand_bytes(rng, 4096), rng.getrandbits(32), f"长段(L={L}, 第 {rep} 次) ")
                # 再只写短段需要的 ceil(L/8) 个字；末字里第 L 字节以后放不同的非零随机字节
                hs.append(await seg(short, seed, f"短段(第 {rep} 次) ", pad=nonzero_pad(rng)))
            assert hs[0] == hs[1], (
                f"cycle {bus.cycle}: 同一短段 LEN={L} 在不同旧数据后得到 {hs[0]:#x} 与 {hs[1]:#x}")

        # 主机多写字：整个 512 字都写上随机值，LEN 只取前几个字节
        for L in (0, 5, 37, 4092):
            data = rand_bytes(rng, 4096)
            await bus.write(SEED, 0x1234ABCD)
            await bus.write(LEN, L)
            for k, w in enumerate(pack_words(data)):
                await bus.write(DATA0 + k, w)
            want = murmur3_x86_32(data[:L], 0x1234ABCD)
            await bus.write(CONTROL, START)
            s = bus.cycle
            st, at = await bus.read(STATUS)
            assert st == BUSY, f"cycle {at}: 多写字 LEN={L}：START 后紧跟的读 STATUS = {st:#x}，应为 0x1"
            await bus.wait_done(s, L, f"多写字 LEN={L}：")
            got, at = await bus.read(HASH)
            assert got == want, (
                f"cycle {at}: 写满 512 字、LEN={L}：HASH 读得 {got:#018x}，"
                f"只取前 {L} 字节的参考值为 {want:#018x}")
            count += 1
        await bus.expect(COUNT, count, "结束时 ")
    finally:
        bus.stop_clock()


@cocotb.test()
async def test_cycles(dut):
    """spec 第 3 节的 CYCLES 定义（不是合同的要求，不挂在任何需求名下）：
    CYCLES = 接受 START 的上升沿到 DONE 变 1 的上升沿之间的拍数。
    从总线量：START 后背靠背轮询 STATUS（每 2 拍采样一次），在采样沿 r 第一次看到 DONE，
    说明 DONE 沿 t 满足 r-2 ≤ t ≤ r-1。同一段算两次，第二次轮询错开 1 拍，两个窗口都要含 CYCLES。"""
    bus = Bus(dut)
    bus.start_clock()
    try:
        await bus.reset()
        rng = random.Random(0xC1C1E5)
        for L in (0, 1, 3, 4, 5, 8, 9, 64, 1000, 4095, 4096):
            data = rand_bytes(rng, L)
            seed = rng.getrandbits(32)
            want = murmur3_x86_32(data, seed)
            await bus.load(data, seed, pad=nonzero_pad(rng))
            for offset in (0, 1):
                await bus.write(CONTROL, START)
                s = bus.cycle
                await bus.idle(offset)
                prev = None
                while True:
                    st, r = await bus.read(STATUS)
                    if (st & (BUSY | DONE)) == DONE:
                        break
                    assert r - 1 - s < L + 64 + 2, (
                        f"cycle {r}: LEN={L}：START（cycle {s}）后 {r - 1 - s} 拍仍未完成（STATUS={st:#x}）")
                    prev = r
                lo = (prev - 1 + 1 - s) if prev is not None else 1   # 上一次没看到：t ≥ prev
                hi = r - 1 - s
                cyc, at = await bus.read(CYCLES)
                assert lo <= cyc <= hi, (
                    f"cycle {at}: LEN={L}（轮询错开 {offset} 拍）：CYCLES = {cyc}，"
                    f"但从总线看 DONE 沿离接受 START 的沿 {lo} 到 {hi} 拍（spec 第 3 节的定义）")
                got, at = await bus.read(HASH)
                assert got == want, f"cycle {at}: LEN={L}：HASH {got:#x}，应为 {want:#x}"
                dut._log.info(f"LEN={L} offset={offset}: CYCLES={cyc}，总线窗口 [{lo}, {hi}]")
    finally:
        bus.stop_clock()


RESET_VALUES = ((ID, ID_VALUE), (CONTROL, 0), (STATUS, 0), (SEED, 0), (LEN, 0), (HASH, 0),
                (COUNT, 0), (REJ_COUNT, 0), (IGN_COUNT, 0), (CYCLES, 0))


async def reset_watch(bus, low_edges, after_edges, ctx):
    """rst_n 拉低 low_edges 个上升沿（同步复位，每个沿都采样到 0），再释放；复位期间和释放后 after_edges 拍，
    不发读，逐拍看 reg_rvalid 必须为 0（spec §2：每个读恰好一个应答，没有读就没有 rvalid）。返回时可以驱动。"""
    d = bus.dut
    d.reg_read.value = 0
    d.reg_write.value = 0
    d.rst_n.value = 0
    for i in range(low_edges):
        await RisingEdge(d.clk)
        bus.cycle += 1
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 0, (
            f"cycle {bus.cycle}: {ctx}复位期间（第 {i + 1} 个低电平沿后）没有读，reg_rvalid 却为 1")
    await RisingEdge(d.clk)          # 再一个低电平沿，之后释放
    bus.cycle += 1
    d.rst_n.value = 1
    for j in range(after_edges):
        await RisingEdge(d.clk)
        bus.cycle += 1
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 0, (
            f"cycle {bus.cycle}: {ctx}复位释放后第 {j + 1} 拍，没有读，reg_rvalid 却为 1")
    await RisingEdge(d.clk)
    bus.cycle += 1


async def pulse_reset(bus):
    """rst_n 低一拍（只被一个上升沿采样到），然后释放。"""
    d = bus.dut
    d.rst_n.value = 0
    await bus.edge()
    d.rst_n.value = 1


@cocotb.test()
async def test_reset(dut):
    """复位行为（spec §1、§3 的复位值；合同只规定镜像加载时复位一次，所以不挂任何需求）：
    复位前把各状态弄成非零，复位后都回到复位值；复位期间和释放后不发读时不出 rvalid；
    计算中途（接受 START 后第 1 到 8 个沿）的 1 拍复位让 BUSY/DONE/COUNT/HASH/CYCLES 归零，之后合法段算对。"""
    bus = Bus(dut)
    bus.start_clock()
    try:
        await bus.reset()
        rng = random.Random(0x2E5E7)

        # 1. 复位前把状态弄成非零：一段短的（LEN 1..4）、一次忙时启动、一次越界启动
        for L in (1, 2, 3, 4):
            data = rand_bytes(rng, L)
            await bus.segment(data, rng.getrandbits(32), pad=nonzero_pad(rng), ctx="复位前 ",
                              count_before=L - 1)
        await bus.load(rand_bytes(rng, 2000), 0x5EED)
        await bus.write(CONTROL, START)
        await bus.write(CONTROL, START)               # 紧跟 START 的忙时启动
        await bus.wait_done(bus.cycle - 1, 2000, "复位前忙时启动那段：")
        await bus.write(LEN, 4097)
        await bus.write(CONTROL, START)               # 越界启动
        await bus.expect(STATUS, DONE | 0x4, "复位前越界启动后 ")
        await bus.expect(COUNT, 5, "复位前 ")
        await bus.expect(IGN_COUNT, 1, "复位前 ")
        await bus.expect(REJ_COUNT, 1, "复位前 ")

        # 2. 长复位（6 拍以上），期间及释放后 3 拍不发读、看 rvalid；20 拍后读复位值
        await reset_watch(bus, 6, 3, "长复位 ")
        await bus.idle(20)
        for addr, want in RESET_VALUES:
            await bus.expect(addr, want, "长复位后 ")
        h, _ = await bus.segment(rand_bytes(rng, 100), rng.getrandbits(32), pad=nonzero_pad(rng),
                                 ctx="长复位后 ", count_before=0)

        # 3. 计算中途的 1 拍复位：接受 START 的沿为 s，复位在沿 s+d 被采样（d = 1..8）
        for L in (4, 0, 5):
            for dly in range(1, 9):
                ctx = f"LEN={L} 的段在接受后第 {dly} 个沿复位："
                data = rand_bytes(rng, L)
                await bus.load(data, rng.getrandbits(32), pad=nonzero_pad(rng))
                await bus.write(CONTROL, START)
                await bus.idle(dly - 1)
                await pulse_reset(bus)
                await bus.idle(30)
                for addr, want in RESET_VALUES:
                    await bus.expect(addr, want, ctx)
                # 复位后合法段算对（SEED/LEN 已回到 0，重新全写）
                await bus.segment(rand_bytes(rng, L + 3), rng.getrandbits(32), pad=nonzero_pad(rng),
                                  ctx=ctx + "之后 ", count_before=0)
                await pulse_reset(bus)
                await bus.idle(2)

        # 4. 长段算到一半复位
        await bus.load(rand_bytes(rng, 4096), rng.getrandbits(32))
        await bus.write(CONTROL, START)
        await bus.idle(300)
        st = await bus.rd(STATUS)
        await pulse_reset(bus)
        await bus.idle(30)
        for addr, want in RESET_VALUES:
            await bus.expect(addr, want, f"4096 字节段第 ~300 拍复位（复位前 STATUS={st:#x}）后 ")
        await bus.segment(rand_bytes(rng, 4093), rng.getrandbits(32), pad=nonzero_pad(rng),
                          ctx="中途复位后 ", count_before=0)
    finally:
        bus.stop_clock()


@cocotb.test()
async def test_func__regmap(dut):
    bus = Bus(dut)
    bus.start_clock()
    try:
        await bus.reset()
        rng = random.Random(0x12E6)
        # 复位值（spec 第 3 节）
        for addr, want in ((ID, ID_VALUE), (CONTROL, 0), (STATUS, 0), (SEED, 0), (LEN, 0), (HASH, 0),
                           (COUNT, 0), (REJ_COUNT, 0), (IGN_COUNT, 0), (CYCLES, 0)):
            await bus.expect(addr, want, "复位后 ")

        # SEED [63:32] 写入被忽略、读为 0；LEN 64 位原样读回
        await bus.write(SEED, 0xDEADBEEF12345678)
        await bus.expect(SEED, 0x12345678, "写 SEED=0xdeadbeef12345678 后 ")
        await bus.write(LEN, 0x0000000100000005)
        await bus.expect(LEN, 0x0000000100000005, "写 LEN=0x100000005 后 ")
        await bus.write(LEN, 0xFFFFFFFFFFFFFFFF)
        await bus.expect(LEN, 0xFFFFFFFFFFFFFFFF, "写 LEN=全 1 后 ")

        # 一段，种子高位带垃圾：哈希只取决于低 32 位
        data = rand_bytes(rng, 777)
        seed = 0x9E3779B9
        h, cyc = await bus.segment(data, seed, pad=nonzero_pad(rng), ctx="SEED 高位带垃圾 ",
                                   count_before=0, seed_hi=0xA5A5A5A5)
        await bus.expect(SEED, seed, "该段后 ")
        await bus.expect(LEN, 777, "该段后 ")

        # 写只读寄存器无作用
        for addr in (ID, STATUS, HASH, COUNT, REJ_COUNT, IGN_COUNT, CYCLES):
            await bus.write(addr, 0x5A5A5A5A5A5A5A5A)
        snap = {ID: ID_VALUE, STATUS: DONE, HASH: h, COUNT: 1, REJ_COUNT: 0, IGN_COUNT: 0, CYCLES: cyc}
        for addr, want in snap.items():
            await bus.expect(addr, want, "写只读寄存器后 ")
        # 只写寄存器读为 0
        await bus.expect(CONTROL, 0, "")
        for k in (0, 1, 97, 511):
            await bus.expect(DATA0 + k, 0, "只写的 ")

        # 未映射索引：读 0，写无作用（18 位全译码，不能别名到 0..9 或 DATA）
        unmapped = [0x00A, 0x00F, 0x010, 0x1FF, 0x400, 0x402, 0x405, 0x600, 0x1000 | 0x5, 0x10002,
                    0x10205, 0x20005, 0x20200, 0x3FFFF, 0x3FE05]
        for a in unmapped:
            await bus.expect(a, 0, "未映射 ")
        for a in unmapped:
            await bus.write(a, 0xFFFFFFFFFFFFFFFF)   # 0x20005 若别名到 HASH、0x20200 若别名到 DATA[0]……
        await bus.write(0x20003, 0x1111111111111111)  # 若别名到 SEED
        await bus.write(0x20004, 5)                   # 若别名到 LEN
        await bus.write(0x40 | 0x1, START)            # 0x41 若只译低 4 位会别名到 CONTROL
        await bus.write(0x20001, START)               # 若别名到 CONTROL
        for addr, want in snap.items():
            await bus.expect(addr, want, "写未映射索引后 ")
        await bus.expect(SEED, seed, "写未映射索引后 ")
        await bus.expect(LEN, 777, "写未映射索引后 ")
        # 缓冲没被别名写坏：不重写任何东西再算一次
        await bus.restart(777, h, "写未映射索引后再算同一段：")
        await bus.expect(COUNT, 2, "")

        # 交错读几个不同的寄存器，每个读都拿到自己的值
        for addr, want in ((ID, ID_VALUE), (HASH, h), (COUNT, 2), (SEED, seed), (LEN, 777), (ID, ID_VALUE)):
            await bus.expect(addr, want, "交错读 ")
        METRICS["read_latency_cycles"] = bus.max_read_latency
    finally:
        bus.stop_clock()
