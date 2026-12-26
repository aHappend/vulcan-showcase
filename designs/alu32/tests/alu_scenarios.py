"""alu32 的测试场景（只经端口）：test_alu32.py（FUNC、EDGE、REGMAP）和 test_probe_mutants.py 共用。"""
import itertools
import random

from alu_bus import Bus
from alu_ref import (ADDR_SPACE, AND, DEFINED_OPS, ID, ID_VALUE, M32, OP_A, OP_B, OPCODE,
                     RESET_RESULT, RESULT, SLT, SLTU, SRA, SUB, UNDEFINED_OPS, compare_bits,
                     edge_ops, opname, rand_operands, result_word)

def hi_garbage(rng, value, keep_bits):
    """一半的写在被忽略的高位放随机值。"""
    if rng.random() < 0.5:
        return value | (rng.getrandbits(64 - keep_bits) << keep_bits)
    return value


async def func_scenario(dut, FUNC_OPS, METRICS):
    """FUNC：FUNC_OPS 次随机运算（10 种定义操作），每次写 OP_A、OP_B、OPCODE 后读 RESULT，逐位比对。"""
    bus = Bus(dut)
    bus.phase = "FUNC"
    await bus.begin()
    rng = random.Random(0xF0C0_2026)
    per_op = {op: 0 for op in DEFINED_OPS}
    n_eq = n_sdiff = n_zero = 0
    write = bus.write
    for i in range(FUNC_OPS):
        a, b = rand_operands(rng)
        op = DEFINED_OPS[rng.randrange(10)]
        per_op[op] += 1
        eq, lt, ltu = compare_bits(a, b)
        n_eq += eq
        n_sdiff += lt != ltu
        if result_word(a, b, op) == 0:
            n_zero += 1
        wa = hi_garbage(rng, a, 32)
        wb = hi_garbage(rng, b, 32)
        wo = hi_garbage(rng, op, 4)
        r = rng.random()
        if r < 0.90:
            await write(OP_A, wa)
            await write(OP_B, wb)
            await write(OPCODE, wo)
        else:
            seq = [(OP_A, wa), (OP_B, wb), (OPCODE, wo)]
            rng.shuffle(seq)
            for addr, data in seq:
                await write(addr, data)
        if r > 0.97:
            await bus.idle(rng.randint(1, 3))
        await bus.read(RESULT)
    await bus.drain()
    METRICS["vectors"] = bus.compared_result
    assert bus.compared_result == FUNC_OPS, (
        f"比对的 RESULT 读 {bus.compared_result}，应为 {FUNC_OPS}")
    # 激励自检：每类都真的跑到
    for op, n in per_op.items():
        assert n >= FUNC_OPS * 0.09, f"台架自检：{opname(op)} 只跑了 {n} 次"
    assert n_eq >= FUNC_OPS * 0.05, f"台架自检：EQ=1 只有 {n_eq} 次"
    assert n_sdiff >= FUNC_OPS * 0.10, f"台架自检：LT≠LTU 只有 {n_sdiff} 次"
    assert n_zero >= FUNC_OPS * 0.01, f"台架自检：结果字为 0 只有 {n_zero} 次"
    dut._log.info(f"FUNC：比对 {bus.compared_result} 次运算；每种操作 {per_op}；EQ=1 {n_eq}，"
                  f"LT≠LTU {n_sdiff}，结果字为 0 {n_zero}；读延迟分布 {bus.lat}")


def carry_span_ops(rng):
    """任意起点、任意长度的进位链：在第 m 位产生进位（a、b 该位都为 1），经第 m+1..n 位传播（a、b 该位相反），
    第 n+1 位吸收（都为 0），其余位随机。对 0 ≤ m ≤ n ≤ 31 的每一段做 ADD；用 b 的反码做 SUB、SLTU、SLT
    （a − ~b = a + b + 1，同一条链经过减法器和比较器）。前缀加法器每个节点的产生/传播项都被某一段单独用到。"""
    out = []
    for m in range(32):
        for n in range(m, 32):
            a = rng.getrandbits(32)
            b = rng.getrandbits(32)
            a |= 1 << m
            b |= 1 << m
            for k in range(m + 1, n + 1):
                b = (b & ~(1 << k)) | ((~a) & (1 << k))
            if n + 1 < 32:
                a &= ~(1 << (n + 1))
                b &= ~(1 << (n + 1))
            a &= M32
            b &= M32
            out.append((a, b, ADD_OP, "carry_span"))
            nb = (~b) & M32
            for op in (SUB, SLTU, SLT):
                out.append((a, nb, op, "carry_span"))
    return out


ADD_OP = 0x0


async def edge_scenario(dut, METRICS):
    """EDGE：边界运算表 edge_ops() 全部逐位比对。"""
    rng = random.Random(0xED6E)
    bus = Bus(dut, garbage=rng)
    bus.phase = "EDGE"
    await bus.begin()
    ops = edge_ops() + carry_span_ops(random.Random(0xCA22))
    classes = {}
    for i, (a, b, op, cls) in enumerate(ops):
        classes[cls] = classes.get(cls, 0) + 1
        bus.phase = f"EDGE {cls} #{i} {opname(op)}(0x{a:08x}, 0x{b:08x})"
        if i % 2:
            await bus.write(OP_A, hi_garbage(rng, a, 32))
            await bus.write(OP_B, hi_garbage(rng, b, 32))
            await bus.write(OPCODE, hi_garbage(rng, op, 4))
        else:
            await bus.write(OPCODE, op)
            await bus.write(OP_B, b)
            await bus.write(OP_A, a)
        if i % 7 == 3:
            await bus.idle(1)
        await bus.read(RESULT)
    bus.phase = "EDGE 排空"
    await bus.drain()
    METRICS["edge_ops"] = bus.compared_result
    assert bus.compared_result == len(ops), f"比对 {bus.compared_result} 次，边界表有 {len(ops)} 次"
    for cls in ("pairs5", "shift", "shift_all", "sign_diff", "same_sign", "carry", "one_bit", "carry_span"):
        assert classes.get(cls, 0) > 0, f"台架自检：边界类 {cls} 没有运算"
    assert classes["pairs5"] == 400, f"台架自检：五值两两组合 × 16 操作码应为 400，实为 {classes['pairs5']}"
    dut._log.info(f"EDGE：比对 {bus.compared_result} 次；各类 {classes}")


async def read_all(bus, lits=None):
    for addr in (OP_A, OP_B, OPCODE, RESULT, ID):
        lit = None if lits is None else lits.get(addr)
        await bus.read(addr, lit=lit)


async def regmap_scenario(dut, METRICS):
    """REGMAP：复位值、A-2/A-3、高位忽略、只读、18 位全译码、未定义操作码、rvalid 一拍、L 恒定且 1..4、背靠背。"""
    rng = random.Random(0x4E6A)
    bus = Bus(dut, garbage=rng)

    # P0 复位（A-1、A-2）：复位沿上的写和读都应被忽略；释放后第一个沿就读
    bus.phase = "P0 复位"
    await bus.begin(reset_edges=0)
    await bus.reset(1, wr=OP_A, wdata=0xFFFFFFFFFFFFFFFF)
    await bus.reset(1, rd=RESULT)
    await bus.reset(1, wr=OPCODE, wdata=SRA)
    await bus.reset(1, wr=OP_B, wdata=0x1234)
    bus.phase = "P0 复位后第一拍读（A-2）"
    await bus.read(RESULT, lit=RESET_RESULT)
    await read_all(bus, {OP_A: 0, OP_B: 0, OPCODE: 0, RESULT: RESET_RESULT, ID: ID_VALUE})
    await bus.read(ID, lit=ID_VALUE)
    await bus.drain()

    # P1 写入的高位被忽略、读出为 0
    bus.phase = "P1 高位忽略"
    await bus.write(OP_A, 0xDEADBEEFCAFEF00D)
    await bus.write(OP_B, 0x123456789ABCDEF0)
    await bus.write(OPCODE, 0xFFFFFFFFFFFFFFF8)
    await read_all(bus, {OP_A: 0xCAFEF00D, OP_B: 0x9ABCDEF0, OPCODE: SUB,
                         RESULT: result_word(0xCAFEF00D, 0x9ABCDEF0, SUB), ID: ID_VALUE})
    await bus.write(OP_A, 0xFFFFFFFF00000000)
    await bus.write(OPCODE, 0xABCDEF0123456780)
    await read_all(bus, {OP_A: 0, OPCODE: 0, RESULT: result_word(0, 0x9ABCDEF0, 0)})
    await bus.write(OP_B, 0xFFFFFFFFFFFFFFFF)
    await bus.write(OPCODE, 0xFFFFFFFFFFFFFFFF)
    await read_all(bus, {OP_B: 0xFFFFFFFF, OPCODE: 0xF, RESULT: result_word(0, 0xFFFFFFFF, 0xF)})
    await bus.drain()

    # P2 RESULT、ID 写入无效
    bus.phase = "P2 只读寄存器写无效"
    await bus.write(OP_A, 0x0F0F1234)
    await bus.write(OP_B, 0x00000007)
    await bus.write(OPCODE, SRA)
    want = {OP_A: 0x0F0F1234, OP_B: 7, OPCODE: SRA, RESULT: result_word(0x0F0F1234, 7, SRA), ID: ID_VALUE}
    for data in (0xFFFFFFFFFFFFFFFF, 0, rng.getrandbits(64), 0x0000000100000000):
        await bus.write(RESULT, data)
        await bus.read(RESULT, lit=want[RESULT])
        await bus.write(ID, data)
        await bus.read(ID, lit=ID_VALUE)
        await read_all(bus, want)
    await bus.drain()

    # P3 未定义地址：整个 18 位空间每个地址读一次；别名与随机未定义地址写入无效
    bus.phase = "P3 全地址读"
    await bus.write(OP_A, 0x13579BDF)
    await bus.write(OP_B, 0x2468ACE0)
    await bus.write(OPCODE, AND)
    want = {OP_A: 0x13579BDF, OP_B: 0x2468ACE0, OPCODE: AND,
            RESULT: result_word(0x13579BDF, 0x2468ACE0, AND), ID: ID_VALUE}
    for addr in range(ADDR_SPACE):
        await bus.read(addr, lit=want.get(addr, 0))
    await bus.drain()
    bus.phase = "P3 别名写"
    for k in range(3, 18):
        for j in range(5):
            addr = (1 << k) | j
            await bus.write(addr, rng.getrandbits(64))
            await bus.read(j, lit=want[j])
            await bus.read(addr, lit=0)
    for addr in (0x3FFFF, 0x3FFFC, 0x3FFFD, 0x3FFFE, 0x3FFFB, 0x2AAAA, 0x15555, 0x00005, 0x00007, 0x00008):
        await bus.write(addr, 0xFFFFFFFFFFFFFFFF)
        await read_all(bus, want)
    bus.phase = "P3 随机未定义地址写"
    for i in range(2000):
        addr = rng.randrange(5, ADDR_SPACE)
        await bus.write(addr, rng.getrandbits(64))
        if i % 100 == 99:
            await read_all(bus, want)
    await read_all(bus, want)
    await bus.drain()

    # P4 未定义操作码：结果 0，比较位照常
    bus.phase = "P4 未定义操作码"
    pairs = [(0, 0), (1, 2), (2, 1), (0x80000000, 1), (1, 0x80000000), (0xFFFFFFFF, 0xFFFFFFFF),
             (0x7FFFFFFF, 0x80000000), (0xFFFFFFFF, 0)]
    while len(pairs) < 24:
        pairs.append(rand_operands(rng))
    for op in UNDEFINED_OPS:
        for a, b in pairs:
            w = result_word(a, b, op)
            eq, lt, ltu = compare_bits(a, b)
            assert w == (eq << 32) | (lt << 33) | (ltu << 34), "台架自检：未定义操作码的模型结果不为 0"
            await bus.write(OP_A, a)
            await bus.write(OP_B, b)
            await bus.write(OPCODE, hi_garbage(rng, op, 4))
            await bus.read(RESULT, lit=w)
    await bus.drain()

    # P5 背靠背与快照（A-6、A-7）
    bus.phase = "P5a 写后下一拍读"
    for reg in (OP_A, OP_B, OPCODE):
        for _ in range(8):
            await bus.write(reg, rng.getrandbits(64))
            await bus.read(reg)
            await bus.write(reg, rng.getrandbits(64))
            await bus.read(RESULT)
    await bus.drain()
    bus.phase = "P5b 读后紧接着写（快照）"
    for d in range(1, 7):
        for perm in itertools.permutations((OP_A, OP_B, OPCODE)):
            await bus.write(OP_A, rng.getrandbits(32))
            await bus.write(OP_B, rng.getrandbits(32))
            await bus.write(OPCODE, DEFINED_OPS[rng.randrange(10)])
            await bus.read(RESULT)
            for i in range(d):
                reg = perm[i % 3]
                await bus.write(reg, rng.getrandbits(32) if reg != OPCODE else rng.randrange(16))
            await bus.read(RESULT)
            await bus.read(OPCODE)
    await bus.drain()
    bus.phase = "P5c 连续读"
    cyc = (OP_A, OP_B, OPCODE, RESULT, ID, 5, 0x20000, 0x3FFFF, RESULT, RESULT)
    for i in range(2000):
        await bus.read(cyc[i % len(cyc)])
    await bus.drain()
    bus.phase = "P5d 逐拍随机流量"
    for _ in range(30000):
        c = rng.random()
        if c < 0.2:
            await bus.idle()
        elif c < 0.6:
            r = rng.random()
            addr = rng.randrange(5) if r < 0.85 else rng.randrange(5, ADDR_SPACE)
            await bus.read(addr)
        else:
            r = rng.random()
            if r < 0.9:
                addr = rng.randrange(3)
            elif r < 0.95:
                addr = rng.choice((RESULT, ID))
            else:
                addr = rng.randrange(5, ADDR_SPACE)
            if addr == OPCODE:
                data = hi_garbage(rng, rng.randrange(16), 4)
            else:
                data = hi_garbage(rng, rand_operands(rng)[0], 32)
            await bus.write(addr, data)
    await bus.drain()

    # P6 复位与在途读（A-3）
    for k in range(1, 7):
        bus.phase = f"P6 复位前 {k} 拍连续读"
        await bus.write(OP_A, 0x80000000 | rng.getrandbits(31))
        await bus.write(OP_B, 0x00000010 | rng.getrandbits(32))
        await bus.write(OPCODE, SRA)
        await bus.idle(2)
        for i in range(k):
            await bus.read((RESULT, OP_A, OP_B, OPCODE, ID)[i % 5])
        await bus.reset(1, rd=RESULT)
        await bus.reset(1, wr=OP_A, wdata=0xFFFFFFFF)
        bus.phase = f"P6 复位前 {k} 拍连续读，释放后"
        await bus.read(RESULT, lit=RESET_RESULT)
        await read_all(bus, {OP_A: 0, OP_B: 0, OPCODE: 0, RESULT: RESET_RESULT, ID: ID_VALUE})
        await bus.drain()
    bus.phase = "P6 长复位"
    await bus.write(OP_A, 0xFFFFFFFF)
    await bus.write(OP_B, 0x7FFFFFFF)
    await bus.write(OPCODE, SLT)
    for addr in (RESULT, OP_A, RESULT, ID):
        await bus.read(addr)
    await bus.reset(5, rd=RESULT)
    await bus.read(RESULT, lit=RESET_RESULT)
    await read_all(bus, {OP_A: 0, OP_B: 0, OPCODE: 0, RESULT: RESET_RESULT, ID: ID_VALUE})
    await bus.drain()

    # P6c 最后一个复位沿上的写必须被忽略（A-1：写在复位沿被忽略），每个可写寄存器各一次
    for reg in (OP_A, OP_B, OPCODE):
        for data in (0xFFFFFFFFFFFFFFFF, 0x0000000000000005, rng.getrandbits(64) | 1):
            bus.phase = f"P6c 最后一个复位沿上写 {('OP_A', 'OP_B', 'OPCODE')[reg]}=0x{data:016x}"
            await bus.write(OP_A, 0x80000001 | rng.getrandbits(32))
            await bus.write(OP_B, 0x00000003 | rng.getrandbits(32))
            await bus.write(OPCODE, SRA)
            await bus.reset(1, rd=RESULT)
            await bus.reset(1, wr=reg, wdata=data)
            await read_all(bus, {OP_A: 0, OP_B: 0, OPCODE: 0, RESULT: RESET_RESULT, ID: ID_VALUE})
            await bus.drain()

    # P6d 释放后第一个沿的写必须生效（A-2：rst_n 为 1 的第一个沿起寄存器处于复位值、正常工作）
    for reg, data in ((OP_A, 0x00000005), (OP_B, 0x80000000), (OPCODE, SUB),
                      (OP_A, 0xFFFFFFFF), (OP_B, 0x00000001), (OPCODE, SLTU)):
        bus.phase = f"P6d 释放后第一拍写 {('OP_A', 'OP_B', 'OPCODE')[reg]}=0x{data:x}"
        await bus.write(OP_A, rng.getrandbits(32))
        await bus.write(OP_B, rng.getrandbits(32))
        await bus.write(OPCODE, AND)
        await bus.reset(2)
        await bus.write(reg, data)
        await bus.read(RESULT)
        await bus.read(reg)
        await read_all(bus)
        await bus.drain()

    # P6e 复位期间端口上的各种输入（读、写、各种地址与数据）都不应留下痕迹
    bus.phase = "P6e 复位期间的随机输入"
    for trial in range(8):
        await bus.write(OP_A, rng.getrandbits(32))
        await bus.write(OP_B, rng.getrandbits(32))
        await bus.write(OPCODE, rng.randrange(16))
        for i in range(2 + trial % 4):
            await bus.read(rng.randrange(5))
        for i in range(2 + trial):
            if rng.random() < 0.5:
                await bus.reset(1, rd=rng.choice((0, 1, 2, 3, 4, 0x20003, 0x3FFFF)))
            else:
                await bus.reset(1, wr=rng.randrange(3), wdata=rng.getrandbits(64))
        await bus.read(RESULT, lit=RESET_RESULT)
        await read_all(bus, {OP_A: 0, OP_B: 0, OPCODE: 0, RESULT: RESET_RESULT, ID: ID_VALUE})
        await bus.drain()

    # P6f 复位后只写一部分寄存器（A-2：没写过的寄存器是复位值 0，RESULT 必须按它算）。
    # 复位前三个寄存器都放非 0 的值（OP_B 的低 5 位各不相同），复位后从不写其余寄存器，
    # 每种组合下 RESULT 都和参考模型（未写的寄存器为 0）逐位比对，并读回未写的寄存器为 0。
    names = ("OP_A", "OP_B", "OPCODE")
    vals = [0x80000000, 0xF0F0F0F1, 0xFFFFFFFF, 0x00000001, 0x7FFFFFFF, 0x0000001F, 0x00000020]
    vals += [rng.getrandbits(32) for _ in range(3)]
    subsets = [(OP_A, OPCODE), (OP_B, OPCODE), (OP_A,), (OP_B,), (OPCODE,), (OP_A, OP_B)]
    for trial, subset in enumerate(subsets * 2):
        pre_b = (0x1F, 0x01, 0x10, 0x0F, 0x1E, 0x07, 0x15, 0x0A, 0x11, 0x03, 0x1B, 0x05)[trial]
        bus.phase = f"P6f 复位前 OP_B=0x..{pre_b:02x}，复位后只写 {'+'.join(names[r] for r in subset)}"
        await bus.write(OP_A, rng.getrandbits(32) | 0x80000001)
        await bus.write(OP_B, (rng.getrandbits(32) & ~0x1F) | pre_b)
        await bus.write(OPCODE, SRA if trial % 2 else 0x5)
        await bus.read(RESULT)
        await bus.reset(1 + trial % 3)
        unwritten = {r: 0 for r in (OP_A, OP_B, OPCODE) if r not in subset}
        ops = range(16) if OPCODE in subset else (0,)
        operand_vals = vals if (OP_A in subset or OP_B in subset) else (0,)
        for op in ops:
            for v in operand_vals:
                desc = []
                if OP_A in subset:
                    await bus.write(OP_A, hi_garbage(rng, v, 32))
                    desc.append(f"OP_A=0x{v:08x}")
                if OP_B in subset:
                    vb = v if OP_A not in subset else (v * 0x9E3779B1 + trial) & M32
                    await bus.write(OP_B, hi_garbage(rng, vb, 32))
                    desc.append(f"OP_B=0x{vb:08x}")
                if OPCODE in subset:
                    await bus.write(OPCODE, hi_garbage(rng, op, 4))
                    desc.append(f"OPCODE={opname(op)}")
                bus.phase = (f"P6f 复位后只写 {'+'.join(names[r] for r in subset)}（"
                             f"{', '.join(desc)}；未写的寄存器应为 0）")
                await bus.read(RESULT)
        await read_all(bus, unwritten)
        await bus.drain()

    # P7 汇总：每次读一拍 rvalid（配对器全程判定）、L 恒定且 1..4、读的总账
    bus.phase = "P7 汇总"
    lats = sorted(bus.lat)
    assert len(lats) == 1, f"读应答延迟不恒定：延迟 -> 次数 {bus.lat}（A-5 要求 L 对每次读都相同）"
    L = lats[0]
    assert 1 <= L <= 4, f"读应答延迟 L = {L}，A-5 要求 1 ≤ L ≤ 4"
    assert bus.dropped > 0, "台架自检：P6 没有丢弃任何在途读"
    METRICS["read_latency_cycles"] = L
    dut._log.info(f"REGMAP：发读 {bus.issued}、应答 {bus.answered}、复位丢弃 {bus.dropped}；L = {L}")
