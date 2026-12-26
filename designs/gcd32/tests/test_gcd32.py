"""gcd32 顶层的测试：FUNC、CYCLES、BOUND、REGS（合同版本 1，spec/architecture.md）。

只经 softreg 端口驱动和观察（spec 7.1）。期望值：结果用 math.gcd，拍数用 spec 4.4 的模型，
寄存器行为按 spec 第 3、4、5 节。时钟 10 ns（shell 的 100 MHz）。
"""
import math
import random

import cocotb

from gcd_bench import Bus, gcd_op, POLL_LIMIT
from gcd_ref import (MASK32, MASK64, REG_ID, REG_A, REG_B, REG_CTRL, REG_STATUS, REG_RESULT,
                     REG_CYCLES, ID_VALUE, ST_BUSY, ST_DONE, BOUND_CYCLES, SPEC_EXAMPLES,
                     expect, gcd32_model, boundary_pairs, worst_pairs, searched_worst, random_pair)

TOP = "gcd32"
METRICS = {}

N_RANDOM_FUNC = 100_000


def _hi(rng, p=0.25):
    """操作数写入的 [63:32]：spec 第 3 节说写入时被忽略；一部分写带随机高位。"""
    return rng.getrandbits(32) if rng.random() < p else 0


def _ctrl(rng, p=0.2):
    """启动写：reg_wdata[0] = 1，其余位无作用（spec 第 3 节）。"""
    return (rng.getrandbits(64) | 1) if rng.random() < p else 1


# --------------------------------------------------------------------------- FUNC
@cocotb.test()
async def test_func(dut):
    """FUNC：边界类全部输入对 + 10 万组随机数，结果与 math.gcd 相同。"""
    rng = random.Random(0xF0C)
    bus = Bus(dut)
    await bus.reset()
    checked_boundary = 0
    for cls, A, B in boundary_pairs():
        r = await gcd_op(bus, A, B, hi_a=_hi(rng), hi_b=_hi(rng), ctrl=_ctrl(rng), ctx=f"[FUNC 边界 {cls}]",
                         strict_status=False)
        want = math.gcd(A, B)
        assert r.result == want, (f"FUNC 边界类 {cls}：启动沿 {r.e0}，RESULT = {r.result:#x}，"
                                  f"math.gcd({A:#x}, {B:#x}) = {want:#x}")
        checked_boundary += 1
    random_ops = 0
    for i in range(N_RANDOM_FUNC):
        A, B = random_pair(rng)
        r = await gcd_op(bus, A, B, hi_a=_hi(rng, 0.1), hi_b=_hi(rng, 0.1), ctrl=_ctrl(rng, 0.05),
                         gap_ab=(rng.randrange(3) if rng.random() < 0.05 else 0),
                         gap_start=(rng.randrange(3) if rng.random() < 0.05 else 0),
                         ctx=f"[FUNC 随机第 {i} 组]", strict_status=False)
        want = math.gcd(A, B)
        assert r.result == want, (f"FUNC 随机第 {i} 组：启动沿 {r.e0}，RESULT = {r.result:#x}，"
                                  f"math.gcd({A:#x}, {B:#x}) = {want:#x}")
        random_ops += 1
    METRICS["random_ops"] = random_ops
    dut._log.info(f"FUNC：边界类 {checked_boundary} 组、随机 {random_ops} 组全部与 math.gcd 相同")


# --------------------------------------------------------------------------- CYCLES
def _check_cycles(r, tag):
    want_g, want_n = expect(r.A, r.B)
    assert r.result == want_g, (f"{tag}：A={r.A:#x} B={r.B:#x} 启动沿 {r.e0}，RESULT = {r.result:#x}，"
                                f"math.gcd = {want_g:#x}")
    assert r.cycles == r.n_bus, (f"{tag}：A={r.A:#x} B={r.B:#x} 启动沿 E0={r.e0}，从总线外部逐拍读 STATUS 数出 "
                                 f"done 在沿 E0+{r.n_bus} 置位（n={r.n_bus}），CYCLES 寄存器却读出 {r.cycles:#x}")
    assert r.n_bus == want_n, (f"{tag}：A={r.A:#x} B={r.B:#x} 启动沿 E0={r.e0}，总线数出 n = {r.n_bus}，"
                               f"spec 4.4 的模型给出 n = {want_n}")


@cocotb.test()
async def test_cycles(dut):
    """CYCLES：每拍读 STATUS 从外部数出 done 置位的沿，与 CYCLES 寄存器和 spec 4.4 模型逐组对照；
    另有一部分运算每拍读 CYCLES，核对 spec 4.3 的逐拍计数（沿 E0+j 之后读 j，完成后保持 n）。"""
    rng = random.Random(0xC1C)
    bus = Bus(dut)
    await bus.reset()
    ops = 0
    # spec 4.4 样例：结果和 n 都写在 spec 里
    for (A, B), (want_r, want_n) in SPEC_EXAMPLES:
        r = await gcd_op(bus, A, B, ctx="[CYCLES spec 4.4 样例]")
        assert (r.result, r.n_bus, r.cycles) == (want_r, want_n, want_n), (
            f"CYCLES spec 4.4 样例 ({A:#x}, {B:#x})：读到 RESULT={r.result:#x}、总线数出 n={r.n_bus}、"
            f"CYCLES={r.cycles}，spec 写的是 RESULT={want_r:#x}、n={want_n}")
        ops += 1
    pairs = [(a, b) for a, b in worst_pairs()]
    bp = boundary_pairs()
    pairs += [(a, b) for _, a, b in rng.sample(bp, 3000)]
    pairs += [random_pair(rng) for _ in range(20000)]
    rng.shuffle(pairs)
    prev = None
    for i, (A, B) in enumerate(pairs):
        mode = rng.random()
        if mode < 0.08 and prev is not None:
            # 不重写操作数，只再启动一次：用的仍是寄存器里的 A、B
            A, B = prev
            r = await gcd_op(bus, A, B, write_a=False, write_b=False, ctrl=_ctrl(rng),
                             gap_start=rng.randrange(4), ctx=f"[CYCLES 第 {i} 组，只写 CTRL]")
            _check_cycles(r, f"CYCLES 第 {i} 组（只写 CTRL 再启动）")
        elif mode < 0.18:
            # 每拍读 CYCLES：沿 Er 采样的读读到沿 Er-1 之后的值，即 min(Er-1-E0, n)
            _, n = expect(A, B)
            c = f"A={A:#x} B={B:#x} [CYCLES 第 {i} 组，逐拍读 CYCLES]"
            await bus.write(REG_A, (_hi(rng) << 32) | A, ctx=c)
            await bus.write(REG_B, (_hi(rng) << 32) | B, ctx=c)
            await bus.idle(rng.randrange(3), ctx=c)
            await bus.write(REG_CTRL, _ctrl(rng), ctx=c)
            e0 = bus.edge
            for j in range(n + 4):
                v = await bus.read(REG_CYCLES, ctx=c)
                want = min(bus.edge - 1 - e0, n)
                assert v == want, (f"CYCLES 第 {i} 组：沿 {bus.edge}（E0+{bus.edge - e0}）读 CYCLES = {v:#x}，"
                                   f"spec 4.3 要求沿 E0+{bus.edge - 1 - e0} 之后为 {want}（n={n}） {c}")
            await bus.idle(rng.randrange(20), ctx=c)
            s = await bus.read(REG_STATUS, ctx=c)
            assert s == ST_DONE, f"CYCLES 第 {i} 组：完成 {n} 拍后 STATUS = {s:#x}，应为 done（0x2） {c}"
            v = await bus.read(REG_CYCLES, ctx=c)
            assert v == n, f"CYCLES 第 {i} 组：完成后空闲若干拍再读 CYCLES = {v}，spec 4.3 要求保持 n = {n} {c}"
            g = await bus.read(REG_RESULT, ctx=c)
            assert g == math.gcd(A, B), f"CYCLES 第 {i} 组：RESULT = {g:#x}，math.gcd = {math.gcd(A, B):#x} {c}"
        else:
            r = await gcd_op(bus, A, B, hi_a=_hi(rng), hi_b=_hi(rng), ctrl=_ctrl(rng),
                             gap_ab=(rng.randrange(5) if rng.random() < 0.2 else 0),
                             gap_start=(rng.randrange(5) if rng.random() < 0.2 else 0),
                             ctx=f"[CYCLES 第 {i} 组]")
            _check_cycles(r, f"CYCLES 第 {i} 组")
            if rng.random() < 0.05:
                await bus.idle(rng.randrange(40))
                v = await bus.read(REG_CYCLES)
                assert v == r.cycles, (f"CYCLES 第 {i} 组：完成后空闲再读 CYCLES = {v}，"
                                       f"spec 4.3 要求保持到下一次被接受的启动（{r.cycles}）")
        prev = (A, B)
        ops += 1
    METRICS["cycles_ops"] = ops
    dut._log.info(f"CYCLES：{ops} 组运算的拍数全部与外部计数和 spec 4.4 模型一致")


# --------------------------------------------------------------------------- BOUND
@cocotb.test()
async def test_bound(dut):
    """BOUND：随机、边界和 spec 4.5 的构造最坏输入，从总线外部数出的拍数都不超过 70。"""
    rng = random.Random(0xB0D)
    bus = Bus(dut)
    await bus.reset()
    pairs = [(a, b) for _, a, b in boundary_pairs()]
    pairs += worst_pairs()
    pairs += searched_worst(random.Random(0x5EA), tries=40000, keep=400)
    pairs += [random_pair(rng) for _ in range(20000)]
    pairs += [(rng.getrandbits(32), rng.getrandbits(32)) for _ in range(5000)]
    max_n = -1
    arg = None
    for i, (A, B) in enumerate(pairs):
        r = await gcd_op(bus, A, B, ctx=f"[BOUND 第 {i} 组]")
        want = math.gcd(A, B)
        assert r.result == want, (f"BOUND 第 {i} 组：A={A:#x} B={B:#x}，RESULT = {r.result:#x}，math.gcd = {want:#x}")
        assert r.n_bus <= BOUND_CYCLES, (f"BOUND 第 {i} 组：A={A:#x} B={B:#x}，启动在沿 {r.e0} 被接受，"
                                         f"done 在沿 E0+{r.n_bus} 才置位：{r.n_bus} 拍 > {BOUND_CYCLES}")
        if r.n_bus > max_n:
            max_n, arg = r.n_bus, (A, B)
    METRICS["max_cycles"] = max_n
    dut._log.info(f"BOUND：{len(pairs)} 组，最大 {max_n} 拍（A={arg[0]:#x} B={arg[1]:#x}）")


# --------------------------------------------------------------------------- REGS
def _exp_status(er, e0, n):
    """沿 Er 采样的 STATUS 读：读沿 Er-1 之后的值；启动在 E0 被接受，done 在 E0+n 置位。"""
    return ST_BUSY if er - 1 - e0 < n else ST_DONE


async def _read_expect(bus, idx, want, what):
    v = await bus.read(idx, ctx=what)
    assert v == want, f"REGS {what}：沿 {bus.edge} 读索引 {idx} = {v:#x}，应为 {want:#x}"
    return v


async def _check_regs(bus, A, B, status, result, cycles, what):
    for idx, want in ((REG_ID, ID_VALUE), (REG_A, A), (REG_B, B), (REG_CTRL, 0), (REG_STATUS, status),
                      (REG_RESULT, result), (REG_CYCLES, cycles)):
        await _read_expect(bus, idx, want, what)


async def _start_and_track(bus, A1, B1, events, what):
    """写 A1、B1，启动（沿 E0）；之后每拍按 events（偏移 d -> 写 (索引, 数据)）写，其余拍读 STATUS，
    逐拍按 spec 核对 STATUS（运算只按 A1、B1：忙时的写不影响）。返回 (e0, n)。"""
    g1, n1 = expect(A1, B1)
    await bus.write(REG_A, A1, ctx=what)
    await bus.write(REG_B, B1, ctx=what)
    await bus.write(REG_CTRL, 1, ctx=what)
    e0 = bus.edge
    last = max(list(events) + [n1]) + 3
    for d in range(1, last + 1):
        if d in events:
            idx, val = events[d]
            await bus.write(idx, val, ctx=what)
        else:
            v = await bus.read(REG_STATUS, ctx=what)
            want = _exp_status(bus.edge, e0, n1)
            assert v == want, (f"REGS {what}：A1={A1:#x} B1={B1:#x} n={n1}，沿 E0+{d} 读 STATUS = {v:#x}，"
                               f"应为 {want:#x}（忙时的写/启动不得改变本次运算；"
                               f"忙时写的是 {sorted(events.items())}）")
    return e0, n1, g1


@cocotb.test()
async def test_regs(dut):
    """REGS：spec 第 3 节寄存器表和 5.3 的每一条。"""
    rng = random.Random(0x4E6)
    bus = Bus(dut)
    await bus.start()

    # R1 复位期间的读写一律忽略（无 rvalid，不写寄存器，不启动）；复位后第一个沿起读出复位值
    await bus.step(rst_n=0)
    await bus.step(rst_n=0, wr=(REG_A, 0x1234_5678_9ABC_DEF0))
    await bus.step(rst_n=0, rd=REG_ID)
    await bus.step(rst_n=0, wr=(REG_B, 0xFFFF_FFFF_FFFF_FFFF))
    await bus.step(rst_n=0, wr=(REG_CTRL, 1))
    await bus.step(rst_n=0, rd=REG_STATUS)
    await bus.step(rst_n=0)
    v = await bus.step(rst_n=1, rd=REG_ID, ctx="复位释放后第一个采样沿")
    assert v == ID_VALUE, f"REGS R1：rst_n 回到 1 后第一个采样沿读 ID = {v:#x}，应为 {ID_VALUE:#x}（spec 2、3）"
    await _check_regs(bus, 0, 0, 0, 0, 0, "R1 复位值（复位期间写的 A、B、CTRL 必须被忽略）")
    for _ in range(80):
        await _read_expect(bus, REG_STATUS, 0, "R1 复位后空闲：STATUS 保持 0（复位期间的启动写被忽略）")

    # R2 第一次运算：A、B 回读、写启动后紧接着的读看到 busy=1 done=0、CYCLES 从 0 起
    A, B = 0x9E3779B9, 0x7F4A7C15
    g, n = expect(A, B)
    await bus.write(REG_A, (0xDEAD_BEEF << 32) | A)
    await _read_expect(bus, REG_A, A, "R2 A 回读（[63:32] 读 0），写后下一拍")
    await bus.write(REG_B, (0xFFFF_FFFF << 32) | B)
    await _read_expect(bus, REG_B, B, "R2 B 回读（[63:32] 读 0），写后下一拍")
    await bus.write(REG_CTRL, 0xFFFF_FFFF_FFFF_FFFF)  # bit0 = 1：启动
    e0 = bus.edge
    await _read_expect(bus, REG_STATUS, ST_BUSY, "R2 写启动后紧接着的读（沿 E0+1）：busy=1 done=0")
    await _read_expect(bus, REG_CYCLES, 1, "R2 沿 E0+2 读 CYCLES（沿 E0+1 之后的值）= 1")
    await _read_expect(bus, REG_CTRL, 0, "R2 CTRL 读 0")
    while bus.edge - e0 < n + 2:
        v = await bus.read(REG_STATUS)
        want = _exp_status(bus.edge, e0, n)
        assert v == want, f"REGS R2：A={A:#x} B={B:#x} n={n}，沿 E0+{bus.edge - e0} 读 STATUS = {v:#x}，应为 {want:#x}"
    await _check_regs(bus, A, B, ST_DONE, g, n, "R2 完成后各寄存器")

    # R3 全部 2^18 个索引连续读（每拍一个读，每个读下一拍应答）：表外读 0，表内为当前值
    table = {REG_ID: ID_VALUE, REG_A: A, REG_B: B, REG_CTRL: 0, REG_STATUS: ST_DONE, REG_RESULT: g, REG_CYCLES: n}
    for idx in range(1 << 18):
        v = await bus.read(idx)
        want = table.get(idx, 0)
        if v != want:
            assert False, (f"REGS R3：沿 {bus.edge} 读索引 {idx:#x} = {v:#x}，应为 {want:#x}"
                           f"（spec 3：按完整 18 位译码，表外索引读 0）")

    # R4 表外写和只读寄存器的写都被忽略（含 CTRL 的别名写 1）
    junk = []
    for base in (REG_A, REG_B, REG_CTRL, REG_ID, REG_STATUS, REG_RESULT, REG_CYCLES):
        for bit in range(3, 18):
            junk.append(base | (1 << bit))
    junk += [7, 8, 0xF, 0x3FFFF, 0x3FFF8] + [rng.randrange(7, 1 << 18) for _ in range(200)]
    for idx in junk:
        await bus.write(idx, rng.getrandbits(64) | 1)
    for idx in (REG_ID, REG_STATUS, REG_RESULT, REG_CYCLES):
        await bus.write(idx, MASK64)
        await bus.write(idx, 0)
    await _check_regs(bus, A, B, ST_DONE, g, n, "R4 表外写、只读寄存器的写之后各寄存器不变（没有启动）")

    # R5 A、B 回读：读出最近一次写入的低 32 位
    for i in range(300):
        idx = rng.choice((REG_A, REG_B))
        val = rng.getrandbits(64)
        await bus.write(idx, val)
        if idx == REG_A:
            A = val & MASK32
        else:
            B = val & MASK32
        await bus.idle(rng.choice((0, 0, 1, 3)))
        if rng.random() < 0.7:
            await _read_expect(bus, idx, A if idx == REG_A else B, f"R5 第 {i} 次写后回读")
    await _read_expect(bus, REG_A, A, "R5 A 最终回读")
    await _read_expect(bus, REG_B, B, "R5 B 最终回读")
    # A、B 的改写不改变 RESULT/STATUS/CYCLES（空闲时不运算）
    await _read_expect(bus, REG_STATUS, ST_DONE, "R5 改写操作数后 STATUS 仍为 done")
    await _read_expect(bus, REG_RESULT, g, "R5 改写操作数后 RESULT 不变（空闲不运算）")
    await _read_expect(bus, REG_CYCLES, n, "R5 改写操作数后 CYCLES 不变")

    # R6 同一拍读写同一寄存器：写照常生效，读应答沿之前的值（spec 5.3）
    old = A
    newv = rng.getrandbits(32)
    v = await bus.step(rd=REG_A, wr=(REG_A, newv))
    assert v == old, f"REGS R6：同拍读写 A，读到 {v:#x}，应为写之前的 {old:#x}（spec 5.3）"
    A = newv
    await _read_expect(bus, REG_A, A, "R6 同拍读写之后再读 A：新值")

    # R7 CTRL 写 bit0 = 0 无作用：不启动，done、RESULT、CYCLES 不变
    for val in (0, 2, 0xFFFF_FFFF_FFFF_FFFE, 0x8000_0000_0000_0000):
        await bus.write(REG_CTRL, val)
        for _ in range(3):
            await _read_expect(bus, REG_STATUS, ST_DONE, f"R7 写 CTRL = {val:#x}（bit0=0）后 STATUS 仍为 done，没有启动")
    await _read_expect(bus, REG_RESULT, g, "R7 bit0=0 的 CTRL 写之后 RESULT 不变")
    await _read_expect(bus, REG_CYCLES, n, "R7 bit0=0 的 CTRL 写之后 CYCLES 不变")

    # R8 done 一直保持到下一次被接受的启动，RESULT 在 done 期间不变
    for _ in range(150):
        idx = rng.choice((REG_STATUS, REG_RESULT, REG_CYCLES))
        await _read_expect(bus, idx, {REG_STATUS: ST_DONE, REG_RESULT: g, REG_CYCLES: n}[idx],
                           "R8 空闲期间 done/RESULT/CYCLES 保持")

    # R9 忙时的启动被忽略（含完成沿 E0+n 上的启动），没有排队；E0+n+1 的启动被接受
    cases = [(1 << 31, 1 << 31), (0xFFFFFFFF, 0x80000000), (0x9E3779B9, 0x7F4A7C15), (0, 0), (0, 77), (12, 18)]
    for A1, B1 in cases:
        _, n1 = expect(A1, B1)
        offs = sorted({d for d in (1, 2, 3, n1 // 2, n1 - 1, n1) if 1 <= d <= n1})
        for d in offs:
            what = f"R9 忙时启动：A1={A1:#x} B1={B1:#x}，沿 E0+{d} 写 CTRL=1"
            e0, n1, g1 = await _start_and_track(bus, A1, B1, {d: (REG_CTRL, 1)}, what)
            for _ in range(60):
                await _read_expect(bus, REG_STATUS, ST_DONE, what + "；完成后 STATUS 保持 done（不排队再启动）")
            await _read_expect(bus, REG_RESULT, g1, what + "；RESULT")
            await _read_expect(bus, REG_CYCLES, n1, what + "；CYCLES = n（忽略的启动不清零计数）")
        # 运算期间改写 A、B 并再写启动：都不影响本次；下一次启动用新值
        A2, B2 = rng.getrandbits(32), rng.getrandbits(32)
        if n1 >= 4:
            ev = {1: (REG_A, A2), 2: (REG_B, B2), n1 - 1 if n1 - 1 > 2 else 3: (REG_CTRL, 1)}
            what = f"R9 忙时改写操作数：A1={A1:#x} B1={B1:#x} 忙时写 A={A2:#x} B={B2:#x} 并再启动"
            e0, n1, g1 = await _start_and_track(bus, A1, B1, ev, what)
            await _check_regs(bus, A2, B2, ST_DONE, g1, n1, what + "（A、B 回读新值，结果仍是 A1、B1 的）")
            r = await gcd_op(bus, A2, B2, write_a=False, write_b=False, ctx="R9 下一次启动用忙时写入的新值")
            g2, n2 = expect(A2, B2)
            assert (r.result, r.cycles, r.n_bus) == (g2, n2, n2), (
                f"REGS R9：只写 CTRL 再启动，应按 A={A2:#x} B={B2:#x} 得 RESULT={g2:#x}、n={n2}；"
                f"读到 RESULT={r.result:#x} CYCLES={r.cycles} 总线数出 n={r.n_bus}")
        # 完成后下一拍（E0+n+1）的启动被接受：沿 E0+n+2 的读看到 busy
        g1, n1 = expect(A1, B1)
        await bus.write(REG_A, A1)
        await bus.write(REG_B, B1)
        await bus.write(REG_CTRL, 1)
        e0 = bus.edge
        await bus.idle(n1 - 1)
        await bus.write(REG_A, A2)  # 沿 E0+n 写 A：下一次启动用它
        await bus.write(REG_CTRL, 1)  # 沿 E0+n+1：接受
        e1 = bus.edge
        assert e1 == e0 + n1 + 1
        _, nb = expect(A2, B1)
        await _read_expect(bus, REG_STATUS, ST_BUSY, f"R9 沿 E0+n+1 的启动被接受：下一读 busy=1（A1={A1:#x} B1={B1:#x}）")
        await _read_expect(bus, REG_CYCLES, 1, "R9 新运算沿 E1+2 读 CYCLES（沿 E1+1 之后）= 1")
        while bus.edge - e1 < nb + 2:
            await bus.read(REG_STATUS)
        await _read_expect(bus, REG_STATUS, ST_DONE, "R9 第二次运算完成")
        await _read_expect(bus, REG_RESULT, math.gcd(A2, B1), f"R9 第二次运算 RESULT = gcd({A2:#x}, {B1:#x})")
        await _read_expect(bus, REG_CYCLES, nb, "R9 第二次运算 CYCLES")

    # R10 运算中途复位：所有寄存器回到复位值，运算不继续；复位期间读不应答
    A1, B1 = 1 << 31, 1 << 31
    await bus.write(REG_A, A1)
    await bus.write(REG_B, B1)
    await bus.write(REG_CTRL, 1)
    await bus.idle(10)
    await bus.step(rst_n=0, rd=REG_STATUS)
    await bus.step(rst_n=0, wr=(REG_CTRL, 1))
    await bus.step(rst_n=0, rd=REG_RESULT)
    v = await bus.step(rst_n=1, rd=REG_STATUS)
    assert v == 0, f"REGS R10：运算中途复位后第一个沿读 STATUS = {v:#x}，应为复位值 0"
    await _check_regs(bus, 0, 0, 0, 0, 0, "R10 运算中途复位后各寄存器为复位值")
    for _ in range(80):
        await _read_expect(bus, REG_STATUS, 0, "R10 复位后运算不继续，STATUS 保持 0")
    await _read_expect(bus, REG_RESULT, 0, "R10 复位后 RESULT 保持 0")

    # R11 复位后只写一部分操作数：未写的为复位值 0
    for which in ("A", "B", "none"):
        A1, B1 = rng.getrandbits(32) | 0x100, rng.getrandbits(32) | 0x100
        await bus.write(REG_A, A1)
        await bus.write(REG_B, B1)
        await bus.write(REG_CTRL, 1)
        await bus.idle(70)
        await bus.step(rst_n=0)
        await bus.step(rst_n=0)
        await bus.step(rst_n=1)
        a = A1 if which == "A" else 0
        b = B1 if which == "B" else 0
        await _check_regs(bus, 0, 0, 0, 0, 0, f"R11 复位后（{which}）")
        if which == "A":
            await bus.write(REG_A, a)
        if which == "B":
            await bus.write(REG_B, b)
        r = await gcd_op(bus, a, b, write_a=False, write_b=False, ctx=f"R11 复位后只写 {which}")
        assert (r.result, r.cycles, r.n_bus) == (math.gcd(a, b), 1, 1), (
            f"REGS R11：复位后只写 {which}（A={a:#x} B={b:#x}，未写的应为复位值 0），"
            f"应得 RESULT={math.gcd(a, b):#x}、n=1；读到 RESULT={r.result:#x} CYCLES={r.cycles} 总线数出 n={r.n_bus}")

    # R12 一串背靠背运算（每次完成后下一拍就写），每组都核对 STATUS 序列、RESULT、CYCLES
    for i in range(300):
        A1, B1 = random_pair(rng)
        r = await gcd_op(bus, A1, B1, ctx=f"R12 第 {i} 组")
        g1, n1 = expect(A1, B1)
        assert (r.result, r.cycles) == (g1, n1), (f"REGS R12 第 {i} 组：A={A1:#x} B={B1:#x}，RESULT={r.result:#x} "
                                                  f"CYCLES={r.cycles}，应为 {g1:#x}、{n1}")
        await _read_expect(bus, REG_A, A1, f"R12 第 {i} 组完成后 A 回读")
        await _read_expect(bus, REG_B, B1, f"R12 第 {i} 组完成后 B 回读")
    dut._log.info("REGS：寄存器表、复位、5.3 的同沿规则全部成立")
