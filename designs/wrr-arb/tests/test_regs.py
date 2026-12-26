"""REGS：寄存器图（spec/architecture.md §2–§5）。一个测试里依次检查（每段的消息都以 [Pn] 开头）：
P1 复位值和 ID；P2 复位后 LEN=0 的 START 被拒绝（ERR）；P3 截位、写后下一拍读到新值；P4 LEN 非法（0、>4096，含截位后为 0）被拒绝；
P5 REQ 窗口写后读回、未定义索引（含各寄存器的单比特别名）读 0 且写入被忽略；P6 第一次运行：每拍一个 STATUS 读，START 后 BUSY=1 直到 D，
之后 0x2，ERR 被接受的 START 清掉；P7 DONE=1 时写 START 紧跟的 STATUS 读读到 0x1（不见旧 DONE），重复运行授权相同；
P8 DONE=1 时被拒绝的 START：STATUS=0x6，RUN_COUNT、LAST_GRANTS、GRANT 不变；P9 BUSY 期间：REQ/GRANT 读 0、
LEN/WEIGHTS/STATUS 照常，START、LEN、WEIGHTS、REQ 的写被忽略且不置 ERR，没有排队的第二次运行；P10 完成沿 D 本身算 BUSY、D+1 不算
（D 前后各沿上的读写）；P11 每次 START 从初始状态开始（夹一段结束在持有者半途的运行再重跑）、LEN=1；P12 LAST_GRANTS 为 0 和 4096；
P13 最后一个 GRANT 字第 LEN 拍以后补 0（spec §5 的条款，合同只比前 LEN 拍）；P14 只读寄存器的写、CTRL bit0=0 的写被忽略，
CTRL 其余位不影响 START；P15 运行中复位：在途读不应答、寄存器回复位值、放弃的运行不完成；最后：每个读的延迟都正好是 2 拍。
RUN_COUNT 的 64 位回绕要 2^64 次运行，测不到。"""
import random

import cocotb

import wrr_bench as B
import wrr_model as M

METRICS = {}

NAMES = {0: "ID", 1: "CTRL", 2: "STATUS", 3: "LEN", 4: "WEIGHTS", 5: "RUN_COUNT", 6: "LAST_GRANTS"}


def rname(a):
    if a in NAMES:
        return NAMES[a]
    if M.REQ_BASE <= a < M.REQ_BASE + 512:
        return f"REQ[{a - M.REQ_BASE}]"
    if M.GRANT_BASE <= a < M.GRANT_BASE + 512:
        return f"GRANT[{a - M.GRANT_BASE}]"
    return f"index {a:#x}"


def defined(a):
    return a <= 6 or M.REQ_BASE <= a < M.REQ_BASE + 512 or M.GRANT_BASE <= a < M.GRANT_BASE + 512


def expect(tag, addrs, got, want):
    for a, g, w in zip(addrs, got, want):
        assert g == w, f"[{tag}] {rname(a)} (index {a:#x}) read {g:#x}, want {w:#x}"


async def at(bus, X, op):
    """让 op 正好由沿 X 采样。读返回一个之后由 drain 填好的 [值]。"""
    n = X - bus.edge - 1
    assert n >= 0, f"bench: edge {X} already passed (now {bus.edge})"
    if n:
        if bus.pending:
            await bus.idle(n)
        else:
            await bus.skip(n)
    if op[0] == 'r':
        out = [None]
        await bus.cycle(('r', op[1], out, 0))
        return out
    await bus.cycle(op)
    return None


@cocotb.test()
async def test_regs(dut):
    bus = await B.start(dut)
    rng = random.Random(0x57524152_0E65)
    ID = M.ID_VALUE

    # ---- P1 复位值
    A = [0, 1, 2, 3, 4, 5, 6]
    expect("P1 reset value", A, await bus.reads(A), [ID, 0, 0, 0, 0, 0, 0])

    rc = 0          # RUN_COUNT 的期望
    lg = 0          # LAST_GRANTS 的期望

    async def reject(tag, st_before, grant_words=None):
        """写 CTRL=1，从下一拍起每拍读 STATUS 共 24 次：都应是 ERR|(旧 DONE)，从不 BUSY。"""
        want_st = (st_before & M.ST_DONE) | M.ST_ERR
        ops = [('w', M.REG_CTRL, 1)] + [('r', M.REG_STATUS)] * 24
        S = bus.edge + 1
        sts = await bus.seq(ops)
        for i, v in enumerate(sts):
            assert v == want_st, (f"[{tag}] START written at edge {S} with an invalid LEN: STATUS read at edge {S + 1 + i} "
                                  f"is {v:#x}, want {want_st:#x} (rejected: ERR set, no run, DONE kept)")
        addrs = [M.REG_RUN_COUNT, M.REG_LAST_GRANTS, M.REG_STATUS]
        want = [rc, lg, want_st]
        if grant_words:
            addrs += [M.GRANT_BASE + k for k in range(len(grant_words))]
            want += list(grant_words)
        expect(tag + " after a rejected START", addrs, await bus.reads(addrs), want)

    # ---- P2 复位后 LEN=0：拒绝
    await reject("P2 LEN=0 after reset", 0)

    # ---- P3 截位；写在沿 T，沿 T+1 的读看到新值
    ops = [('w', M.REG_LEN, 0xFFFFFFFFFFFFF005), ('r', M.REG_LEN),
           ('w', M.REG_WEIGHTS, 0xDEADBEEF12345678), ('r', M.REG_WEIGHTS),
           ('w', M.REG_LEN, 0xABCD000000000800), ('r', M.REG_LEN),
           ('w', M.REG_WEIGHTS, 0xFFFFFFFF00000000), ('r', M.REG_WEIGHTS)]
    got = await bus.seq(ops)
    want = [0x1005, 0x12345678, 0x800, 0]
    names = ["LEN after writing 0xFFFFFFFFFFFFF005 (keeps [12:0])", "WEIGHTS after writing 0xDEADBEEF12345678 (keeps [31:0])",
             "LEN after writing 0xABCD000000000800", "WEIGHTS after writing 0xFFFFFFFF00000000"]
    for n, g, w in zip(names, got, want):
        assert g == w, f"[P3] {n}, read the cycle after the write: {g:#x}, want {w:#x}"

    # ---- P4 非法 LEN：4097、8191、写 0x2000（截成 0）、写 0x...E000（截成 0）
    for wv, stored in ((0x1001, 0x1001), (0x1FFF, 0x1FFF), (0x2000, 0), (0xFFFFFFFFFFFFE000, 0)):
        await bus.write(M.REG_LEN, wv)
        g = await bus.read(M.REG_LEN)
        assert g == stored, f"[P4] LEN after writing {wv:#x}: {g:#x}, want {stored:#x}"
        await reject(f"P4 LEN written {wv:#x} (stored {stored:#x})", M.ST_ERR)

    # ---- P5 REQ 窗口写后读回；未定义索引读 0、写忽略
    reqmem = [rng.getrandbits(64) | (1 << rng.randrange(64)) for _ in range(512)]
    await bus.writes([(M.REQ_BASE + k, reqmem[k]) for k in range(512)])
    A = [M.REQ_BASE + k for k in range(512)]
    expect("P5 REQ read back after writing all 512 words", A, await bus.reads(A), reqmem)
    # 再改写一部分（同一字连续写两次，后一次为准）
    for _ in range(64):
        k = rng.randrange(512)
        v1, v2 = rng.getrandbits(64), rng.getrandbits(64)
        got = await bus.seq([('w', M.REQ_BASE + k, v1), ('w', M.REQ_BASE + k, v2), ('r', M.REQ_BASE + k)])
        assert got[0] == v2, f"[P5] REQ[{k}] written {v1:#x} then {v2:#x} on the next cycle, read the cycle after: {got[0]:#x}"
        reqmem[k] = v2

    aliases = set()
    for base in list(range(7)) + [M.REQ_BASE, M.REQ_BASE + 511, M.GRANT_BASE, M.GRANT_BASE + 511]:
        for b in range(18):
            a = base ^ (1 << b)
            if not defined(a):
                aliases.add(a)
    aliases |= {7, 8, 0xFFF, 0x1200, 0x1FFF, 0x2200, 0x2FFF, 0x3000, 0x3FFFF, 0x20000, 0x21000, 0x22000}
    undefined = sorted(aliases)
    while len(undefined) < 3000:
        a = rng.randrange(1 << 18)
        if not defined(a):
            undefined.append(a)
    METRICS["undefined_indices_read"] = len(undefined)

    # ---- P6 第一次运行：LEN=16，权重全 1，全请求；每拍读 STATUS
    c16 = M.Case("regs_len16_w1_allreq", [1] * 8, [0xFF] * 16)
    want16 = M.arbitrate(c16.weights, c16.reqs)
    S, D, sts, r = await B.run_timed(bus, c16, extra=40)
    assert D is not None, f"[P6] START at edge {S} (LEN=16): DONE not seen in the reads of edges {S + 1}..{S + 56}; last STATUS {sts[-1]:#x}"
    first = D + 1 - (S + 1)
    for i, v in enumerate(sts):
        w = M.ST_BUSY if i < first else M.ST_DONE
        assert v == w, (f"[P6] START accepted at edge {S} (ERR was set before): STATUS read at edge {S + 1 + i} is {v:#x}, "
                        f"want {w:#x} (BUSY, DONE=0, ERR cleared from S+1 until DONE; then DONE only, from edge {D + 1})")
    rc += 1
    lg = 16
    B.check_run(c16, r, want16)
    O16 = D - S - 16
    words16 = r.words
    for k, w in enumerate(M.req_words(c16.reqs)):      # run_timed 把 c16 的请求写进了 REQ[0..1]
        reqmem[k] = w
    dut._log.info(f"[P6] LEN=16: START edge {S}, DONE edge {D}, overhead {O16}")

    # 未定义索引读 0（此时 REQ、GRANT、RUN_COUNT、LAST_GRANTS、ID 都不为 0）
    got = await bus.reads(undefined)
    for a, g in zip(undefined, got):
        assert g == 0, f"[P5] undefined index {a:#x} read {g:#x}, want 0"
    # 未定义索引的写（数据 bit0=1，抓 CTRL 的别名）全部被忽略
    wr = [(a, rng.getrandbits(64) | 1) for a in undefined[:1200]]
    await bus.writes(wr)
    A = [M.REG_STATUS, M.REG_LEN, M.REG_WEIGHTS, M.REG_RUN_COUNT, M.REG_LAST_GRANTS, M.REG_STATUS]
    expect("P5 after 1200 writes to undefined indices", A, await bus.reads(A), [M.ST_DONE, 16, 0x11111111, rc, lg, M.ST_DONE])
    A = [M.REQ_BASE + k for k in range(512)] + [M.GRANT_BASE, M.GRANT_BASE + 1]
    expect("P5 after 1200 writes to undefined indices", A, await bus.reads(A), reqmem + list(words16))
    await bus.idle(40)
    expect("P5 40 cycles later: no run was started", [M.REG_STATUS, M.REG_RUN_COUNT], await bus.reads([M.REG_STATUS, M.REG_RUN_COUNT]), [M.ST_DONE, rc])

    # ---- P7 DONE=1 时写 START，紧跟的读不见旧 DONE；重复运行授权相同
    await B.load(bus, c16)
    S = bus.edge + 2
    sts = await bus.seq([('r', M.REG_STATUS), ('w', M.REG_CTRL, 1), ('r', M.REG_STATUS), ('r', M.REG_STATUS)])
    assert sts[0] == M.ST_DONE, f"[P7] STATUS read at edge {S - 1} just before START: {sts[0]:#x}, want 0x2"
    assert sts[1] == M.ST_BUSY and sts[2] == M.ST_BUSY, (
        f"[P7] START written at edge {S} while DONE=1: STATUS read at edges {S + 1}, {S + 2}: {sts[1]:#x}, {sts[2]:#x}, "
        f"want 0x1, 0x1 (spec §5: DONE cleared at the START's edge)")
    st, _ = await B.wait_done(bus, "[P7] LEN=16 repeat")
    A = [M.GRANT_BASE, M.GRANT_BASE + 1, M.REG_LAST_GRANTS, M.REG_RUN_COUNT, M.REG_STATUS]
    rc += 1
    expect("P7 repeat of the LEN=16 run", A, await bus.reads(A), list(words16) + [16, rc, M.ST_DONE])

    # ---- P8 DONE=1 时拒绝：STATUS=0x6，GRANT 不变
    await bus.write(M.REG_LEN, 0)
    await reject("P8 LEN=0 while DONE=1", M.ST_DONE, grant_words=words16)
    await bus.write(M.REG_LEN, 4097)
    await reject("P8 LEN=4097 while DONE=1 and ERR=1", M.ST_DONE | M.ST_ERR, grant_words=words16)

    # ---- P9 BUSY 期间（LEN 写 0x11000，存成 4096）
    W = [rng.randint(1, 15) for _ in range(8)]
    reqs = [rng.getrandbits(8) | (1 << rng.randrange(8)) for _ in range(4096)]
    c9 = M.Case("regs_busy_4096", W, reqs)
    want9 = M.arbitrate(W, reqs)
    ww = M.weights_word(W)
    reqmem = M.req_words(reqs)
    await bus.writes([(M.REG_WEIGHTS, ww), (M.REG_LEN, 0x11000)] + [(M.REQ_BASE + k, reqmem[k]) for k in range(512)])
    g = await bus.read(M.REG_LEN)
    assert g == 4096, f"[P9] LEN after writing 0x11000: {g:#x}, want 0x1000"
    await bus.write(M.REG_CTRL, 1)
    S = bus.edge
    busy_reads = [M.REG_STATUS, M.REQ_BASE, M.REQ_BASE + 511, M.REQ_BASE + 200, M.GRANT_BASE, M.GRANT_BASE + 1,
                  M.GRANT_BASE + 511, M.REG_LEN, M.REG_WEIGHTS, M.REG_ID, M.REG_RUN_COUNT, M.REG_LAST_GRANTS, 7, M.REG_CTRL]
    busy_want = [M.ST_BUSY, 0, 0, 0, 0, 0, 0, 4096, ww, ID, rc, lg, 0, 0]
    got = await bus.reads(busy_reads)
    expect(f"P9 during BUSY (START at edge {S})", busy_reads, got, busy_want)
    bwrites = [(M.REG_LEN, 5), (M.REG_WEIGHTS, 0), (M.REQ_BASE, 0), (M.REQ_BASE + 1, ~reqmem[1] & (2**64 - 1)),
               (M.REQ_BASE + 511, 0), (M.REG_CTRL, 1), (M.REG_LEN, 0), (M.REG_CTRL, 0xFFFFFFFFFFFFFFFF),
               (M.REG_WEIGHTS, 0xFFFFFFFF)]
    await bus.writes(bwrites)
    A = [M.REG_LEN, M.REG_WEIGHTS, M.REG_STATUS, M.REQ_BASE, M.GRANT_BASE]
    got = await bus.reads(A)
    expect(f"P9 during BUSY, after writes to LEN, WEIGHTS, REQ and CTRL (START at edge {S}, now edge {bus.edge})",
           A, got, [4096, ww, M.ST_BUSY, 0, 0])
    assert bus.edge < S + 4096, "bench: P9 left the BUSY window"
    await bus.skip(S + 4096 - bus.edge)
    st, _ = await B.wait_done(bus, "[P9] LEN=4096 run")
    assert st == M.ST_DONE, f"[P9] STATUS at the end of a run that saw writes during BUSY: {st:#x}, want 0x2 (no ERR)"
    rc += 1
    lg = sum(1 for x in want9 if x)
    A = [M.REG_RUN_COUNT, M.REG_LAST_GRANTS, M.REG_LEN, M.REG_WEIGHTS, M.REG_STATUS]
    expect("P9 after the run", A, await bus.reads(A), [rc, lg, 4096, ww, M.ST_DONE])
    A = [M.REQ_BASE + k for k in range(512)]
    expect("P9 REQ after writes during BUSY (must be ignored)", A, await bus.reads(A), reqmem)
    gw = await bus.reads([M.GRANT_BASE + k for k in range(512)])
    B.check_grants(c9, M.unpack_beats(gw, 4096), want9)
    await bus.skip(4300)
    A = [M.REG_STATUS, M.REG_RUN_COUNT]
    expect("P9 4300 cycles after the run: a START written during BUSY must not run later", A, await bus.reads(A), [M.ST_DONE, rc])

    # ---- P10 完成沿 D：本身算 BUSY，D+1 起不算
    c10 = M.Case("regs_edge_d", [rng.randint(1, 15) for _ in range(8)], [rng.getrandbits(8) for _ in range(64)])
    want10 = M.arbitrate(c10.weights, c10.reqs)
    S, D, sts, r = await B.run_timed(bus, c10, extra=40)
    assert D is not None, f"[P10] LEN=64: DONE not seen within 104 cycles of START (edge {S})"
    rc += 1
    lg = sum(1 for x in want10 if x)
    B.check_run(c10, r, want10)
    dd = D - S
    w10 = r.words
    req10 = M.req_words(c10.reqs)
    dut._log.info(f"[P10] LEN=64: D-S = {dd} (overhead {dd - 64}; LEN=16 gave {O16})")
    ww10 = M.weights_word(c10.weights)

    async def again():
        await B.load(bus, c10)
        await bus.write(M.REG_CTRL, 1)
        return bus.edge

    # a) 沿 D 上写 LEN 被忽略；D−1 读 BUSY，D+1 读 DONE
    S = await again()
    D = S + dd
    o1 = await at(bus, D - 1, ('r', M.REG_STATUS))
    await at(bus, D, ('w', M.REG_LEN, 8))
    o2 = await at(bus, D + 1, ('r', M.REG_STATUS))
    o3 = await at(bus, D + 2, ('r', M.REG_LEN))
    await bus.drain()
    assert o1[0] == M.ST_BUSY and o2[0] == M.ST_DONE, (
        f"[P10] same LEN=64 run again: STATUS at edge D-1={D - 1}: {o1[0]:#x} (want 0x1), at D+1={D + 1}: {o2[0]:#x} (want 0x2); "
        f"the first run had D-S={dd}: same inputs must finish at the same edge")
    assert o3[0] == 64, f"[P10] LEN written 8 at the completion edge D={D} (still BUSY): LEN reads {o3[0]}, want 64 (ignored)"
    rc += 1
    # b) 沿 D 读 REQ/GRANT 为 0，D+1 读到内容
    S = await again()
    D = S + dd
    o1 = await at(bus, D, ('r', M.REQ_BASE))
    o2 = await at(bus, D + 1, ('r', M.GRANT_BASE))
    o3 = await at(bus, D + 2, ('r', M.REQ_BASE))
    await bus.drain()
    assert o1[0] == 0, f"[P10] REQ[0] read at the completion edge D={D} (still BUSY): {o1[0]:#x}, want 0"
    assert o2[0] == w10[0], f"[P10] GRANT[0] read at D+1={D + 1}: {o2[0]:#x}, want this run's {w10[0]:#x}"
    assert o3[0] == req10[0], f"[P10] REQ[0] read at D+2={D + 2}: {o3[0]:#x}, want {req10[0]:#x}"
    rc += 1
    S = await again()
    D = S + dd
    o1 = await at(bus, D, ('r', M.GRANT_BASE))
    o2 = await at(bus, D + 1, ('r', M.REQ_BASE))
    await bus.drain()
    assert o1[0] == 0, f"[P10] GRANT[0] read at the completion edge D={D} (still BUSY): {o1[0]:#x}, want 0"
    assert o2[0] == req10[0], f"[P10] REQ[0] read at D+1={D + 1}: {o2[0]:#x}, want {req10[0]:#x}"
    rc += 1
    # c) 沿 D 上的 START 被忽略、不置 ERR
    S = await again()
    D = S + dd
    await at(bus, D, ('w', M.REG_CTRL, 1))
    o1 = await at(bus, D + 1, ('r', M.REG_STATUS))
    await bus.drain()
    rc += 1
    await bus.idle(100)
    A = [M.REG_STATUS, M.REG_RUN_COUNT]
    got = await bus.reads(A)
    assert o1[0] == M.ST_DONE and got == [M.ST_DONE, rc], (
        f"[P10] START written at the completion edge D={D} (still BUSY): STATUS at D+1 {o1[0]:#x}, 100 cycles later "
        f"STATUS {got[0]:#x} RUN_COUNT {got[1]}; want 0x2, 0x2, {rc} (ignored, no ERR, no second run)")
    # d) 沿 D+1 上的 START 被接受；D+1 写 WEIGHTS 生效
    S = await again()
    D = S + dd
    await at(bus, D + 1, ('w', M.REG_CTRL, 1))
    o1 = await at(bus, D + 2, ('r', M.REG_STATUS))
    await bus.drain()
    assert o1[0] == M.ST_BUSY, f"[P10] START written at D+1={D + 1}: STATUS at D+2 {o1[0]:#x}, want 0x1 (accepted)"
    rc += 2
    st, _ = await B.wait_done(bus, "[P10] START at D+1")
    A = [M.REG_RUN_COUNT, M.GRANT_BASE, M.REG_LAST_GRANTS]
    expect("P10 after the START at D+1 ran", A, await bus.reads(A), [rc, w10[0], lg])
    S = await again()
    D = S + dd
    await at(bus, D + 1, ('w', M.REG_WEIGHTS, 0x76543210))
    o1 = await at(bus, D + 2, ('r', M.REG_WEIGHTS))
    await bus.drain()
    rc += 1
    assert o1[0] == 0x76543210, f"[P10] WEIGHTS written 0x76543210 at D+1={D + 1}: read at D+2 {o1[0]:#x}, want 0x76543210"

    # ---- P11 每次 START 从初始状态开始；LEN=1
    ca = M.Case("regs_a", [rng.randint(1, 15) for _ in range(8)], [0xFF] + M.markov(rng, 299, [4] * 8, [3] * 8))
    cb = M.Case("regs_b_ends_mid_round", [15] * 8, [0xFF] * 77)     # 结束时持有者 5、c=2
    c1 = M.Case("regs_len1", [0, 0, 0, 4, 0, 0, 0, 0], [0x0F], tail=[0xFF])
    want_a = M.arbitrate(ca.weights, ca.reqs)
    r1 = await B.run_case(bus, ca)
    rc += 1
    B.check_run(ca, r1, want_a)
    r2 = await B.run_case(bus, cb)
    rc += 1
    B.check_run(cb, r2, M.arbitrate(cb.weights, cb.reqs))
    r3 = await B.run_case(bus, ca)
    rc += 1
    assert r3.grants == r1.grants, (f"[P11] the same LEN=300 run after a run that ended mid-round: grants differ "
                                    f"from its first run at beat {next(k for k in range(300) if r3.grants[k] != r1.grants[k])}")
    B.check_run(ca, r3, want_a)
    r4 = await B.run_case(bus, c1)
    rc += 1
    B.check_run(c1, r4, [0x08])

    # ---- P12 LAST_GRANTS = 0（权重全 0）和 4096（全请求）
    cz = M.Case("regs_zero_w", [0] * 8, [rng.getrandbits(8) | 1 for _ in range(100)])
    rz = await B.run_case(bus, cz)
    rc += 1
    B.check_run(cz, rz, [0] * 100)
    cf = M.Case("regs_full_4096", [rng.randint(1, 15) for _ in range(8)], [0xFF] * 4096)
    rf = await B.run_case(bus, cf)
    rc += 1
    assert rf.last_grants == 4096, f"[P12] LAST_GRANTS after 4096 granted beats: {rf.last_grants}, want 4096"
    B.check_run(cf, rf, M.arbitrate(cf.weights, cf.reqs))

    # ---- P13 最后一个 GRANT 字的补 0（spec §5）
    await B.run_case(bus, c16)
    rc += 1
    for L in (13, 9):
        cp = M.Case(f"regs_pad_{L}", [1] * 8, [0xFF] * L, tail=[0xFF])
        rp = await B.run_case(bus, cp)
        rc += 1
        B.check_run(cp, rp, M.arbitrate(cp.weights, cp.reqs))
        wantw = M.req_words(M.arbitrate(cp.weights, cp.reqs))[-1]
        assert rp.words[-1] == wantw, (f"[P13] LEN={L}: last GRANT word GRANT[1] {rp.words[-1]:#018x}, want {wantw:#018x} "
                                       f"(spec §5: beats LEN.. of the last word read 0; GRANT[1] was {words16[1]:#018x} before)")
        await B.run_case(bus, c16)
        rc += 1
    lg = 16

    # ---- P14 只读寄存器的写被忽略；CTRL bit0=0 不 START；其余位不影响 START
    ro = [(M.REG_ID, 0), (M.REG_STATUS, 0), (M.REG_STATUS, 0xFFFFFFFFFFFFFFFF), (M.REG_RUN_COUNT, 0), (M.REG_LAST_GRANTS, 0),
          (M.GRANT_BASE, 0), (M.GRANT_BASE + 1, 0xFFFFFFFFFFFFFFFF), (M.REG_CTRL, 0), (M.REG_CTRL, 0xFFFFFFFFFFFFFFFE),
          (M.REG_CTRL, 2), (M.REG_CTRL, 4)]
    await bus.writes(ro)
    await bus.idle(40)
    A = [M.REG_ID, M.REG_STATUS, M.REG_RUN_COUNT, M.REG_LAST_GRANTS, M.GRANT_BASE, M.GRANT_BASE + 1, M.REG_CTRL]
    expect("P14 after writes to read-only registers and CTRL writes with bit0=0", A, await bus.reads(A),
           [ID, M.ST_DONE, rc, lg] + list(words16) + [0])
    sts = await bus.seq([('w', M.REG_CTRL, 0xFFFFFFFFFFFFFFFF), ('r', M.REG_STATUS)])
    assert sts[0] == M.ST_BUSY, f"[P14] CTRL written 0xFFFFFFFFFFFFFFFF (bit0=1): STATUS next cycle {sts[0]:#x}, want 0x1 (START)"
    st, _ = await B.wait_done(bus, "[P14] START by CTRL=all ones")
    rc += 1
    A = [M.REG_STATUS, M.REG_RUN_COUNT, M.GRANT_BASE, M.GRANT_BASE + 1]
    expect("P14 after the run started by CTRL=all ones", A, await bus.reads(A), [M.ST_DONE, rc] + list(words16))

    # ---- P15 运行中复位
    await B.load(bus, cf)
    await bus.write(M.REG_CTRL, 1)
    await bus.skip(100)
    sink = [None]
    await bus.cycle(('r', M.REG_ID, sink, 0))     # 在途读：下一沿复位，不得应答
    await bus.reset(4)
    assert sink[0] is None, f"[P15] a read of ID outstanding at reset was answered ({sink[0]:#x})"
    A = [0, 1, 2, 3, 4, 5, 6]
    expect("P15 reset during a run: reset value", A, await bus.reads(A), [ID, 0, 0, 0, 0, 0, 0])
    await bus.skip(4300)
    A = [M.REG_STATUS, M.REG_RUN_COUNT, M.REG_LAST_GRANTS]
    expect("P15 4300 cycles after a reset during a run: the abandoned run must not finish", A, await bus.reads(A), [0, 0, 0])
    rc = 0
    rr = await B.run_case(bus, c10)
    rc += 1
    B.check_run(c10, rr, want10)
    assert rr.run_count == 1, f"[P15] RUN_COUNT after the first run after reset: {rr.run_count}, want 1"

    # ---- 读延迟：每个读正好 2 拍，rvalid 正好一拍（多余的一拍会被台架当作多余脉冲）
    assert bus.lat_bad is None and bus.lat_min == 2 and bus.lat_max == 2, (
        f"read latency over {bus.nreads} reads: min {bus.lat_min}, max {bus.lat_max}, want exactly 2 (spec §2); "
        f"first other: index {bus.lat_bad[0]:#x} sampled at edge {bus.lat_bad[1]}, answered {bus.lat_bad[2]} edges later"
        if bus.lat_bad else f"read latency min {bus.lat_min} max {bus.lat_max}, want 2")
    METRICS["reads_checked"] = bus.nreads
    dut._log.info(f"REGS: {bus.nreads} reads, {bus.nwrites} writes, latency {bus.lat_min}..{bus.lat_max}, edge {bus.edge}")
