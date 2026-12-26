"""FUNC：27 条合法指令与 Python 参考模型逐位相同（定向边界用例 + 100,000 条寄存器间有依赖的随机指令）。

经端口驱动顶层 rv32_exu。每条指令：写 INSTR，从 t0+1 起每拍读 STATUS 到完成，读 rd，读 RESULT；
最后读全部 32 个寄存器和 COUNT。instructions_checked 只在本测试记录（定向 + 随机的总数）。
"""
import random

import cocotb

import exu_bench as eb
import rv32_model as m

TOP = "rv32_exu"
METRICS = {}

N_RANDOM = 100_000
M32 = m.M32
VALS = [0, 1, M32, 0x7FFFFFFF, 0x80000000, 2, 0xFFFFFFFE, 0x1F, 0x20, 0x21,
        0x80000001, 0x7FFFFFFE, 0x12345678, 0xDEADBEEF]
IMMS = [0, 1, -1, 2047, -2048, 2, -2, 0x555, -0x556, 31, 32]
SHAMTS = [0, 1, 2, 15, 16, 30, 31]


def three_regs(rng):
    return rng.sample(range(1, 32), 3)


def directed_cases(rng):
    """[(setup {reg: val}, ins)]：每条合法指令的边界操作数、移位 0/31、rs1=rs2=rd、x0 作源和目的。"""
    cases = []
    for n in m.R_NAMES:
        for a in VALS:
            for b in VALS:
                ra, rb, rc = three_regs(rng)
                cases.append(({ra: a, rb: b}, m.enc_r(n, rc, ra, rb)))
            r, rc, _ = three_regs(rng)
            cases.append(({r: a}, m.enc_r(n, r, r, r)))        # rs1 = rs2 = rd
            cases.append(({r: a}, m.enc_r(n, rc, r, r)))       # rs1 = rs2 ≠ rd
            ra, rb, rc = three_regs(rng)
            cases.append(({rb: a}, m.enc_r(n, rc, 0, rb)))     # rs1 = x0
            cases.append(({ra: a}, m.enc_r(n, rc, ra, 0)))     # rs2 = x0
            cases.append(({ra: a, rb: VALS[(VALS.index(a) + 3) % len(VALS)]}, m.enc_r(n, ra, ra, rb)))  # rd = rs1
            cases.append(({ra: a, rb: VALS[(VALS.index(a) + 5) % len(VALS)]}, m.enc_r(n, rb, ra, rb)))  # rd = rs2
        for a, b in ((M32, 7), (0x80000000, M32), (5, 3)):
            ra, rb, _ = three_regs(rng)
            cases.append(({ra: a, rb: b}, m.enc_r(n, 0, ra, rb)))  # rd = x0
        cases.append(({}, m.enc_r(n, 0, 0, 0)))
    for n in m.I_NAMES:
        for a in VALS:
            for imm in IMMS:
                ra, rc, _ = three_regs(rng)
                cases.append(({ra: a}, m.enc_i(n, rc, ra, imm)))
            ra, _, _ = three_regs(rng)
            cases.append(({ra: a}, m.enc_i(n, ra, ra, rng.choice(IMMS))))   # rd = rs1
        for imm in IMMS:
            rc = rng.randrange(1, 32)
            cases.append(({}, m.enc_i(n, rc, 0, imm)))                     # rs1 = x0
        ra = rng.randrange(1, 32)
        cases.append(({ra: 0x80000000}, m.enc_i(n, 0, ra, -1)))            # rd = x0
    for n in m.SH_NAMES:
        for a in VALS:
            for sh in SHAMTS:
                ra, rc, _ = three_regs(rng)
                cases.append(({ra: a}, m.enc_i(n, rc, ra, sh)))
            ra = rng.randrange(1, 32)
            cases.append(({ra: a}, m.enc_i(n, ra, ra, 31)))                # rd = rs1
        cases.append(({}, m.enc_i(n, 7, 0, 31)))
        ra = rng.randrange(1, 32)
        cases.append(({ra: 0x80000000}, m.enc_i(n, 0, ra, 31)))
    return cases


@cocotb.test(timeout_time=400, timeout_unit="ms")
async def test_func(dut):
    """FUNC：定向边界用例 + 100,000 条依赖随机指令，每条读回 rd 与 RESULT，最后读全部寄存器。"""
    bus = eb.Bus(dut, max_edges=12_000_000)
    exu = eb.Exu(bus)
    await exu.start()
    rng = random.Random(0xF0C0_2026)

    init = [0] + [rng.choice(VALS) if i < 8 else rng.getrandbits(32) for i in range(1, 32)]
    await exu.fill_regs(rng, init)
    await exu.check_all_regs("初值写入后")

    cases = directed_cases(rng)
    for k, (setup, ins) in enumerate(cases):
        for r, v in setup.items():
            await exu.set_reg(r, v)
        await exu.run(ins, ctx=f"定向第 {k} 条")
    n_dir = len(cases)
    await exu.check_all_regs(f"{n_dir} 条定向用例之后")
    await exu.expect(eb.COUNT, exu.count, "定向用例之后")

    stream = m.Stream(rng, exu.regs)
    counts = {n: 0 for n in m.ALL_NAMES}
    for i in range(N_RANDOM):
        hw, ins = stream.next()
        for r, v in hw:          # 主机先给一个源寄存器写新值（防止依赖链退化，见测试计划）
            await exu.set_reg(r, v)
        counts[m.decode(ins)[0]] += 1
        await exu.run(ins, ctx=f"随机第 {i} 条")
        stream.commit(ins)
        if i % 10_000 == 9_999:
            await exu.expect(eb.COUNT, exu.count, f"随机第 {i} 条之后")
            await exu.expect(eb.ILLCNT, 0, f"随机第 {i} 条之后")
    await exu.check_all_regs("随机序列结束后（全部 32 个寄存器）")
    await exu.expect(eb.COUNT, exu.count, "结束时")
    await exu.expect(eb.ILLCNT, 0, "结束时")
    assert min(counts.values()) > 0, f"随机序列没有覆盖每条指令：{counts}"
    st = stream.stats()
    assert st["dependent"] >= 0.7 * N_RANDOM, f"依赖比例不足：{st}"
    dut._log.info(f"定向 {n_dir} 条，随机 {N_RANDOM} 条，共 {bus.t} 拍；依赖统计 {st}；各指令条数 {counts}")
    METRICS["instructions_checked"] = n_dir + N_RANDOM
