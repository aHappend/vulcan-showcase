"""REGMAP：spec/architecture.md §3（寄存器映射）、§4（总线时序）、§5（复位）逐条测试，顶层 shifter32。

台架 strict 模式：沿 j 的读必须恰好在沿 j+2 之后 reg_rvalid=1 一拍，其余拍 reg_rvalid=0（§4）。
一个测试 test_regmap，分段（P1..P8），复位值这类常数检查和真实行为放在同一个测试里：
P1 复位：复位拍里的读写被忽略、rvalid=0；释放后立刻背靠背读全部定义寄存器和若干未定义地址（0，ID 为常数）。
P2 OP_A、OP_B 读回：低 32 位，wdata[63:32] 丢弃；紧跟读和隔拍读。
P3 SHAMT 截位：写 0..63、0x25 和随机 64 位值，读回低 5 位，RESULT 按截位后的 s 移位。
P4 OPCODE 截位：写 0..15 和随机 64 位值，读回低 3 位；6、7 读回 6、7 且 RESULT 为 0。
P5 RESULT、ID 写无效；写遍全部未定义索引（5、6、8..0x3FFFF）不改任何寄存器；再背靠背读遍 2^18 个索引。
P6 固定 2 拍应答的各种访问图样：每拍一个读、读写交替、读后紧跟写同一寄存器（读值不受影响）。
P7 复位后只写部分寄存器：16 种子集 × 2，复位前寄存器非 0、读在途，复位 1..3 拍；含 spec §5 的例子。
P8 3 万拍随机流量（含随机复位）。
"""

import random

import cocotb

from shifter_ref import EDGE, ID_VALUE, MASK32, shift
from softreg_bench import A, ADDR_MASK, B, ID, OPC, RESULT, SHAMT, Bench

METRICS = {}
REGMAP_SEED = 0x5EED_4E6A


async def load(bench, a, b, s, op):
    await bench.write(A, a)
    await bench.write(B, b)
    await bench.write(SHAMT, s)
    await bench.write(OPC, op)


async def read_all(bench, note):
    for r in (A, B, SHAMT, OPC, RESULT, ID):
        await bench.read(r, note=note)


@cocotb.test()
async def test_regmap(dut):
    rng = random.Random(REGMAP_SEED)
    bench = Bench(dut, strict=True)
    bench.start()

    # P1 复位值
    await bench.reset(4, rng)  # 复位拍里的读写都应被忽略
    for r, want in ((A, 0), (B, 0), (SHAMT, 0), (OPC, 0), (RESULT, 0), (ID, ID_VALUE),
                    (5, 0), (6, 0), (8, 0), (0x3FFFF, 0), (0x20000, 0), (0x00100, 0)):
        await bench.read(r, expect=want, note="(P1: right after reset release)")
    await bench.drain()

    # P2 OP_A、OP_B 读回
    for r in (A, B):
        vals = list(EDGE) + [rng.getrandbits(64) for _ in range(200)] + [0xFFFFFFFF_00000000, 0xDEADBEEF_12345678]
        for v in vals:
            await bench.write(r, v)
            await bench.idle(rng.choice((0, 0, 1, 3)))
            await bench.read(r, expect=v & MASK32, note=f"(P2: wrote 0x{v:016x})")
    await bench.drain()

    # P3 SHAMT 截位
    await bench.write(A, 1)
    await bench.write(OPC, 0)  # SLL
    for v in list(range(64)) + [0x25] + [rng.getrandbits(64) for _ in range(100)]:
        await bench.write(SHAMT, v)
        await bench.read(SHAMT, expect=v & 0x1F, note=f"(P3: wrote SHAMT 0x{v:x})")
        await bench.read(RESULT, expect=(1 << (v & 0x1F)), note=f"(P3: SLL of 1 by SHAMT written 0x{v:x})")
    await bench.write(SHAMT, 0x25)
    await bench.read(SHAMT, expect=0x05, note="(P3: spec example 0x25 -> 0x05)")
    await bench.read(RESULT, expect=0x20, note="(P3: SLL 1 by 5)")
    await bench.drain()

    # P4 OPCODE 截位与未定义的 6、7
    a, b, s = 0x80000F01, 0x12345678, 4
    await load(bench, a, b, s, 0)
    for v in list(range(16)) + [rng.getrandbits(64) for _ in range(64)] + [6, 7, 0xE, 0xF, 0x9]:
        await bench.write(OPC, v)
        await bench.read(OPC, expect=v & 7, note=f"(P4: wrote OPCODE 0x{v:x})")
        await bench.read(RESULT, expect=shift(v & 7, a, b, s), note=f"(P4: OPCODE written 0x{v:x})")
    for v in (6, 7):
        for _ in range(20):
            aa, bb, ss = rng.getrandbits(32) | 1, rng.getrandbits(32) | 1, rng.randrange(32)
            await load(bench, aa, bb, ss, v)
            await bench.read(OPC, expect=v, note=f"(P4: OPCODE {v} reads back)")
            await bench.read(RESULT, expect=0, note=f"(P4: undefined OPCODE {v}: RESULT 0)")
            await bench.read(A, expect=aa, note="(P4)")
    await bench.write(OPC, 0x9)
    await bench.read(OPC, expect=1, note="(P4: spec example 0x9 -> 1, SRL)")
    await bench.read(RESULT, expect=shift(1, aa, bb, ss), note="(P4: 0x9 executes as SRL)")
    await bench.drain()

    # P5 RESULT、ID 写无效；写遍全部未定义索引；读遍全部索引
    ka, kb, ks, kop = 0xC3A5_5A3C, 0x0F1E_2D3C, 13, 4
    await load(bench, ka, kb, ks, kop)
    kres = shift(kop, ka, kb, ks)
    for r in (RESULT, ID):
        for _ in range(8):
            await bench.write(r, rng.getrandbits(64))
            await bench.read(r, expect=kres if r == RESULT else ID_VALUE, note="(P5: write to read-only register)")
        await read_all(bench, "(P5: after writes to RESULT/ID)")
    for addr in range(ADDR_MASK + 1):
        if addr in (A, B, SHAMT, OPC):
            continue
        await bench.write(addr, rng.getrandbits(64))
    await bench.idle(1)
    for r, want in ((A, ka), (B, kb), (SHAMT, ks), (OPC, kop), (RESULT, kres), (ID, ID_VALUE)):
        await bench.read(r, expect=want, note="(P5: after writing every undefined index)")
    for addr in range(ADDR_MASK + 1):
        await bench.read(addr, note="(P5: sweep of all 2^18 indexes, back to back)")
    await bench.drain()

    # P6 固定 2 拍应答的访问图样
    for _ in range(50):
        await load(bench, rng.getrandbits(32), rng.getrandbits(32), rng.randrange(32), rng.randrange(6))
        regs = [A, B, SHAMT, OPC, RESULT, ID, 5]
        for _ in range(3):
            rng.shuffle(regs)
            for r in regs:
                await bench.read(r, note="(P6: a read every cycle)")
        for _ in range(10):
            r = rng.choice((A, B, SHAMT, OPC))
            await bench.read(RESULT, note="(P6: read, then a write the next cycle)")
            await bench.write(r, rng.getrandbits(64))  # 读之后紧跟的写不影响上面的读
            await bench.read(RESULT, note="(P6: read right after the write)")
            await bench.read(r, note="(P6)")
        for _ in range(5):
            r = rng.choice((A, B))
            await bench.read(r, note="(P6: read then overwrite the same register)")
            await bench.write(r, rng.getrandbits(32))
            await bench.write(r, rng.getrandbits(32))
            await bench.read(r, note="(P6: back-to-back writes, then read)")
            await bench.idle(rng.randrange(3))
    await bench.drain()

    # P7 复位后只写部分寄存器
    # spec §5 的例子：复位后只写 OP_A=0x80000000、OPCODE=2，RESULT = SRA(0x80000000, 0) = 0x80000000
    await load(bench, 0x1234_5678, 0x9ABC_DEF0, 17, 4)
    await bench.read(RESULT, note="(P7: in flight at reset)")
    await bench.reset(2, rng)
    await bench.write(A, 0x80000000)
    await bench.write(OPC, 2)
    await bench.read(RESULT, expect=0x80000000, note="(P7: spec §5 example)")
    await bench.read(SHAMT, expect=0, note="(P7: SHAMT not written after reset)")
    await bench.read(B, expect=0, note="(P7: OP_B not written after reset)")
    await bench.drain()
    for k in range(32):
        subset = [r for bit, r in enumerate((A, B, SHAMT, OPC)) if (k >> bit) & 1]
        await load(bench, rng.getrandbits(32) | 0x80000001, rng.getrandbits(32) | 1, rng.randint(1, 31), rng.randint(1, 7))
        await bench.read(RESULT, note="(P7: in flight)")
        if k & 16:
            await bench.read(A, note="(P7: in flight)")
        await bench.reset(rng.randint(1, 3), rng)
        await bench.idle(rng.randrange(2))
        for r in subset:
            v = {A: rng.choice(EDGE + (rng.getrandbits(32),)), B: rng.getrandbits(32),
                 SHAMT: rng.randrange(32), OPC: k % 8}[r]
            await bench.write(r, v)
        await bench.read(RESULT, note=f"(P7: after reset only {subset} written)")
        await read_all(bench, f"(P7: after reset only {subset} written)")
        await bench.drain()

    # P8 随机流量
    for _ in range(30000):
        x = rng.random()
        if x < 0.002:
            await bench.reset(rng.randint(1, 3), rng)
        elif x < 0.30:
            await bench.write(rng.choice((A, B, SHAMT, OPC)), rng.getrandbits(64))
        elif x < 0.35:
            await bench.write(rng.choice((RESULT, ID, 5, 6, rng.randrange(8, 0x40000))), rng.getrandbits(64))
        elif x < 0.80:
            await bench.read(rng.choice((A, B, SHAMT, OPC, RESULT, RESULT, RESULT, ID, 5, 6, rng.randrange(0x40000))),
                             note="(P8: random traffic)")
        else:
            await bench.idle()
    await bench.drain()

    METRICS["regmap_reads"] = bench.answered
    dut._log.info(f"{bench.answered} reads checked in {bench.edge} cycles")
