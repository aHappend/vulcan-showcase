"""STATUS、IGNORE、REGS：按 spec/architecture.md 第 3-6 节逐沿检查 isqrt32 的寄存器接口。

每个读都由台架里的逐沿模型（isqrt_bench.Model）按“读被采样那个沿之前的值”检查；
关键结论另外用按 spec 表手算的字面期望再断言一次（消息里写明 t0 起的沿号）。
t0 = 被接受的 X 写被采样的沿；在算 = t0+1..t0+17；完成沿 t0+17；t0+18 起空闲、done=1。
"""

import random

import cocotb

from isqrt_bench import (A_ACC, A_ID, A_IGN, A_RESULT, A_STATUS, A_X, ADDR_SPACE, ID_VALUE, L,
                         M32, aname, result_word, start)

METRICS = {}

BUSY = 0x1
DONE = 0x2


async def expect(bus, a, want, what):
    got, e = await bus.read(a)
    assert got == want, f"{what}：{bus.rel(e)} 读 {aname(a)}={got:#x}，期望 {want:#x}"
    return got


async def snapshot(bus):
    vals = {}
    for a in range(6):
        vals[a], _ = await bus.read(a)
    return vals


async def run_from(bus, t0, sched, end):
    """从 bus.edge+1 走到沿 t0+end。sched: {偏移: ('r', 地址, 期望或 None) | ('w', 地址, 数据)}。"""
    wants, got = [], {}
    for off in range(bus.edge - t0 + 1, end + 1):
        act = sched.get(off)
        if act is None:
            r = await bus.step()
        elif act[0] == "r":
            r = await bus.step(read=act[1])
            wants.append((t0 + off, act[1], act[2]))
        else:
            r = await bus.step(write=(act[1], act[2]))
        if r:
            got[r[1]] = r[2]
    while bus.open:
        r = await bus.step()
        if r:
            got[r[1]] = r[2]
    return wants, got


def check(wants, got, t0, what):
    for e, a, w in wants:
        if w is None:
            continue
        g = got[e]
        assert g == w, f"{what}：沿 t0+{e - t0}（沿 {e}，t0={t0}）读 {aname(a)}={g:#x}，期望 {w:#x}"


async def compute(bus, x, sched, end, what, accepted=True):
    """在沿 t0 写 X=x，然后按 sched 逐沿走到 t0+end，检查字面期望。返回 t0。"""
    await bus.write(A_X, x)
    t0 = bus.edge
    if accepted:
        assert bus.model.t0 == t0, f"{what}：台架错误：沿 {t0} 的写按模型没有被接受"
    wants, got = await run_from(bus, t0, sched, end)
    check(wants, got, t0, what)
    return t0


def other_root(rng, x):
    """一个与 x 的结果不同的随机 x'。"""
    while True:
        y = rng.getrandbits(32)
        if result_word(y) != result_word(x) and y != x:
            return y


# ---------------------------------------------------------------------------------------------
@cocotb.test()
async def test_status(dut):
    """STATUS：busy/done 的置位清零沿、done 读后不清零、完成沿和结果同拍、完成后再写被接受。"""
    bus = await start(dut)
    rng = random.Random(0x5747)

    # 复位后：空闲、未完成，RESULT=0
    await expect(bus, A_STATUS, 0, "复位后 STATUS（空闲、未完成）")
    await expect(bus, A_RESULT, 0, "复位后 RESULT")

    # 1. 第一次计算 x1=4294967295：t0+1..t0+22 每拍读 STATUS
    x1 = 0xFFFFFFFF
    sched = {off: ("r", A_STATUS, BUSY if off <= L else DONE) for off in range(1, L + 6)}
    await compute(bus, x1, sched, L + 5, "x=0xFFFFFFFF，每拍读 STATUS（t0+1..17 应为 busy=0x1，t0+18 起 done=0x2）")
    await expect(bus, A_RESULT, 0x0001FFFE0000FFFF, "x=4294967295 的已知答案")

    # 2. x2=0：t0+1..t0+22 每拍读 RESULT：t0+17 及以前是 x1 的结果，t0+18 起是 0
    x2 = 0
    sched = {off: ("r", A_RESULT, result_word(x1) if off <= L else result_word(x2)) for off in range(1, L + 6)}
    await compute(bus, x2, sched, L + 5, "x=0 每拍读 RESULT（完成沿 t0+17 和 done 同拍更新）")

    # 3. x3=2：每拍读 X（t0+1 起就是 2），再每拍读 ACCEPT_CNT（t0+1 起 +1）
    acc0 = bus.model.acc
    x3 = 2
    sched = {off: ("r", A_X, x3) for off in range(1, L + 4)}
    await compute(bus, x3, sched, L + 3, "x=2 每拍读 X")
    await expect(bus, A_RESULT, 0x0000000100000001, "x=2 的已知答案（根 1、余数 1）")
    x4 = rng.getrandbits(32)
    sched = {off: ("r", A_ACC, acc0 + 2) for off in range(1, L + 4)}
    await compute(bus, x4, sched, L + 3, "每拍读 ACCEPT_CNT（沿 t0 写被接受即 +1）")
    # 完成沿前后再看一次 RESULT：x5 在 t0+17 读旧、t0+18 读新
    x5 = other_root(rng, x4)
    sched = {16: ("r", A_STATUS, BUSY), 17: ("r", A_RESULT, result_word(x4)),
             18: ("r", A_RESULT, result_word(x5)), 19: ("r", A_STATUS, DONE)}
    await compute(bus, x5, sched, 19, "完成沿前后读 RESULT")

    # 4. done 读后不清零：连读 STATUS 64 次、RESULT 16 次，空 500 拍再读
    for i in range(64):
        await expect(bus, A_STATUS, DONE, f"done 被读后应保持（第 {i + 1} 次读）")
    for i in range(16):
        await expect(bus, A_RESULT, result_word(x5), f"RESULT 被读后应保持（第 {i + 1} 次读）")
    # 背靠背连读也不清
    for _ in range(32):
        await bus.step(read=A_STATUS)
    await bus.idle(500)
    await expect(bus, A_STATUS, DONE, "空闲 500 拍后 done 仍为 1")
    await expect(bus, A_RESULT, result_word(x5), "空闲 500 拍后 RESULT 不变")

    # 5. 完成后马上（t0+18）写下一个 x：被接受、开始新计算，链 60 次
    prev = result_word(x5)
    x = rng.getrandbits(32)
    await bus.write(A_X, x)
    t0 = bus.edge
    for i in range(60):
        nxt = other_root(rng, x) if i % 3 else rng.choice([0, 1, 0xFFFFFFFF, rng.getrandbits(16)])
        sched = {1: ("r", A_STATUS, BUSY), 2: ("r", A_X, x), 3: ("r", A_RESULT, prev),
                 17: ("r", A_STATUS, BUSY), 18: ("w", A_X, nxt)}
        wants, got = await run_from(bus, t0, sched, 18)
        check(wants, got, t0, f"链式第 {i} 次：t0+18 写下一个 x={nxt:#x}")
        assert bus.model.t0 == t0 + 18, "台架错误：t0+18 的写按模型应被接受"
        prev, x, t0 = result_word(x), nxt, t0 + 18
    sched = {1: ("r", A_STATUS, BUSY), 18: ("r", A_STATUS, DONE), 19: ("r", A_RESULT, result_word(x)),
             20: ("r", A_ACC, bus.model.acc)}
    wants, got = await run_from(bus, t0, sched, 20)
    check(wants, got, t0, "链式最后一次")

    # 6. 像主机那样：写 x，隔几拍轮询 STATUS 到 done，再读 RESULT（2000 次，含边界值）
    specials = [0, 1, 2, 3, 4, 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFE0001, 0xFFFE0000, 0xFFFE0002, 0x80000000]
    for i in range(2000):
        x = specials[i] if i < len(specials) else rng.getrandbits(rng.randint(1, 32))
        await bus.idle(rng.randint(0, 4))
        await bus.write(A_X, x)
        t0 = bus.edge
        assert bus.model.t0 == t0
        seen_busy = False
        while True:
            await bus.idle(rng.choice([0, 0, 1, 2, 3, 5]))
            st, e = await bus.read(A_STATUS)
            if e - t0 <= L:
                assert st == BUSY, f"主机轮询 #{i} x={x:#x}：沿 t0+{e - t0} 读 STATUS={st:#x}，在算时应为 busy=0x1"
                seen_busy = True
            else:
                assert st == DONE, f"主机轮询 #{i} x={x:#x}：沿 t0+{e - t0} 读 STATUS={st:#x}，t0+18 起应为 done=0x2"
                break
        await bus.idle(rng.choice([0, 0, 1, 7]))
        got, e = await bus.read(A_RESULT)
        assert got == result_word(x), (
            f"主机轮询 #{i}：读到 done 之后沿 {e} 读 RESULT={got:#x}，期望 x={x:#x} 的结果 {result_word(x):#x}")
    METRICS["status_polls_after_write"] = 2000


# ---------------------------------------------------------------------------------------------
@cocotb.test()
async def test_ignore(dut):
    """IGNORE：在算（t0+1..t0+17，含完成沿）时的 X 写被忽略，只让 IGNORE_CNT +1；t0+18 的写被接受。"""
    bus = await start(dut)
    rng = random.Random(0x1610)

    # 先算一个，让 RESULT 非 0
    await compute(bus, 0x00BADBAD, {}, L + 1, "预备")
    acc0, ign0 = bus.model.acc, bus.model.ign
    prev = result_word(0x00BADBAD)

    # 1. 在 t0+1、t0+16、t0+17（完成沿）各写一次新 x
    A, B1, B2, B3, C = 0x89ABCDEF, 0xFFFFFFFF, 0x00000000, 0x12345678, 0x00C0FFEE
    sched = {1: ("w", A_X, B1), 2: ("r", A_X, A), 3: ("r", A_IGN, ign0 + 1), 4: ("r", A_ACC, acc0 + 1),
             5: ("r", A_STATUS, BUSY), 6: ("r", A_RESULT, prev),
             16: ("w", A_X, B2), 17: ("w", A_X, B3),
             18: ("r", A_STATUS, DONE), 19: ("r", A_RESULT, result_word(A)), 20: ("r", A_X, A),
             21: ("r", A_IGN, ign0 + 3), 22: ("r", A_ACC, acc0 + 1),
             50: ("r", A_STATUS, DONE), 51: ("r", A_RESULT, result_word(A)), 52: ("r", A_ACC, acc0 + 1),
             53: ("r", A_IGN, ign0 + 3)}
    await compute(bus, A, sched, 53, "x=A 在 t0+1/t0+16/t0+17 写入新 x（应被忽略）")
    # 忽略之后再写：被接受
    sched = {1: ("r", A_STATUS, BUSY), 2: ("r", A_X, C), 3: ("r", A_ACC, acc0 + 2), 4: ("r", A_IGN, ign0 + 3),
             17: ("r", A_RESULT, result_word(A)), 18: ("r", A_STATUS, DONE), 19: ("r", A_RESULT, result_word(C))}
    await compute(bus, C, sched, 19, "被忽略的写之后空闲时写 C（应被接受）")

    # 2. 边界：t0+17 写（忽略），t0+18 写（接受）
    acc0, ign0 = bus.model.acc, bus.model.ign
    A, B, C = 0xFFFE0001, 0x00000003, 0x7FFFFFFF
    sched = {17: ("w", A_X, B), 18: ("w", A_X, C), 19: ("r", A_STATUS, BUSY), 20: ("r", A_X, C),
             21: ("r", A_IGN, ign0 + 1), 22: ("r", A_ACC, acc0 + 2),
             35: ("r", A_RESULT, result_word(A)), 36: ("r", A_RESULT, result_word(C)), 37: ("r", A_STATUS, DONE)}
    await compute(bus, A, sched, 37, "t0+17（完成沿）写 B 被忽略、t0+18 写 C 被接受")

    # 3. t0+1..t0+17 每拍都写（17 次全被忽略）
    acc0, ign0 = bus.model.acc, bus.model.ign
    A = rng.getrandbits(32)
    sched = {off: ("w", A_X, other_root(rng, A) | (rng.getrandbits(32) << 32)) for off in range(1, L + 1)}
    sched.update({18: ("r", A_STATUS, DONE), 19: ("r", A_RESULT, result_word(A)), 20: ("r", A_X, A),
                  21: ("r", A_IGN, ign0 + 17), 22: ("r", A_ACC, acc0 + 1)})
    await compute(bus, A, sched, 22, "t0+1..t0+17 每拍写 X（全被忽略）")

    # 4. 扫描写的位置 d=1..18：d<=17 被忽略，d=18 被接受
    for d in range(1, L + 2):
        acc0, ign0 = bus.model.acc, bus.model.ign
        A = rng.getrandbits(32)
        B = other_root(rng, A)
        if d <= L:
            sched = {d: ("w", A_X, B), 18: ("r", A_STATUS, DONE), 19: ("r", A_RESULT, result_word(A)),
                     20: ("r", A_X, A), 21: ("r", A_IGN, ign0 + 1), 22: ("r", A_ACC, acc0 + 1)}
            if d + 1 <= L:
                sched[d + 1] = ("r", A_STATUS, BUSY)
            end = 22
        else:
            sched = {d: ("w", A_X, B), 19: ("r", A_STATUS, BUSY), 20: ("r", A_X, B), 21: ("r", A_IGN, ign0),
                     22: ("r", A_ACC, acc0 + 2), 35: ("r", A_RESULT, result_word(A)),
                     36: ("r", A_RESULT, result_word(B))}
            end = 36
        await compute(bus, A, sched, end, f"在 t0+{d} 写 X（{'应被忽略' if d <= L else '应被接受'}）")

    # 5. 每拍都写 X，连续 18*300 拍：每 18 拍接受一次，其余 17 次忽略
    acc0, ign0 = bus.model.acc, bus.model.ign
    n_acc = 300
    datas = [rng.getrandbits(64) for _ in range(18 * n_acc)]
    for d in datas:
        await bus.write(A_X, d)
    last_acc = datas[18 * (n_acc - 1)] & M32
    await expect(bus, A_STATUS, DONE, "连续写之后")
    await expect(bus, A_ACC, acc0 + n_acc, f"连续每拍写 {len(datas)} 次后 ACCEPT_CNT 应 +{n_acc}")
    await expect(bus, A_IGN, ign0 + 17 * n_acc, f"连续每拍写 {len(datas)} 次后 IGNORE_CNT 应 +{17 * n_acc}")
    await expect(bus, A_X, last_acc, "X 应为最后一次被接受的写")
    await expect(bus, A_RESULT, result_word(last_acc), "RESULT 应为最后一次被接受的 x 的结果")

    # 6. 随机流量（写 X 很密），每个读都由模型检查
    acc0, ign0 = bus.model.acc, bus.model.ign
    for _ in range(40_000):
        p = rng.random()
        if p < 0.30:
            await bus.step(write=(A_X, rng.getrandbits(64)))
        elif p < 0.70:
            await bus.step(read=rng.choice([1, 2, 2, 3, 3, 4, 5]))
        else:
            await bus.step()
    while bus.open:
        await bus.step()
    d_acc, d_ign = bus.model.acc - acc0, bus.model.ign - ign0
    assert d_acc > 500 and d_ign > 5000, f"台架错误：随机流量的接受 {d_acc} / 忽略 {d_ign} 次太少"
    await expect(bus, A_ACC, bus.model.acc, "随机流量后 ACCEPT_CNT")
    await expect(bus, A_IGN, bus.model.ign, "随机流量后 IGNORE_CNT")
    METRICS["ignored_writes_random"] = d_ign


# ---------------------------------------------------------------------------------------------
@cocotb.test()
async def test_regs(dut):
    """REGS：读延迟恰好 1 拍、每读恰好一个 rvalid、复位值、表外地址读 0 写无效、只读寄存器写无效、复位沿的读不应答。"""
    bus = await start(dut, strict=True)
    rng = random.Random(0x4E65)

    # 1. 复位沿上的读不应答；复位后第一个沿起正常；复位值
    await bus.reset(4, reads=[A_ID, A_STATUS, A_X, A_RESULT])
    reset_vals = {A_ID: ID_VALUE, A_X: 0, A_STATUS: 0, A_RESULT: 0, A_ACC: 0, A_IGN: 0}
    for a in range(6):  # 复位释放后第一个沿起背靠背读 0..5（模型按复位值检查）
        await bus.step(read=a)
    for a in range(6):
        await expect(bus, a, reset_vals[a], "复位值")

    # 2. 背靠背读：0..5 随机顺序每拍一个读，300 拍（台架要求每个读在下一拍恰好一个 rvalid）
    for _ in range(300):
        await bus.step(read=rng.randrange(6))
    # 读、空、读交错
    for _ in range(200):
        if rng.random() < 0.5:
            await bus.step(read=rng.randrange(8))
        else:
            await bus.step()

    # 3. 让寄存器非 0：算 0xFFFFFFFF，并在算时写一次（忽略）
    sched = {5: ("w", A_X, 7)}
    await compute(bus, 0xFFFFFFFF, sched, L + 1, "预备")
    want = {A_ID: ID_VALUE, A_X: 0xFFFFFFFF, A_STATUS: DONE, A_RESULT: 0x0001FFFE0000FFFF,
            A_ACC: 1, A_IGN: 1}
    for a in range(6):
        await expect(bus, a, want[a], "预备之后")

    # 4. 写只读寄存器 0、2、3、4、5：空闲时无效
    for a in (A_ID, A_STATUS, A_RESULT, A_ACC, A_IGN):
        for d in (0, (1 << 64) - 1, rng.getrandbits(64), 0x1, 0x2):
            await bus.write(a, d)
    for a in range(6):
        await expect(bus, a, want[a], "写只读寄存器（空闲时）之后应不变")
    # 在算时写只读寄存器：不计入 IGNORE_CNT，不影响结果
    xb = 0x0BADF00D
    sched = {off: ("w", (A_ID, A_STATUS, A_RESULT, A_ACC, A_IGN)[off % 5], rng.getrandbits(64))
             for off in range(1, L + 1)}
    sched.update({18: ("r", A_IGN, 1), 19: ("r", A_ACC, 2), 20: ("r", A_RESULT, result_word(xb)),
                  21: ("r", A_ID, ID_VALUE), 22: ("r", A_STATUS, DONE)})
    await compute(bus, xb, sched, 22, "在算时写只读寄存器（不应计入 IGNORE_CNT）")

    # 5. X 写入的 [63:32] 忽略，读回 [63:32]=0
    sched = {1: ("r", A_X, 0x12345678), 18: ("r", A_RESULT, result_word(0x12345678))}
    await compute(bus, 0xDEADBEEF12345678, sched, 18, "写 X=0xDEADBEEF12345678（只取 [31:0]）")
    sched = {1: ("r", A_X, 0), 18: ("r", A_RESULT, 0)}
    await compute(bus, 0xFFFFFFFF00000000, sched, 18, "写 X=0xFFFFFFFF00000000（只取 [31:0]=0）")

    # 6. 表外地址：每个表内地址 a=0..7 配每个地址位 b=3..17 的 a|(1<<b)，加 6、7 和几个高位地址
    sq = 0x00C0FFEE
    await compute(bus, sq, {}, L + 1, "表外地址前的预备")
    base = {a: bus.model.value(a) for a in range(6)}
    probes = [6, 7, 8, 0x20000, 0x3FFFF, 0x3FFF8, 0x3FFF9, 0x20001, 0x10001, 0x00401, 0x40 | 3]
    probes += [a | (1 << b) for a in range(8) for b in range(3, 18)]
    probes = sorted(set(probes))
    for p in probes:
        await expect(bus, p, 0, f"表外地址 {p:#x} 读应为 0")
    for p in probes:
        await bus.write(p, rng.getrandbits(64) | 1)
    for a in range(6):
        await expect(bus, a, base[a], "写表外地址（别名探针）之后表内寄存器应不变")
    # 在算时写 X 的别名：不应计入 IGNORE_CNT，不影响结果
    aliases = [1 | (1 << b) for b in range(3, 18)] + [0x3FFF9, 0x20001]
    i = 0
    while i < len(aliases):
        ign0, acc0 = bus.model.ign, bus.model.acc
        xa = rng.getrandbits(32)
        sched = {}
        for off in range(1, L + 1):
            if i < len(aliases):
                sched[off] = ("w", aliases[i], other_root(rng, xa))
                i += 1
        sched.update({18: ("r", A_IGN, ign0), 19: ("r", A_ACC, acc0 + 1), 20: ("r", A_RESULT, result_word(xa)),
                      21: ("r", A_X, xa)})
        await compute(bus, xa, sched, 21, "在算时写 X 的别名地址（应无效）")

    # 7. 读遍全部 2^18 个地址（背靠背）：0..5 按表，其余为 0
    base = {a: bus.model.value(a) for a in range(6)}
    for a in range(ADDR_SPACE):
        await bus.step(read=a)
    while bus.open:
        await bus.step()
    # 写遍全部表外地址 6..2^18-1（背靠背，随机数据），之后表内寄存器不变
    for a in range(6, ADDR_SPACE):
        await bus.write(a, rng.getrandbits(64))
    for a in range(6):
        await expect(bus, a, base[a], "写遍全部 262,138 个表外地址之后，表内寄存器应不变")

    # 8. 复位：在算时复位，计算被丢弃；复位前一拍的读照常应答；复位沿的读不应答、写无效
    xr = 0xFFFFFFFF
    sched = {3: ("r", A_STATUS, BUSY), 4: ("r", A_X, xr)}
    t0 = await compute(bus, xr, sched, 4, "复位前")
    await bus.step(rst_n=0, read=A_STATUS)      # t0+5：复位沿上的读，不应答
    await bus.step(rst_n=0, write=(A_X, 0x1234))  # t0+6：复位沿上的写，无效
    for a in range(6):
        await expect(bus, a, reset_vals[a], "在算时复位之后应为复位值")
    await bus.idle(30)
    await expect(bus, A_STATUS, 0, "复位丢弃了正在进行的计算：30 拍后 STATUS 仍应为 0")
    await expect(bus, A_RESULT, 0, "复位丢弃了正在进行的计算：30 拍后 RESULT 仍应为 0")
    # 复位后写被接受
    sched = {1: ("r", A_STATUS, BUSY), 2: ("r", A_ACC, 1), 18: ("r", A_RESULT, result_word(5))}
    await compute(bus, 5, sched, 18, "复位后第一次计算")
    # 在完成沿 t0+17 复位：结果不应更新
    sched = {16: ("r", A_STATUS, BUSY)}
    t0 = await compute(bus, 0x10000, sched, 16, "完成沿复位前")
    await bus.step(rst_n=0)
    await bus.idle(3)
    for a in range(6):
        await expect(bus, a, reset_vals[a], "在完成沿 t0+17 复位之后应为复位值")
    # 空闲且 done=1 时单拍复位
    await compute(bus, 99, {}, L + 1, "单拍复位前")
    await expect(bus, A_STATUS, DONE, "单拍复位前")
    await bus.reset(1, reads=[A_RESULT])
    for a in range(6):
        await expect(bus, a, reset_vals[a], "单拍复位之后应为复位值")

    # 9. 计数宽度：每拍写 X 连续 18*65537 拍，ACCEPT_CNT 超过 2^16，IGNORE_CNT 超过 2^20
    acc0, ign0 = bus.model.acc, bus.model.ign
    n_acc = 65537
    for _ in range(n_acc):
        await bus.write(A_X, rng.getrandbits(32))
        for _ in range(17):
            await bus.write(A_X, 0xFFFFFFFF)
    await expect(bus, A_ACC, acc0 + n_acc, f"每拍写 X {18 * n_acc} 次后 ACCEPT_CNT（应超过 16 位）")
    await expect(bus, A_IGN, ign0 + 17 * n_acc, f"每拍写 X {18 * n_acc} 次后 IGNORE_CNT（应超过 20 位）")
    await expect(bus, A_STATUS, DONE, "连续写之后")

    # 10. 随机流量：随机读写任意地址，空闲拍地址/数据乱跳，偶尔复位（复位沿上也发读）
    bus.noise_rng = rng
    for _ in range(60_000):
        p = rng.random()
        if p < 0.0005:
            for _ in range(rng.randint(1, 3)):
                await bus.step(rst_n=0, read=rng.choice([None, A_STATUS, A_RESULT]))
        elif p < 0.15:
            await bus.step(write=(A_X, rng.getrandbits(64)))
        elif p < 0.20:
            await bus.step(write=(rng.choice([0, 2, 3, 4, 5, rng.getrandbits(18)]), rng.getrandbits(64)))
        elif p < 0.65:
            await bus.step(read=rng.choice([0, 1, 2, 3, 4, 5, 6, 7, rng.getrandbits(18)]))
        else:
            await bus.step()
    bus.noise_rng = None
    while bus.open:
        await bus.step()

    lat = dict(bus.lat_seen)
    assert set(lat) == {1}, f"读延迟分布 {lat}，spec 要求全部为 1 拍"
    METRICS["read_latency_cycles"] = 1
    METRICS["reads_answered"] = bus.reads_answered
