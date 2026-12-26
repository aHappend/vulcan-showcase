"""sort8 的 cocotb 测试（Verifier）：只从顶层端口驱动和观察，不读内部信号。

做法：每个测试先在 Python 里生成整条逐拍激励（第 e 项是沿 e 采样的输入），用 sort8_cycle.Model
（spec 第 2、4 节）离线算出每拍 reg_rvalid 和 reg_rdata 的期望，结果寄存器的期望来自参考模型
sort8_ref.sort8（合同：稳定排序，key 按模式取有符号/无符号值，降序对 key 取反）。
仿真循环每拍只等一个下降沿：读 reg_rvalid（每拍都比：读延迟恰好 1 拍、恰好一拍、没读就没有 rvalid），
rvalid=1 时比 reg_rdata，再驱动下一拍。没有任何“等输出变化”的等待，所以每拍的工作量与输出值无关，
在空设计上也一定按激励长度结束。

测试：
- test_func：唯一记 METRICS["sorts_checked"] 的测试，12,000 次排序，四种模式 × 随机与定向类别。
- test_stable：定向重复值，四种模式，检查 POS（以及 OUT）。
- test_bus：复位值、ID、STATUS、启动后 done、R-1..R-7、S-1..S-6（D=10 边界）、随机流量。
"""

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer

from sort8_ref import (MASK16, MASK64, MODES, MODE_NAMES, MODE_SIGNED, EXTREMES,
                       REG_ID, REG_STATUS, REG_CTRL, REG_MODE, REG_IN0, REG_IN1, REG_COUNT,
                       REG_OUT0, REG_OUT1, REG_POS, DEFINED_REGS, SORT_LATENCY,
                       sort8, unpack16, unpack_pos, fmt_vals)
from sort8_cycle import Stim, SortRec, run_model, reg_name
from sort8_cases import CATS, make_cases, check_case, distinct_same_values, rand_vals, dup_pool

METRICS = {}

CLK_NS = 10


def _decode(addr, v):
    if addr in (REG_OUT0, REG_OUT1):
        return " 即 " + fmt_vals(unpack16(v))
    if addr == REG_POS:
        return " 即 " + str(unpack_pos(v))
    if addr == REG_STATUS:
        return f" 即 busy={v & 1} done={(v >> 1) & 1}"
    return ""


def _sort_ctx(tag):
    if isinstance(tag, tuple) and isinstance(tag[0], SortRec):
        rec = tag[0]
        o, p = sort8(rec.xs, rec.mode)
        return (f"；排序 #{rec.idx}（类别 {rec.cat}，模式 {MODE_NAMES[rec.mode]}，沿 {rec.start_edge} 启动）"
                f" 输入 {fmt_vals(rec.xs)}，参考输出 {fmt_vals(o)}，参考原位置 {p}")
    if isinstance(tag, str):
        return f"；{tag}"
    return ""


async def drive(dut, ops, exps, name, on_read=None):
    """逐拍施加 ops 并比对。on_read(e, tag) 在一个读被比对通过后调用。"""
    n = len(ops)
    idle = (1, 0, 0, 0, 0, None)

    def put(op):
        dut.rst_n.value = op[0]
        dut.reg_read.value = op[1]
        dut.reg_write.value = op[2]
        dut.reg_addr.value = op[3]
        dut.reg_wdata.value = op[4]

    put(ops[0])
    Clock(dut.clk, CLK_NS, unit="ns").start(start_high=False)  # 沿 0 在 5 ns
    fe = FallingEdge(dut.clk)
    seen_reset = False
    for e in range(n):
        await fe  # 沿 e 已过：寄存器输出就是沿 e 之后这一拍的值
        op = ops[e]
        nxt = ops[e + 1] if e + 1 < n else idle
        if op[0] == 0:
            seen_reset = True
        if seen_reset:
            rv_s = dut.reg_rvalid.value
            assert rv_s.is_resolvable, f"{name} 沿 {e}：reg_rvalid 不是 0/1（{rv_s}）"
            rv = int(rv_s)
            ev, ed = exps[e]
            if op[0] == 0:
                assert rv == 0, (f"{name} 沿 {e}（{e * CLK_NS + 5} ns）：rst_n=0 的周期 reg_rvalid 应为 0"
                                 f"（R-7），实际 1")
            elif ev and nxt[0] == 0:
                pass  # 应答周期 rst_n=0：读被丢弃（R-7），下面驱动后检查 rvalid=0
            elif rv != ev:
                if ev:
                    raise AssertionError(
                        f"{name} 沿 {e}（{e * CLK_NS + 5} ns）：读 {reg_name(op[3])}（索引 {op[3]:#x}）"
                        f"应在下一拍 reg_rvalid=1（R-1，读延迟 1 拍），实际 0{_sort_ctx(op[5])}")
                prev = ops[e - 1] if e > 0 else idle
                raise AssertionError(
                    f"{name} 沿 {e}（{e * CLK_NS + 5} ns）：沿 {e} 没有读，reg_rvalid 应为 0（R-1/R-3），实际 1；"
                    f"沿 {e - 1} 的输入 read={prev[1]} write={prev[2]} addr={prev[3]:#x}")
            elif ev:
                d_s = dut.reg_rdata.value
                assert d_s.is_resolvable, f"{name} 沿 {e}：reg_rdata 有 X/Z（{d_s}）"
                got = int(d_s)
                if got != ed:
                    raise AssertionError(
                        f"{name} 沿 {e}（{e * CLK_NS + 5} ns）：读 {reg_name(op[3])}（索引 {op[3]:#x}）"
                        f"得到 {got:#018x}{_decode(op[3], got)}，期望 {ed:#018x}{_decode(op[3], ed)}"
                        f"{_sort_ctx(op[5])}")
                if on_read is not None and op[5] is not None:
                    on_read(e, op[5])
        put(nxt)
        if nxt[0] == 0:
            await Timer(1, unit="ns")
            rv_s = dut.reg_rvalid.value
            assert rv_s.is_resolvable and int(rv_s) == 0, (
                f"{name} 沿 {e} 之后：rst_n=0 的周期 reg_rvalid 应为 0（R-7：输出用 rst_n 门控，"
                f"应答周期 rst_n=0 的读被丢弃），实际 {rv_s}")


def _power_on(st):
    st.quiet(3)
    st.reset(6, strobes=True)


def _count_results(sorts):
    def on_read(e, tag):
        if isinstance(tag, tuple) and isinstance(tag[0], SortRec):
            rec, field = tag
            if field in rec.exp:
                rec.checked.add(field)
    return on_read


# ---------------------------------------------------------------- FUNC

# 每种模式 3000 次，四种模式共 12,000 次
FUNC_PER_MODE = {"random": 1500, "all_same": 150, "sorted": 200, "reversed": 200, "many_dup": 400,
                 "extremes": 200, "extremes_mixed": 100, "near_boundary": 250}


@cocotb.test()
async def test_func(dut):
    """FUNC：12,000 次排序，每次比对 8 个结果和 8 个原位置；唯一记 sorts_checked 的测试。"""
    rng = random.Random(0x5047_F0C1)
    n_same = 4 * FUNC_PER_MODE["all_same"]
    cases = make_cases(rng, FUNC_PER_MODE, distinct_same_values(rng, n_same))
    st = Stim(rng)
    _power_on(st)
    st.idle(2)
    sorts = []
    for i, (xs, mode, cat) in enumerate(cases):
        rec = SortRec(i, xs, mode, cat)
        sorts.append(rec)
        st.sort_and_check(rec, min_wait=13, max_wait=17)
        if rng.random() < 0.2:
            st.idle(rng.randint(1, 3))
    st.idle(3)

    # 覆盖核对（对整个集合）：每种模式每个类别都有，定向类别真的是它声称的那种数据
    tally = {}
    for rec in sorts:
        tally[(rec.mode, rec.cat)] = tally.get((rec.mode, rec.cat), 0) + 1
        check_case(rec.xs, rec.mode, rec.cat)
    for mode in MODES:
        line = ", ".join(f"{c}={tally.get((mode, c), 0)}" for c in CATS)
        dut._log.info(f"test_func 模式 {MODE_NAMES[mode]}: {line}")
        for c in CATS:
            assert tally.get((mode, c), 0) >= 100, f"激励覆盖不足：模式 {MODE_NAMES[mode]} 类别 {c}"
    for v in EXTREMES:
        assert any(v in rec.xs for rec in sorts if rec.cat == "extremes")

    exps = run_model(st.ops)
    dut._log.info(f"test_func：{len(sorts)} 次排序，{len(st.ops)} 拍")
    await drive(dut, st.ops, exps, "test_func", on_read=_count_results(sorts))

    checked = sum(1 for rec in sorts if len(rec.checked) == 3)
    assert checked == len(sorts), f"只有 {checked}/{len(sorts)} 次排序的 OUT0/OUT1/POS 都比对过"
    assert checked >= 10000, f"sorts_checked={checked} < 10000"
    METRICS["sorts_checked"] = checked
    dut._log.info(f"test_func：sorts_checked = {checked}")


# ---------------------------------------------------------------- STABLE

def stable_cases(rng):
    pats = []
    for v in (0x0000, 0x7FFF, 0x8000, 0xFFFF, 0x1234):
        pats.append([v] * 8)
    pairs = ((1, 2), (2, 1), (0x7FFF, 0x8000), (0x8000, 0x7FFF), (0x0001, 0xFFFF), (0xFFFF, 0x0001),
             (0x0000, 0xFFFF), (0xFFFF, 0x0000))
    for a, b in pairs:
        pats.append([a, b] * 4)
        pats.append([a] * 4 + [b] * 4)
        pats.append([a, b, b, a, a, b, b, a])
    for pos in range(8):
        for base, odd in ((0x4000, 0x0010), (0x0010, 0x4000), (0x0001, 0xFFFF), (0xFFFF, 0x0001)):
            xs = [base] * 8
            xs[pos] = odd
            pats.append(xs)
    for i in range(8):
        for j in range(i + 1, 8):
            xs = rng.sample(range(0x100, 0xFF00), 8)
            xs[j] = xs[i]
            pats.append(xs)
    pats.append([0x8000, 0x7FFF, 0x8000, 0xFFFF, 0x7FFF, 0x0000, 0x8000, 0x7FFF])
    pats.append([0xFFFF, 0x0000, 0xFFFF, 0x0000, 0x8000, 0x8000, 0x7FFF, 0x7FFF])
    for _ in range(100):
        k = rng.choice((2, 3))
        pool = [rng.getrandbits(16) for _ in range(k)]
        xs = [rng.choice(pool) for _ in range(8)]
        pats.append(xs)
    cases = []
    for mode in MODES:
        for xs in pats:
            assert len(set(xs)) < 8
            cases.append((xs, mode))
    rng.shuffle(cases)
    return cases


@cocotb.test()
async def test_stable(dut):
    """STABLE：定向重复值，四种模式；值相同的原位置小的在前，比对 POS 和 OUT。"""
    rng = random.Random(0x57AB_1E00)
    cases = stable_cases(rng)
    st = Stim(rng)
    _power_on(st)
    st.idle(2)
    sorts = []
    for i, (xs, mode) in enumerate(cases):
        rec = SortRec(i, xs, mode, "stable_dup")
        sorts.append(rec)
        st.sort_and_check(rec, min_wait=13, max_wait=16, extra_reads=False)
    st.idle(3)
    per_mode = {m: sum(1 for r in sorts if r.mode == m) for m in MODES}
    dut._log.info("test_stable：" + ", ".join(f"{MODE_NAMES[m]}={c}" for m, c in per_mode.items()))
    exps = run_model(st.ops)
    await drive(dut, st.ops, exps, "test_stable", on_read=_count_results(sorts))
    pos_checked = sum(1 for r in sorts if REG_POS in r.checked)
    assert pos_checked == len(sorts), f"只有 {pos_checked}/{len(sorts)} 次排序的 POS 比对过"


# ---------------------------------------------------------------- BUS

def _alias_addrs():
    out = set()
    for j in range(4, 18):
        for k in range(0, 11):
            out.add((1 << j) | k)
    return sorted(out)


def bus_stim(rng):
    st = Stim(rng)
    # 1. 上电：先空闲（不发 strobe），再复位 6 拍（复位期间有读写：不应答、写不生效）
    st.quiet(3)
    st.reset(6, strobes=True)
    # 2. 复位值：释放后的第一拍就读，全部已定义寄存器，再读一些未定义地址
    for a in DEFINED_REGS:
        st.rd(a, tag="复位值")
    for a in (7, 11, 12, 15, 16, 0x3FFFF):
        st.rd(a, tag="未定义地址读 0（R-6）")
    # 3. 背靠背每拍读；未定义地址和高位别名（全 18 位译码）
    for _ in range(3):
        for a in DEFINED_REGS:
            st.rd(a)
    for a in _alias_addrs():
        st.rd(a, tag="高位别名地址读 0（R-6）")
    for a in list(range(11, 64)) + [rng.getrandbits(18) for _ in range(100)]:
        st.rd(a, tag="未定义地址读 0（R-6）")
    st.idle(2)
    # 4. 可写寄存器：写后下一拍读到新值；同沿读写读到旧值（R-2、R-5）；MODE 只留 [1:0]
    for _ in range(20):
        for a in (REG_IN0, REG_IN1, REG_MODE):
            d = rng.getrandbits(64)
            st.wr(a, d)
            st.rd(a, tag="写后下一拍读（R-2、R-4）")
            st.rdwr(a, rng.getrandbits(64), tag="同沿读写读到旧值（R-5）")
            st.rd(a, tag="同沿读写的写已生效（R-5）")
            if rng.random() < 0.5:
                st.idle(1)
    # 5. 只读寄存器、未定义地址、别名地址的写被忽略；CTRL 写 wdata[0]=0 不启动
    st.wr(REG_IN0, 0x0102_0304_0506_0708)
    st.wr(REG_IN1, 0x1112_1314_1516_1718)
    st.wr(REG_MODE, 0x3)
    for a in (REG_ID, REG_STATUS, REG_COUNT, REG_OUT0, REG_OUT1, REG_POS):
        st.wr(a, MASK64)
        st.rd(a, tag="只读寄存器写忽略（R-4）")
        st.wr(a, rng.getrandbits(64))
    st.wr(REG_CTRL, 0xFFFF_FFFF_FFFF_FFFE)
    st.wr(REG_CTRL, 0)
    for a in _alias_addrs() + [7, 11, 0x3FFFF] + [rng.getrandbits(18) for _ in range(50)]:
        if a in DEFINED_REGS:
            continue
        st.wr(a, 1 if (a & 0xF) == REG_CTRL else rng.getrandbits(64))
    for a in DEFINED_REGS:
        st.rd(a, tag="未定义地址/只读寄存器写之后：寄存器不变，没有启动排序")
    st.idle(SORT_LATENCY + 3)
    st.rd(REG_STATUS, tag="写 CTRL wdata[0]=0 或别名地址之后仍未启动：STATUS=0")
    st.rd(REG_COUNT, tag="未启动：COUNT=0")

    sorts = []

    def new_rec(xs, mode, cat):
        rec = SortRec(len(sorts), xs, mode, cat)
        sorts.append(rec)
        return rec

    # 6. D=10 边界：每拍读同一个寄存器，沿 t+1..t+10 busy/旧结果，沿 t+11 done/新结果（S-2、S-3）
    for reg in (REG_STATUS, REG_OUT0, REG_OUT1, REG_POS, REG_COUNT, REG_STATUS):
        rec = new_rec(rand_vals(rng), rng.choice(MODES), f"D 边界 {reg_name(reg)}")
        st.load_inputs(rec.xs, rec.mode, gaps=False)
        t = st.start(rec)
        while st.edge() <= t + SORT_LATENCY + 3:
            st.rd(reg, tag=(rec, reg) if reg in rec.exp and st.edge() > t + SORT_LATENCY
                  else f"排序 #{rec.idx} 沿 {t} 启动，沿 {st.edge()} 读（D=10：沿 t+10 之前 busy、之后 done）")
        st.idle(1)
    # 读 STATUS 紧跟在 CTRL 写的下一沿（沿 t+1 已 busy）
    rec = new_rec(rand_vals(rng), MODE_SIGNED, "启动后下一沿 busy")
    st.load_inputs(rec.xs, rec.mode, gaps=False)
    t = st.start(rec)
    st.rd(REG_STATUS, tag=f"沿 {t} 启动后沿 {t + 1} 读 STATUS：busy=1（S-1）")
    st.idle_until(t + SORT_LATENCY + 1)
    st.rd(REG_STATUS, tag=f"沿 {t} 启动后沿 {t + SORT_LATENCY + 1} 读 STATUS：done=1（S-2）")
    for a in (REG_OUT0, REG_OUT1, REG_POS):
        st.rd(a, tag=(rec, a))

    # 7. busy 期间写输入/模式（S-4）、再写 start（S-5，含沿 t+10），完成后立刻 t+11 再启动
    for rnd in range(40):
        rec = new_rec(rand_vals(rng), rng.choice(MODES), "busy 期间写")
        st.load_inputs(rec.xs, rec.mode)
        t = st.start(rec)
        nxt = new_rec(rand_vals(rng) if rnd % 3 else dup_pool(rng), rng.choice(MODES), "busy 期间写入的下一次")
        i0 = sum((v & MASK16) << (16 * i) for i, v in enumerate(nxt.xs[:4]))
        i1 = sum((v & MASK16) << (16 * i) for i, v in enumerate(nxt.xs[4:]))
        plan = {}
        wslots = rng.sample(range(t + 1, t + SORT_LATENCY), 3)  # 沿 t+1..t+9 中的 3 个
        for s, (a, d) in zip(wslots, ((REG_IN0, i0), (REG_IN1, i1), (REG_MODE, nxt.mode))):
            plan[s] = ("w", a, d)
        free = [s for s in range(t + 1, t + SORT_LATENCY + 1) if s not in plan]  # 到沿 t+10
        if rnd % 4 == 0:
            plan[t + SORT_LATENCY] = ("start",)  # 完成沿当拍的 start：忽略（S-5）
            free.remove(t + SORT_LATENCY)
        for s in rng.sample(free, min(len(free), rng.randint(1, 3))):
            plan[s] = ("start",)
        for s in free:
            if s not in plan and rng.random() < 0.6:
                plan[s] = ("r", rng.choice((REG_STATUS, REG_OUT0, REG_OUT1, REG_POS, REG_COUNT,
                                            REG_IN0, REG_IN1, REG_MODE)))
        while st.edge() <= t + SORT_LATENCY:
            e = st.edge()
            p = plan.get(e)
            if p is None:
                st.idle(1)
            elif p[0] == "w":
                st.wr(p[1], p[2])
            elif p[0] == "start":
                st.wr(REG_CTRL, st.ctrl_start_word(),
                      tag=f"沿 {e} busy 期间再写 start（排序 #{rec.idx} 沿 {t} 启动）：应被忽略（S-5）")
            else:
                st.rd(p[1], tag=f"排序 #{rec.idx} 沿 {t} 启动，busy 期间沿 {e} 读（S-3、S-4）")
        # 沿 t+11：读结果和 STATUS/COUNT，或立刻再启动
        reads = [REG_STATUS, REG_OUT0, REG_OUT1, REG_POS, REG_COUNT, REG_IN0, REG_IN1, REG_MODE]
        rng.shuffle(reads)
        if rnd % 2 == 0:
            # 先在沿 t+11 立刻启动下一次（busy 已为 0），再读：读到的是新启动的 busy 和旧结果
            t2 = st.start(nxt)
            for a in reads:
                st.rd(a, tag=f"沿 {t2} 背靠背启动排序 #{nxt.idx} 之后读（S-1、S-3）")
        else:
            for a in reads:
                st.rd(a, tag=(rec, a) if a in rec.exp else f"排序 #{rec.idx} 完成后读（S-2、S-4、S-5）")
            t2 = st.start(nxt)
        st.idle_until(t2 + SORT_LATENCY + 1)
        for a in (REG_OUT0, REG_OUT1, REG_POS, REG_STATUS, REG_COUNT):
            st.rd(a, tag=(nxt, a) if a in nxt.exp else f"排序 #{nxt.idx}（busy 期间写入的输入）完成后读")
        st.idle(rng.randint(0, 2))

    # 8. done 保持、结果保持（S-6）；完成后写 CTRL wdata[0]=0 不启动
    st.idle(200)
    st.wr(REG_CTRL, 0xFFFF_FFFF_FFFF_FFFE)
    st.idle(SORT_LATENCY + 2)
    for a in DEFINED_REGS:
        st.rd(a, tag="done 与结果保持（S-6）；CTRL wdata[0]=0 不启动")

    # 9. 排序进行中复位：在途排序丢弃，寄存器回复位值（R-7）；复位前一拍的读被丢弃
    for off in (2, 5, SORT_LATENCY - 1, SORT_LATENCY):
        rec = new_rec(rand_vals(rng), rng.choice(MODES), f"沿 t+{off} 复位")
        st.load_inputs(rec.xs, rec.mode, gaps=False)
        t = st.start(rec)
        st.idle_until(t + off - 1)
        st.rd(REG_ID, tag="复位前一拍的读：应答周期 rst_n=0，应被丢弃（R-7）")
        assert st.edge() == t + off  # 复位沿 t+off（off=10 即完成沿：复位优先）
        st.reset(rng.randint(1, 3))
        for a in DEFINED_REGS:
            st.rd(a, tag=f"排序中（沿 t+{off}）复位之后：复位值（R-7）")
        st.idle(SORT_LATENCY + 3)
        for a in (REG_STATUS, REG_COUNT, REG_OUT0, REG_POS):
            st.rd(a, tag="复位丢弃了在途排序：之后不会完成（R-7）")
        # 复位后再排一次
        rec2 = new_rec(rand_vals(rng), rng.choice(MODES), "复位后的排序")
        st.sort_and_check(rec2, min_wait=11, max_wait=12)

    # 10. 随机流量：读写任意地址、随机 start、偶尔复位；全部按模型逐拍比对
    for _ in range(30000):
        r = rng.random()
        if r < 0.30:
            st.idle(1)
        elif r < 0.62:
            a = rng.choice(DEFINED_REGS) if rng.random() < 0.85 else rng.getrandbits(18)
            st.rd(a, tag="随机流量")
        elif r < 0.82:
            st.wr(rng.choice((REG_IN0, REG_IN1, REG_MODE)),
                  rng.getrandbits(64) if rng.random() < 0.7 else
                  sum(rng.choice(EXTREMES) << (16 * i) for i in range(4)))
        elif r < 0.92:
            st.wr(REG_CTRL, rng.getrandbits(64), tag="随机流量 CTRL")
        elif r < 0.97:
            a = rng.getrandbits(18)
            if a not in (REG_IN0, REG_IN1, REG_MODE, REG_CTRL):
                st.wr(a, rng.getrandbits(64))
        elif r < 0.995:
            st.rdwr(rng.choice(DEFINED_REGS), rng.getrandbits(64), tag="随机流量 同沿读写")
        else:
            st.reset(rng.randint(1, 3))
    st.idle(SORT_LATENCY + 2)
    for a in DEFINED_REGS:
        st.rd(a, tag="随机流量结束")
    st.idle(2)
    return st, sorts


@cocotb.test()
async def test_bus(dut):
    """BUS：复位值（ID、STATUS 空闲）+ 启动后 done + 每次读恰好一拍 rvalid、读延迟 1 拍 + R/S 条。"""
    rng = random.Random(0xB0_5B05)
    st, sorts = bus_stim(rng)
    exps = run_model(st.ops)
    nreads = sum(1 for op in st.ops if op[0] and op[1])
    dut._log.info(f"test_bus：{len(st.ops)} 拍，{nreads} 次读，{len(sorts)} 次定向排序")
    await drive(dut, st.ops, exps, "test_bus")
