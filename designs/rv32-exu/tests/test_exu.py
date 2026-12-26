"""DIV_SPEC、REGS、ILLEGAL、STATUS 的测试：经端口驱动顶层 rv32_exu，按 spec/architecture.md §1-§5 的拍级规则检查。"""
import random

import cocotb

import exu_bench as eb
import rv32_model as m
from exu_bench import COUNT, ID, ID_VALUE, ILLCNT, INSTR, RESULT, STATUS, ST_BUSY, ST_DONE, ST_DONE_ILL, ST_IDLE

TOP = "rv32_exu"
M32 = m.M32


# =====================================================================================================  DIV_SPEC
@cocotb.test(timeout_time=20, timeout_unit="ms")
async def test_div_spec(dut):
    """DIV_SPEC：除数为 0 与 DIV/REM(0x80000000, -1) 的结果，按 RISC-V 规范写死的期望值核对。"""
    bus = eb.Bus(dut, max_edges=1_500_000)
    exu = eb.Exu(bus)
    await exu.start()
    rng = random.Random(0xD1F5)
    await exu.fill_regs(rng)
    n = 0

    async def case(name, a, b, want, rd, rs1, rs2, ctx):
        nonlocal n
        if rs1:
            await exu.set_reg(rs1, a)
        if rs2 and rs2 != rs1:
            await exu.set_reg(rs2, b)
        va = exu.regs[rs1] if rs1 else 0
        vb = exu.regs[rs2] if rs2 else 0
        assert m.alu(name, va, vb) == want, f"参考模型自检失败：{name}({va:#x},{vb:#x})"
        ins = m.enc_r(name, rd, rs1, rs2)
        await exu.run(ins, ctx=f"DIV_SPEC {ctx}")
        got_rd = exu.regs[rd] if rd else None
        # run() 已按模型读回 rd 与 RESULT；这里再按写死的期望核对一次 RESULT
        await exu.expect(RESULT, want, f"DIV_SPEC {ctx}：{name}(0x{va:08x}, 0x{vb:08x}) 应得 0x{want:08x}")
        if rd:
            assert got_rd == want
        n += 1

    dividends = [0, 1, M32, 0x7FFFFFFF, 0x80000000, 2, 0xFFFFFFFE, 0x80000001, 0x12345678, 0xDEADBEEF] + \
        [rng.getrandbits(32) for _ in range(10)]
    for a in dividends:
        for name, want in (("DIV", M32), ("DIVU", M32), ("REM", a), ("REMU", a)):
            ra, rb, rc = rng.sample(range(1, 32), 3)
            await case(name, a, 0, want, rc, ra, rb, f"除数为 0（rs2=x{rb}=0）")
            await case(name, a, 0, want, rc, ra, 0, "除数为 0（rs2=x0）")
            await case(name, a, 0, want, ra, ra, rb, "除数为 0，rd=rs1")
            await case(name, a, 0, want, rb, ra, rb, "除数为 0，rd=rs2")
            await case(name, a, 0, want, 0, ra, rb, "除数为 0，rd=x0（只看 RESULT）")
    # rs1 = rs2 = 0：被除数也是 0
    for name, want in (("DIV", M32), ("DIVU", M32), ("REM", 0), ("REMU", 0)):
        r = rng.randrange(1, 32)
        await case(name, 0, 0, want, r, r, r, "x[r]=0，rs1=rs2=rd")
        await case(name, 0, 0, want, rng.randrange(1, 32), 0, 0, "rs1=rs2=x0")
    # 有符号溢出及其邻近
    for name, a, b, want in (
        ("DIV", 0x80000000, M32, 0x80000000), ("REM", 0x80000000, M32, 0),
        ("DIVU", 0x80000000, M32, 0), ("REMU", 0x80000000, M32, 0x80000000),
        ("DIV", 0x80000000, 1, 0x80000000), ("REM", 0x80000000, 1, 0),
        ("DIV", 0x80000001, M32, 0x7FFFFFFF), ("REM", 0x80000001, M32, 0),
        ("DIV", 0x80000000, 2, 0xC0000000), ("REM", 0x80000000, 0xFFFFFFFE, 0),
        ("DIV", 0x7FFFFFFF, M32, 0x80000001), ("REM", 0x7FFFFFFF, M32, 0),
        ("DIV", 0x80000000, 0x80000000, 1), ("REM", 0x80000000, 0x80000000, 0),
        ("DIV", 0xFFFFFFF9, 2, 0xFFFFFFFD), ("REM", 0xFFFFFFF9, 2, M32),
        ("DIV", 7, 0xFFFFFFFE, 0xFFFFFFFD), ("REM", 7, 0xFFFFFFFE, 1),
    ):
        for _ in range(3):
            ra, rb, rc = rng.sample(range(1, 32), 3)
            rd = [rc, ra, rb][_]
            await case(name, a, b, want, rd, ra, rb, "有符号溢出 / 邻近")
        await case(name, a, b, want, 0, *rng.sample(range(1, 32), 2), "有符号溢出，rd=x0")
    await exu.check_all_regs("DIV_SPEC 结束")
    await exu.expect(COUNT, exu.count, "DIV_SPEC 结束")
    dut._log.info(f"DIV_SPEC：{n} 条")


# =====================================================================================================  REGS
@cocotb.test(timeout_time=40, timeout_unit="ms")
async def test_regs(dut):
    """REGS：主机写 x1..x31、读 x0..x31；x0 恒为 0（主机写 x0、rd=x0 的指令都不改它）；读延迟 1 拍；地址译码。"""
    bus = eb.Bus(dut, strict_latency=True, max_edges=2_000_000)
    exu = eb.Exu(bus)
    await exu.start()
    rng = random.Random(0x4E65)
    await exu.expect(ID, ID_VALUE, "复位后")

    patterns = [
        [rng.getrandbits(32) for _ in range(32)],
        [0] * 32, [M32] * 32, [0xAAAAAAAA] * 32, [0x55555555] * 32,
        [(1 << ((i - 1) % 32)) for i in range(32)],
        [M32 ^ (1 << ((i + 7) % 32)) for i in range(32)],
        [(i * 0x01010101) ^ (i << 27) for i in range(32)],
        [rng.getrandbits(32) for _ in range(32)],
    ]
    for p, vals in enumerate(patterns):
        for i in range(1, 32):
            await exu.set_reg(i, vals[i], hi=rng.getrandbits(32))   # 高 32 位随机：必须被忽略
        await exu.check_all_regs(f"图样 {p} 写入后")
        # 倒序再读一遍（读没有副作用）
        for i in reversed(range(32)):
            await exu.expect(i, exu.regs[i] if i else 0, f"图样 {p} 倒序重读")

    # x0：主机写入被忽略
    for v in (M32, 1, 0x80000000, rng.getrandbits(32)):
        await bus.write(0, (rng.getrandbits(32) << 32) | v)
        await exu.expect(0, 0, f"主机写 x0=0x{v:08x} 之后紧接着读")
    await exu.check_all_regs("写 x0 之后")

    # rd = x0 的指令不改 x0；之后用 x0 作源读到 0
    await exu.set_reg(5, 0x12345678)
    await exu.set_reg(6, 0x0F0F0F0F)
    for ins in (m.enc_i("ADDI", 0, 5, 1), m.enc_r("ADD", 0, 5, 6), m.enc_r("MUL", 0, 5, 6),
                m.enc_r("DIVU", 0, 5, 6), m.enc_i("XORI", 0, 0, -1), m.enc_i("SRAI", 0, 5, 3)):
        await exu.run(ins, ctx="REGS rd=x0")
        await exu.expect(0, 0, f"REGS：{m.disasm(ins)} 之后")
        await exu.run(m.enc_i("ADDI", 7, 0, 0x123), ctx="REGS x0 作源")
        await exu.run(m.enc_r("OR", 8, 0, 6), ctx="REGS x0 作源")
        await exu.run(m.enc_r("SUB", 9, 0, 5), ctx="REGS x0 作源")

    # 同一拍读写同一寄存器：读返回写之前的值，下一拍读到新值
    for i in (1, 5, 17, 31):
        old = exu.regs[i]
        new = rng.getrandbits(32)
        d, e = await bus.read_at(i, write=(i, new))
        assert d == old, f"沿 {e} 同时读写 x{i}：读到 0x{d:08x}，期望写之前的值 0x{old:08x}（spec §2）"
        exu.regs[i] = new
        await exu.expect(i, new, f"同拍读写 x{i} 之后")
    # 写之后紧接着下一拍读到新值
    for i in range(1, 32):
        v = rng.getrandbits(32)
        await exu.set_reg(i, v)
        await exu.expect(i, v, f"写 x{i} 后下一拍")

    # 让 COUNT/ILLEGAL_COUNT/RESULT/INSTR 都不为 0，再测只读寄存器的写无效
    await exu.run(m.enc_r("ADD", 10, 5, 6), ctx="REGS")
    await exu.run(0xFFFFFFFF, ctx="REGS 非法")
    st = ST_DONE_ILL
    ro = {STATUS: st, COUNT: exu.count, ILLCNT: exu.ill, RESULT: exu.result, ID: ID_VALUE}
    for a in ro:
        await bus.write(a, rng.getrandbits(64))
        await bus.write(a, 0)
    for a, v in ro.items():
        await exu.expect(a, v, f"写只读寄存器 {eb.rname(a)} 之后")
    await exu.expect(INSTR, 0xFFFFFFFF, "INSTR 读回最近接受的指令字")

    # 表外索引与别名：读 0，写无效
    aliases = list(range(38, 160)) + [0x3FFFF, 0x3FFE0, 0x20000, 0x1FFFF]
    for i in list(range(0, 38)):
        for k in range(6, 18):
            aliases.append(i | (1 << k))
    aliases += [rng.randrange(38, 1 << 18) for _ in range(300)]
    snapshot = list(exu.regs)
    for a in aliases:
        await bus.write(a, rng.getrandbits(64))
    for a in aliases:
        await exu.expect(a, 0, f"表外索引 0x{a:05x}（写过之后）")
    assert exu.regs == snapshot
    await exu.check_all_regs("写过表外索引/别名之后（X 寄存器应不变）")
    for a, v in ro.items():
        await exu.expect(a, v, f"写过表外索引之后 {eb.rname(a)}")
    await exu.expect(INSTR, 0xFFFFFFFF, "写过表外索引之后 INSTR")

    # 整个 18 位地址空间连续读一遍
    want = {i: (exu.regs[i] if i else 0) for i in range(32)}
    want.update(ro)
    want[INSTR] = 0xFFFFFFFF
    for a in range(1 << 18):
        d, e = await bus.read_at(a)
        w = want.get(a, 0)
        assert d == w, f"地址扫描：读索引 0x{a:05x}（沿 {e}）得 0x{d:016x}，期望 0x{w:08x}"
    assert bus.lat_seen == {1}, f"读延迟应恒为 1 拍，见到 {sorted(bus.lat_seen)}"


# =====================================================================================================  ILLEGAL
@cocotb.test(timeout_time=60, timeout_unit="ms")
async def test_illegal(dut):
    """ILLEGAL：§5 每一类非法字都报非法（STATUS=0x6），之后 32 个寄存器、RESULT 不变，COUNT 与 ILLEGAL_COUNT 各 +1。"""
    bus = eb.Bus(dut, max_edges=4_000_000)
    exu = eb.Exu(bus)
    await exu.start()
    rng = random.Random(0x111E)
    await exu.fill_regs(rng)
    await exu.run(m.enc_i("ADDI", 3, 4, 0x2A5), ctx="ILLEGAL 前置")   # RESULT ≠ 0
    words = m.all_illegal_directed(rng)
    for cls in m.ILLEGAL_CLASSES:
        words += [(cls, m.rand_illegal(rng, cls)) for _ in range(20)]
    rand_words = [rng.getrandbits(32) for _ in range(300)]
    words += [("RANDOM_WORD", w) for w in rand_words]
    rng.shuffle(words)
    seen = {}
    n_ill = 0
    for k, (cls, w) in enumerate(words):
        if k % 97 == 0:
            await exu.fill_regs(rng)
        legal = m.decode(w) is not None
        ctx = f"ILLEGAL 第 {k} 个（{cls}）"
        await exu.run(w, ctx=ctx)
        if not legal:
            n_ill += 1
            seen[cls] = seen.get(cls, 0) + 1
            await exu.expect(COUNT, exu.count, f"{ctx} {m.disasm(w)} 之后")
            await exu.expect(ILLCNT, exu.ill, f"{ctx} {m.disasm(w)} 之后")
            await exu.expect(INSTR, w, f"{ctx} 之后 INSTR")
            await exu.check_all_regs(f"{ctx} {m.disasm(w)} 之后（32 个寄存器应全部不变）")
        if k % 13 == 0:   # 插一条合法指令：ILLEGAL 被清、结果照常
            await exu.run(m.rand_legal(rng, []), ctx=f"{ctx} 之后的合法指令")
    assert set(seen) >= set(m.ILLEGAL_CLASSES), f"未覆盖的非法类：{set(m.ILLEGAL_CLASSES) - set(seen)}"
    await exu.expect(ILLCNT, exu.ill, "ILLEGAL 结束")
    dut._log.info(f"ILLEGAL：非法字 {n_ill} 个，各类 {seen}")


# =====================================================================================================  STATUS
async def measure(exu, ins, ctx):
    """写 INSTR，t0+1 起每拍读 STATUS；t0+1 必须读到 BUSY。返回 L。"""
    bus = exu.bus
    legal = m.decode(ins) is not None
    t0 = await bus.write(INSTR, ins)
    d, e = await bus.read_at(STATUS)
    assert e == t0 + 1
    assert d == ST_BUSY, f"{ctx} {m.disasm(ins)}：接受沿 t0={t0}，沿 t0+1 读 STATUS=0x{d:x}，spec §4 要求读到 BUSY(0x1)"
    for _ in range(80):
        d, e = await bus.read_at(STATUS)
        if d != ST_BUSY:
            break
    want = ST_DONE if legal else ST_DONE_ILL
    assert d == want, f"{ctx} {m.disasm(ins)}：沿 {e} 读 STATUS=0x{d:x}，期望 0x1 或 0x{want:x}"
    exu.commit(ins)
    return e - 1 - t0


async def scheduled(exu, ins, sched, writes=None, ctx=""):
    """写 INSTR 于 t0，按 {偏移: 读索引} 在沿 t0+偏移 发读，按 {偏移: (索引, 值)} 在沿 t0+偏移 发写。
    读写在同一偏移时必须同一索引。之后每拍读 STATUS 直到完成（不更新模型，调用者 commit）。返回 ({偏移: 读数}, t0)。"""
    bus = exu.bus
    writes = writes or {}
    t0 = await bus.write(INSTR, ins)
    got = {}
    last = max(list(sched) + list(writes) + [0])
    for off in range(1, last + 1):
        w = writes.get(off)
        if off in sched:
            d, e = await bus.read_at(sched[off], write=w)
            assert e == t0 + off
            got[off] = d
        else:
            e = await bus.step(write=w)
            assert e == t0 + off
    for _ in range(80):
        d, _ = await bus.read_at(STATUS)
        if d != ST_BUSY:
            break
    assert d in (ST_DONE, ST_DONE_ILL), f"{ctx}：沿 t0+{last} 之后 80 拍 STATUS 仍未完成（0x{d:x}）"
    return got, t0


def status_cases(rng):
    """(标签, 初值 {reg: val}, 指令字)：27 条合法指令各一条、乘除的几组操作数、每类非法字一个。rd 都是 x10。"""
    cases = []
    for n in m.ALL_NAMES:
        x = 9 if n in m.R_ENC else (7 if n in m.SHIFT_IMM else -300)
        cases.append((n, {8: rng.getrandbits(32), 9: rng.randrange(1, 1 << 32), 10: 0xA5A5A5A5}, m.enc(n, 10, 8, x)))
    for n, a, b in (("DIV", 0x7FFFFFFF, 3), ("DIVU", M32, 1), ("DIVU", M32, 3), ("DIVU", 5, 7),
                    ("REM", 0x80000000, M32), ("DIV", 123, 0), ("REMU", 0, 0), ("DIVU", 1, M32),
                    ("REM", 0xFFFFFFF9, 2), ("MUL", M32, M32), ("MULHU", M32, M32), ("MULH", 0x80000000, 0x80000000)):
        cases.append((f"{n}({a:#x},{b:#x})", {8: a, 9: b, 10: 0x5A5A5A5A}, m.enc_r(n, 10, 8, 9)))
    for cls in m.ILLEGAL_CLASSES:
        w = (m.rand_illegal(rng, cls) & ~(31 << 7)) | (10 << 7)   # rd 字段改成 x10，不影响合法性
        assert m.decode(w) is None
        cases.append((f"非法 {cls}", {10: 0x3C3C3C3C}, w))
    return cases


async def restore(exu, setup):
    for r, v in setup.items():
        await exu.set_reg(r, v)


@cocotb.test(timeout_time=40, timeout_unit="ms")
async def test_status(dut):
    """STATUS：复位值；每类指令 t0+1 读到 BUSY；完成沿上 STATUS/rd/RESULT/COUNT 同沿更新；执行中写被忽略；
    ILLEGAL 只反映上一条；复位放弃执行中的指令。"""
    bus = eb.Bus(dut, strict_latency=True, max_edges=2_000_000)
    exu = eb.Exu(bus)
    await exu.start()
    rng = random.Random(0x57A7)

    # ---- A. 复位值
    for a, v in ((STATUS, ST_IDLE), (COUNT, 0), (ILLCNT, 0), (INSTR, 0), (RESULT, 0), (ID, ID_VALUE)):
        await exu.expect(a, v, "A 复位后")
    await exu.fill_regs(rng)
    for a, v in ((STATUS, ST_IDLE), (COUNT, 0), (ILLCNT, 0), (INSTR, 0), (RESULT, 0)):
        await exu.expect(a, v, "A 复位后、主机写过 X 寄存器")

    # ---- B. 每类指令 t0+1 读到 BUSY 并测 L；再重跑，在 t0+L、t0+L+1 各读一个寄存器：必须一旧一新（同一个沿）
    lat = {}
    for label, setup, ins in status_cases(rng):
        legal = m.decode(ins) is not None
        name = m.decode(ins)[0] if legal else None
        rd = (ins >> 7) & 31
        await restore(exu, setup)
        L = await measure(exu, ins, f"B [{label}]")
        lat[label] = L
        if not legal or name not in m.MUL_NAMES + m.DIV_NAMES:
            assert L == 1, f"B [{label}] {m.disasm(ins)}：L={L}，spec §4 规定单拍类与非法字 L=1"
        elif name in m.MUL_NAMES:
            assert 2 <= L <= 16, f"B [{label}]：乘法 L={L}，spec §4 规定 2..16"
        else:
            assert 2 <= L <= 48, f"B [{label}]：除法 L={L}，spec §4 规定 2..48"
        for reg in (STATUS, rd, RESULT, COUNT, ILLCNT):
            await restore(exu, setup)
            _, _, res = m.execute(exu.regs, ins)
            old = {STATUS: ST_BUSY, rd: exu.regs[rd], RESULT: exu.result, COUNT: exu.count, ILLCNT: exu.ill}[reg]
            new = {STATUS: ST_DONE if legal else ST_DONE_ILL,
                   rd: res if legal else exu.regs[rd],
                   RESULT: res if legal else exu.result,
                   COUNT: (exu.count + 1) & M32,
                   ILLCNT: exu.ill + (0 if legal else 1)}[reg]
            got, t0 = await scheduled(exu, ins, {L: reg, L + 1: reg}, ctx=f"B [{label}]")
            exu.commit(ins)
            assert got[L] == old, (f"B [{label}] {m.disasm(ins)}：STATUS 测得 L={L}；重跑时沿 t0+L={t0 + L} 读 "
                                   f"{eb.rname(reg)} 得 0x{got[L]:08x}，期望完成前的旧值 0x{old:08x}"
                                   f"（完成沿 tc 采样的读看到旧值，spec §3.1）")
            assert got[L + 1] == new, (f"B [{label}] {m.disasm(ins)}：L={L}；沿 t0+L+1={t0 + L + 1} 读 "
                                       f"{eb.rname(reg)} 得 0x{got[L + 1]:08x}，期望新值 0x{new:08x}"
                                       f"（STATUS 读到完成的那一沿，{eb.rname(reg)} 也必须已是新值，spec §3.1）")
    mul_l = {lat[n] for n in m.MUL_NAMES}
    assert len(mul_l) == 1, f"乘法 L 应为固定值（spec §4），测得 {[(n, lat[n]) for n in m.MUL_NAMES]}"
    dut._log.info(f"各类 L：{lat}")

    # ---- C. 执行中的写被忽略（判据：沿之前的 BUSY；完成沿 tc 上的写也忽略；tc+1 起正常）
    other = m.enc_i("ADDI", 11, 0, 0x55)
    for label, setup, ins in (
        ("DIVU", {8: M32, 9: 3, 10: 0x10101010, 11: 0x0B0B0B0B, 12: 0x0C0C0C0C, 13: 0x0D0D0D0D}, m.enc_r("DIVU", 10, 8, 9)),
        ("DIV", {8: 0x80000001, 9: 7, 10: 0x10101010, 11: 0x0B0B0B0B, 12: 0x0C0C0C0C, 13: 0x0D0D0D0D}, m.enc_r("DIV", 10, 8, 9)),
        ("MULHSU", {8: 0x80000001, 9: M32, 10: 0x10101010, 11: 0x0B0B0B0B, 12: 0x0C0C0C0C, 13: 0x0D0D0D0D}, m.enc_r("MULHSU", 10, 8, 9)),
        ("ADD", {8: 0x11, 9: 0x22, 10: 0x10101010, 11: 0x0B0B0B0B, 12: 0x0C0C0C0C, 13: 0x0D0D0D0D}, m.enc_r("ADD", 10, 8, 9)),
        ("SRAI", {8: 0x80000000, 9: 0x22, 10: 0x10101010, 11: 0x0B0B0B0B, 12: 0x0C0C0C0C, 13: 0x0D0D0D0D}, m.enc_i("SRAI", 10, 8, 4)),
        ("非法", {8: 1, 9: 2, 10: 0x10101010, 11: 0x0B0B0B0B, 12: 0x0C0C0C0C, 13: 0x0D0D0D0D}, 0x00000000 | (10 << 7) | 0x37),
    ):
        await restore(exu, setup)
        L = await measure(exu, ins, f"C [{label}] 测 L")
        await restore(exu, setup)
        pre = [(INSTR, other), (8, 0x88888888), (9, 0), (10, 0x99999999), (11, 0xBBBBBBBB), (0, 0x12345678)]
        writes = {off: pre[(off - 1) % len(pre)] for off in range(1, L)}
        writes[L] = (12, 0xCCCCCCCC)          # 完成沿 tc 上的写：忽略
        writes[L + 1] = (13, 0xDDDDDDDD)      # tc+1 的写：执行
        count0 = exu.count
        await scheduled(exu, ins, {}, writes, ctx=f"C [{label}]")
        legal, rd, res = exu.commit(ins)
        exu.regs[13] = 0xDDDDDDDD
        ctx = f"C [{label}] {m.disasm(ins)}（L={L}，执行中写了 INSTR/rs1/rs2/rd/x11/x0，tc 写 x12，tc+1 写 x13）"
        await exu.expect(STATUS, ST_DONE if legal else ST_DONE_ILL, ctx)
        await exu.expect(INSTR, ins, ctx + "：INSTR 应仍是被接受的那条")
        await exu.expect(COUNT, (count0 + 1) & M32, ctx + "：只完成一条")
        await exu.check_all_regs(ctx)
        await exu.expect(RESULT, exu.result, ctx)
        await bus.idle(80)
        await exu.expect(STATUS, ST_DONE if legal else ST_DONE_ILL, ctx + "，再等 80 拍")
        await exu.expect(COUNT, (count0 + 1) & M32, ctx + "，再等 80 拍：被忽略的 INSTR 不应后来又执行")
        await exu.expect(11, 0x0B0B0B0B, ctx + "，再等 80 拍")

    # tc+1 写 INSTR：被接受，tc+2 读到 BUSY
    for first, ins2 in ((m.enc_r("DIVU", 14, 8, 9), m.enc_r("ADD", 15, 14, 8)),
                        (m.enc_r("ADD", 14, 8, 9), m.enc_r("MUL", 15, 14, 9)),
                        (m.enc_r("MULHU", 14, 8, 9), 0xFFFFFFFF)):
        setup = {8: 0xF00000F1, 9: 0x00000F13}
        await restore(exu, setup)
        L = await measure(exu, first, "C tc+1 写 INSTR：测 L")
        await restore(exu, setup)
        got, t0 = await scheduled(exu, first, {L + 2: STATUS}, {L + 1: (INSTR, ins2)}, ctx="C tc+1 写 INSTR")
        assert got[L + 2] == ST_BUSY, (f"C：{m.disasm(first)} L={L}，沿 tc+1 写 INSTR={m.disasm(ins2)}，"
                                       f"沿 tc+2 读 STATUS=0x{got[L + 2]:x}，期望 BUSY（tc+1 的写应被接受）")
        exu.commit(first)
        legal2, rd2, _ = exu.commit(ins2)
        await exu.expect(INSTR, ins2, "C tc+1 写的 INSTR")
        await exu.expect(STATUS, ST_DONE if legal2 else ST_DONE_ILL, "C tc+1 写的指令完成")
        await exu.expect(14, exu.regs[14], "C 第一条的结果")
        await exu.expect(15, exu.regs[15], f"C 第二条 {m.disasm(ins2)} 的结果")
        await exu.expect(COUNT, exu.count, "C 两条都完成")

    # ---- D. ILLEGAL 只反映上一条；主机写 X 不影响 STATUS/COUNT/ILLEGAL_COUNT/RESULT/INSTR；INSTR 在接受沿更新
    await exu.set_reg(5, 0x5555AAAA)
    await exu.run(m.enc_r("XOR", 6, 5, 5), ctx="D")
    ill_w = m.rand_illegal(rng, "OPC_LUI")
    for k in range(3):
        await exu.run(ill_w, ctx=f"D 非法第 {k} 次")
        snap = {STATUS: ST_DONE_ILL, COUNT: exu.count, ILLCNT: exu.ill, RESULT: exu.result, INSTR: ill_w}
        await exu.set_reg(7, rng.getrandbits(32))
        await exu.set_reg(0, M32)
        for a, v in snap.items():
            await exu.expect(a, v, f"D 非法之后主机写 X 寄存器：{eb.rname(a)} 应不变")
    for ins in (m.enc_i("ORI", 9, 7, 0x0F0), m.enc_r("MUL", 9, 7, 5), m.enc_r("REMU", 9, 7, 5)):
        prev = exu.instr
        got, t0 = await scheduled(exu, ins, {1: STATUS, 2: INSTR}, ctx="D 非法后的合法指令")
        legal, _, _ = exu.commit(ins)
        assert got[1] == ST_BUSY, f"D：非法之后接受 {m.disasm(ins)}，t0+1 读 STATUS=0x{got[1]:x}，期望 0x1（ILLEGAL、DONE 在接受沿清 0）"
        assert got[2] == ins, f"D：INSTR 在 t0+2 读到 0x{got[2]:08x}，期望新指令 0x{ins:08x}（上一条 0x{prev:08x}）"
        await exu.expect(STATUS, ST_DONE, f"D {m.disasm(ins)} 完成")
        await exu.expect(9, exu.regs[9], f"D {m.disasm(ins)}")
        await exu.set_reg(7, rng.getrandbits(32))
        for a, v in ((STATUS, ST_DONE), (COUNT, exu.count), (ILLCNT, exu.ill), (RESULT, exu.result), (INSTR, ins)):
            await exu.expect(a, v, f"D 合法之后主机写 X：{eb.rname(a)} 应不变")
        await exu.run(m.rand_illegal(rng, rng.choice(m.ILLEGAL_CLASSES)), ctx="D 再来一条非法")
    # INSTR 在 t0 被采样的写之后，t0+1 采样的读看到新值
    prev = exu.instr
    ins = m.enc_r("SLTU", 9, 7, 5)
    got, t0 = await scheduled(exu, ins, {1: INSTR}, ctx="D INSTR")
    exu.commit(ins)
    assert got[1] == ins, f"D：t0+1 读 INSTR=0x{got[1]:08x}，期望 0x{ins:08x}（spec §3.1：INSTR 在接受沿更新；上一条 0x{prev:08x}）"

    # ---- E. 复位：放弃执行中的指令；复位沿上的读不应答、写不执行；复位之前一沿的读照常应答
    for label, ins in (("DIVU 执行中", m.enc_r("DIVU", 10, 8, 9)), ("MUL 执行中", m.enc_r("MUL", 10, 8, 9)),
                       ("ADD 在 tc", m.enc_r("ADD", 10, 8, 9)), ("非法 在 tc", (10 << 7) | 0x6F)):
        setup = {8: M32, 9: 3, 10: 0x1E1E1E1E, 12: 0x2C2C2C2C}
        await restore(exu, setup)
        await exu.run(m.enc_i("ADDI", 13, 8, 77), ctx=f"E [{label}] 前置")   # RESULT、COUNT 不为 0
        await exu.run(0xFFFFFFFF, ctx=f"E [{label}] 前置")                    # ILLEGAL_COUNT 不为 0
        await restore(exu, setup)
        rst_off = 2 if "执行中" in label else 1
        t0 = await bus.write(INSTR, ins)
        if rst_off == 2:
            d, e = await bus.read_at(STATUS)      # 复位之前一沿采样的读：照常应答
            assert d == ST_BUSY, f"E [{label}]：t0+1 读 STATUS=0x{d:x}，期望 BUSY"
        # 复位沿：同时发读和写，读不应答（Bus 检查复位沿后 rvalid=0、不再有迟到的 rvalid），写不执行
        await bus.step(read=12, write=(12, 0xDEAD0012), rst_n=0)
        await bus.step(read=10, write=(10, 0xDEAD0010), rst_n=0)
        exu.count = exu.ill = exu.result = exu.instr = 0
        ctx = f"E [{label}] 复位之后"
        for a, v in ((STATUS, ST_IDLE), (COUNT, 0), (ILLCNT, 0), (INSTR, 0), (RESULT, 0), (ID, ID_VALUE)):
            await exu.expect(a, v, ctx)
        await exu.expect(10, 0x1E1E1E1E, ctx + "：被放弃的指令不得写 rd，复位沿上的写不得执行")
        await exu.expect(12, 0x2C2C2C2C, ctx + "：复位沿上的写不得执行")
        await bus.idle(80)
        for a, v in ((STATUS, ST_IDLE), (COUNT, 0), (ILLCNT, 0), (RESULT, 0)):
            await exu.expect(a, v, ctx + "，再等 80 拍")
        await exu.expect(10, 0x1E1E1E1E, ctx + "，再等 80 拍：被放弃的指令不得写 rd")
        # 复位之后照常工作
        await exu.run(m.enc_r("SUB", 11, 8, 9), ctx=ctx + "的第一条")
        await exu.expect(COUNT, 1, ctx + "的第一条")
