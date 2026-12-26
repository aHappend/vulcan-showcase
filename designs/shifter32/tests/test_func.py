"""FUNC：经 softreg 总线驱动顶层 shifter32，192 个 (OPCODE, s) 组合每个至少 1,000 组数据（随机加边界），
结果与合同定义的参考模型（tests/shifter_ref.py）逐位相同；读与写之间隔几拍都一样（spec §4）。

激励（种子固定 FUNC_SEED）：
- 每个组合：边界组（非 FSR：A 取 E 的 6 个值；FSR：(A, B) 取 E×E 全部 36 对，含 (0,0)）+ 1,000 组随机数据
  （A、B 一半均匀随机，一半是结构化值：单 1 位、单 0 位、低/高位连续 1、E 附近的值）。全部打乱。
- 每次运算按随机顺序写四个寄存器（不读 B 的操作有时不写 B，操作码、移位量没变时有时不写；
  写入值有时在未实现的高位带随机垃圾），再读 RESULT；访问之间的间隔随机（0 拍即紧跟，最长 12 拍）。
- 读后常常紧跟下一次运算的写（检查之后的写不影响这次读），有时再背靠背读 RESULT 或各操作数寄存器。
- 约每 1,000 次运算插一次复位（复位前有读在途，复位拍里有被忽略的读写），复位后只写一部分寄存器再读。
- 偶尔写未定义地址、RESULT、ID（应无效果）。
读应答按请求顺序配对，不假定延迟（固定 2 拍由 test_regmap 断言），1023 拍内必须应答。
METRICS["min_per_combo"]：每个组合核对过的不同数据组数的最小值（只计每次运算的第一次 RESULT 读）。
"""

import random

import cocotb

from shifter_ref import EDGE, MASK32, OPS, shift
from softreg_bench import A, B, ID, OPC, RESULT, SHAMT, Bench

METRICS = {}
FUNC_SEED = 0x5EED_F00C
N_RANDOM = 1000


def structured(rng):
    k = rng.randrange(8)
    if k == 0:
        return 1 << rng.randrange(32)
    if k == 1:
        return MASK32 ^ (1 << rng.randrange(32))
    if k == 2:
        return (1 << rng.randrange(1, 33)) - 1
    if k == 3:
        return (MASK32 << rng.randrange(32)) & MASK32
    if k == 4:
        return (rng.choice(EDGE) + rng.randrange(-3, 4)) & MASK32
    if k == 5:
        return rng.getrandbits(32) & rng.getrandbits(32) & rng.getrandbits(32)  # 稀疏
    if k == 6:
        return rng.getrandbits(32) | rng.getrandbits(32) | rng.getrandbits(32)  # 稠密
    return rng.choice((0xAAAAAAAA, 0x55555555, 0xF0F0F0F0, 0x0F0F0F0F, 0xFF00FF00, 0x00FF00FF, 0x12345678))


def data_word(rng):
    return rng.getrandbits(32) if rng.random() < 0.5 else structured(rng)


def gap(rng):
    r = rng.random()
    if r < 0.5:
        return 0
    if r < 0.75:
        return 1
    if r < 0.9:
        return rng.randint(2, 4)
    return rng.randint(5, 12)


def garbage(rng, val, width):
    """有时在未实现的高位放随机垃圾（模型按 spec §3 截位）。"""
    if rng.random() < 0.2:
        return val | ((rng.getrandbits(64) >> width) << width)
    return val


@cocotb.test()
async def test_func(dut):
    rng = random.Random(FUNC_SEED)
    bench = Bench(dut, strict=False)
    bench.start()
    await bench.reset(3, rng)

    # 已知答案（用户确认，spec §2）：字面期望，台架同时核对参考模型与之一致
    for s, want in ((8, 0x44AABBCC), (0, 0xAABBCCDD)):
        await bench.write(A, 0x11223344)
        await bench.write(B, 0xAABBCCDD)
        await bench.write(SHAMT, s)
        await bench.write(OPC, 5)
        await bench.read(RESULT, expect=want, note=f"(known answer FSR s={s})")
        await bench.idle(3)

    plan = []
    for op in range(6):
        for s in range(32):
            seen = set()
            if op == 5:
                for a in EDGE:
                    for b in EDGE:
                        plan.append((op, s, a, b))
                        seen.add((a, b))
            else:
                for a in EDGE:
                    plan.append((op, s, a, rng.getrandbits(32)))
                    seen.add(a)
            n = 0
            while n < N_RANDOM:
                a, b = data_word(rng), data_word(rng)
                key = (a, b) if op == 5 else a
                if key in seen:
                    continue
                seen.add(key)
                plan.append((op, s, a, b))
                n += 1
    rng.shuffle(plan)

    counts = {(op, s): set() for op in range(6) for s in range(32)}
    m = bench.model
    resets = 0
    for i, (op, s, a, b) in enumerate(plan):
        if i % 1000 == 999:
            # 复位场景：在途的读被丢弃，复位后只写一部分寄存器
            await bench.read(RESULT)
            await bench.idle(rng.randrange(2))
            await bench.reset(rng.randint(1, 3), rng)
            resets += 1
            sub = [r for r in (A, B, SHAMT, OPC) if rng.random() < 0.5]
            rng.shuffle(sub)
            for r in sub:
                v = {A: data_word(rng), B: data_word(rng), SHAMT: rng.randrange(32), OPC: rng.randrange(8)}[r]
                await bench.write(r, v)
                await bench.idle(gap(rng))
            await bench.read(RESULT, note=f"(after reset, only {sorted(sub)} written)")
            for r in (A, B, SHAMT, OPC):
                await bench.read(r, note="(after reset, partial writes)")
            await bench.idle(gap(rng))

        writes = [(A, garbage(rng, a, 32))]
        if op == 5 or rng.random() < 0.7:
            writes.append((B, garbage(rng, b, 32)))
        if m.s != s or rng.random() < 0.5:
            writes.append((SHAMT, garbage(rng, s, 5)))
        if m.op != op or rng.random() < 0.5:
            writes.append((OPC, garbage(rng, op, 3)))
        rng.shuffle(writes)
        if rng.random() < 0.02:
            # 无效的写夹在中间：未定义地址、RESULT、ID
            writes.insert(rng.randrange(len(writes) + 1),
                          (rng.choice((RESULT, ID, 5, 6, 8, rng.randrange(8, 0x40000))), rng.getrandbits(64)))
        for k, (r, v) in enumerate(writes):
            if k:
                await bench.idle(gap(rng))
            await bench.write(r, v)
        await bench.idle(gap(rng))
        st = m.state()
        assert st[0] == op and st[1] == s and st[2] == a, "test bench error: model state differs from the plan"
        await bench.read(RESULT, note=f"(operation {i}: {OPS[op]} s={s})")
        counts[(op, s)].add((a, b) if op == 5 else a)
        r = rng.random()
        if r < 0.15:
            await bench.read(RESULT, note="(back-to-back second read)")
        elif r < 0.30:
            regs = [A, B, SHAMT, OPC, RESULT, ID]
            rng.shuffle(regs)
            for x in regs[: rng.randint(1, 6)]:
                await bench.read(x, note="(back-to-back reads)")
        await bench.idle(gap(rng))
    await bench.drain()

    per = [len(v) for v in counts.values()]
    METRICS["min_per_combo"] = min(per)
    METRICS["reads_right_after_write"] = bench.read_after_write
    METRICS["writes_right_after_read"] = bench.write_after_read
    METRICS["reads_right_after_read"] = bench.read_after_read
    dut._log.info(
        f"{len(plan)} operations, {bench.answered} reads checked, {bench.edge} cycles, {resets} resets; "
        f"per combo {min(per)}..{max(per)} distinct data; read right after write {bench.read_after_write}, "
        f"write right after read {bench.write_after_read}, read right after read {bench.read_after_read}"
    )
    assert min(per) >= 1000, f"test bench error: a combo got only {min(per)} distinct data"
    assert bench.read_after_write >= 10000 and bench.write_after_read >= 10000 and bench.read_after_read >= 5000, (
        "test bench error: too few back-to-back accesses"
    )
