"""sincos16 顶层（softreg 端口）的测试：ACCURACY、EXACT、STATS，以及寄存器表的检查（test_regmap，不是合同要求本身）。

依据：合同 v1，spec/architecture.md §4（寄存器表、§4.2 读写时序、§4.3 误差统计的时序界限）。只经顶层端口驱动和观察。
计拍方式见 tests/sincos_common.py。
"""
import random

import cocotb
from cocotb.clock import Clock

from sincos_common import (
    Bus, ID, ID_VALUE, INFO, PHASE, PHASE_REF, RESULT, CONTROL, STATS_REGS, STAT_NAMES, TOTAL,
    FULL, ref, pack_phase_ref, unpack_result,
)

TOP = "sincos16"
METRICS = {}


async def setup(dut):
    Clock(dut.clk, 10, unit="ns").start()
    bus = Bus(dut)
    bus.idle_inputs()
    dut.rst_n.value = 0
    await bus.edge()
    bus.start_monitor()
    await bus.reset(low=5, after=5)
    return bus


def check_result(bus, w, p, where, exact=False):
    """检查一个 RESULT 读数：返回 ((sin, cos), None)，或 (None, 带数值的说明)。"""
    s, c, ph, have, hi = unpack_result(w)
    rs, rc = ref(p)
    msgs = []
    if hi != 0:
        msgs.append(f"[63:49]={hi:#x}（应为 0）")
    if have != 1:
        msgs.append("HAVE[48]=0（写过相位后应为 1）")
    if ph != p:
        msgs.append(f"相位字段 {ph:#06x}（应为最近一次写入的 {p:#06x}）")
    if not (-FULL <= s <= FULL):
        msgs.append(f"sin {s} 超出 [-32767, 32767]")
    if not (-FULL <= c <= FULL):
        msgs.append(f"cos {c} 超出 [-32767, 32767]")
    if exact:
        if s != rs or c != rc:
            msgs.append(f"(sin, cos)=({s}, {c})，应准确等于 ({rs}, {rc})")
    else:
        if abs(s - rs) > 2:
            msgs.append(f"sin {s}，参考 {rs}，误差 {abs(s - rs)} > 2")
        if abs(c - rc) > 2:
            msgs.append(f"cos {c}，参考 {rc}，误差 {abs(c - rc)} > 2")
    if msgs:
        return None, (f"cycle {bus.cycle}: {where} 相位 {p:#06x}：RESULT={w:#018x}：" + "；".join(msgs))
    return (s, c), None


@cocotb.test()
async def test_accuracy(dut):
    """全部 65536 个相位（随机排列），经 PHASE / PHASE_REF 写、RESULT 读：误差 ≤ 2、范围 [-32767, 32767]、
    相位字段 = 最近一次写入的相位、HAVE=1、[63:49]=0。

    刺激类别：写后 0 拍立即读（写在 E、读在 E+1，约一半）；写后 1..5、6..40、41..60 拍再读；连续每拍写 1..3 个
    其他相位再写本相位后立即读（必须读到最后一个）；同一相位重复读、中途不写（同一结果）；PHASE 与 PHASE_REF 各约一半。
    """
    bus = await setup(dut)
    rnd = random.Random(0x51C05)

    # 复位后从未写过：RESULT 应为 0（HAVE=0，其余位 0）
    w0, _ = await bus.read_result("（复位后未写过）")
    assert w0 == 0, f"cycle {bus.cycle}: 复位后未写过相位时 RESULT={w0:#018x}，spec §4 要求 0（HAVE=0）"

    order = list(range(65536))
    rnd.shuffle(order)
    out = {}
    fails = []
    nfail = 0
    stim = {"zero_gap": 0, "gap_1_5": 0, "gap_6_40": 0, "gap_41_60": 0, "burst": 0, "repeat_reads": 0,
            "via_phase": 0, "via_phase_ref": 0}

    async def write_phase(p):
        if rnd.random() < 0.5:
            await bus.write(PHASE, p)
            stim["via_phase"] += 1
        else:
            rs, rc = ref(p)
            await bus.write(PHASE_REF, pack_phase_ref(p, rs, rc))
            stim["via_phase_ref"] += 1

    def fail(msg):
        nonlocal nfail
        nfail += 1
        if len(fails) < 10:
            fails.append(msg)

    for i, p in enumerate(order):
        r = rnd.random()
        if r < 0.05:
            for _ in range(rnd.randint(1, 3)):
                await write_phase(rnd.randrange(65536))
            await write_phase(p)
            stim["burst"] += 1
            gap = 0
        else:
            await write_phase(p)
            if r < 0.55:
                gap = 0
            elif r < 0.75:
                gap = rnd.randint(1, 5)
                stim["gap_1_5"] += 1
            elif r < 0.90:
                gap = rnd.randint(6, 40)
                stim["gap_6_40"] += 1
            else:
                gap = rnd.randint(41, 60)
                stim["gap_41_60"] += 1
        if gap == 0:
            stim["zero_gap"] += 1
        else:
            await bus.edge(gap)
        w, _ = await bus.read_result(f"（第 {i} 个相位 {p:#06x}，写后 {gap} 拍读）")
        sc, msg = check_result(bus, w, p, f"第 {i} 个相位（写后 {gap} 拍读）")
        if msg:
            fail(msg)
            if nfail > 200:
                break
            continue
        out[p] = sc
        if rnd.random() < 0.04:
            for _ in range(rnd.randint(1, 2)):
                w2, _ = await bus.read_result("（重复读）")
                stim["repeat_reads"] += 1
                if w2 != w:
                    fail(f"cycle {bus.cycle}: 相位 {p:#06x} 重复读（中途不写）得 RESULT={w2:#018x}，"
                         f"第一次读到 {w:#018x}，应返回同一结果")

    assert nfail == 0, f"{nfail} 个读数不对（列出前 {len(fails)} 个）：\n" + "\n".join(fails)
    assert len(out) == 65536, f"只检查了 {len(out)} 个相位，应为全部 65536 个"
    bus.check_rvalid_count()

    hist = {}
    for name, k in (("sin", 0), ("cos", 1)):
        errs = [abs(out[p][k] - ref(p)[k]) for p in range(65536)]
        h = [errs.count(0), errs.count(1), errs.count(2), sum(1 for e in errs if e > 2)]
        hist[name] = h
        METRICS[f"{name}_max_err_lsb"] = max(errs)
        METRICS[f"{name}_err0_count"] = h[0]
        METRICS[f"{name}_err1_count"] = h[1]
        METRICS[f"{name}_err2_count"] = h[2]
        METRICS[f"{name}_errgt2_count"] = h[3]
    METRICS["phases_checked"] = len(out)
    dut._log.info(f"ACCURACY: sin 0/1/2/>2 = {hist['sin']}，cos 0/1/2/>2 = {hist['cos']}；"
                  f"最大误差 sin {METRICS['sin_max_err_lsb']} cos {METRICS['cos_max_err_lsb']}；"
                  f"RESULT 应答 lat {bus.min_lat.get(RESULT)}..{bus.max_lat.get(RESULT)}；刺激 {stim}")


@cocotb.test()
async def test_exact(dut):
    """四个象限点 (0x0000, 0x4000, 0x8000, 0xC000) 的 (sin, cos) 完全等于 (0,32767)、(32767,0)、(0,-32767)、(-32767,0)。

    每个点经 PHASE 和 PHASE_REF 各写，写后立即读和写后 50 拍读，前一个相位各不相同（先写并读出别的相位，
    “读到上一次的结果”不能冒充）。
    """
    bus = await setup(dut)
    want = {0x0000: (0, 32767), 0x4000: (32767, 0), 0x8000: (0, -32767), 0xC000: (-32767, 0)}
    for p, wv in want.items():
        assert ref(p) == wv, f"测试自身的参考值错了：相位 {p:#06x} ref={ref(p)}"
    n = 0
    for prev in (0x1234, 0xFFFF, 0x0001):
        for p in want:
            for reg in (PHASE, PHASE_REF):
                for gap in (0, 50):
                    await bus.write(PHASE, prev)
                    await bus.read_result("（前一个相位）")
                    if reg == PHASE:
                        await bus.write(PHASE, p)
                    else:
                        await bus.write(PHASE_REF, pack_phase_ref(p, *want[p]))
                    if gap:
                        await bus.edge(gap)
                    w, _ = await bus.read_result(f"（象限点 {p:#06x}）")
                    _, msg = check_result(
                        bus, w, p, f"象限点（经 {'PHASE' if reg == PHASE else 'PHASE_REF'} 写，写后 {gap} 拍读）",
                        exact=True)
                    assert msg is None, msg
                    n += 1
    bus.check_rvalid_count()
    dut._log.info(f"EXACT: {n} 次读全部准确")


class StatsModel:
    """spec §4.3 的统计：sin、cos 各一张直方图（0/1/2/>2）、各自最大误差、TOTAL。"""

    def __init__(self):
        self.clear()

    def clear(self):
        self.v = {r: 0 for r in STATS_REGS}

    def add(self, es, ec):
        v = self.v
        v[8] = max(v[8], es)
        v[13] = max(v[13], ec)
        v[9 + min(es, 3)] += 1
        v[14 + min(ec, 3)] += 1
        v[TOTAL] += 1


@cocotb.test()
async def test_stats(dut):
    """误差统计寄存器（序号 8..18）：复位后为 0；每一档计数（sin、cos 分别）；正负方向的偏差；最大误差逐步增大
    直到 65535/65534（不饱和、不截断），之后的小误差不使它变小；PHASE 写不计入；CONTROL[0]=0 和写只读寄存器无作用；
    清零（写在 Ec、读在 Ec+1 就读到 0）；Ew+40 处的统计读不读 RESULT 也已包含它；清零前 ≥40 拍的结果被清掉、
    清零下一拍写的计入；连续每拍写（混入 PHASE）全部计入；复位后再次为 0；TOTAL。

    期望值由测试自己的模型算出：误差 = |设计读回的输出 − 测试写入的参考值|，因此不依赖设计的精度。
    只依赖 spec §4.3 给出的时序界限。
    """
    bus = await setup(dut)
    model = StatsModel()
    rnd = random.Random(0x57A75)

    async def check_stats(where):
        for r in STATS_REGS:
            got = await bus.read_plain(r, STAT_NAMES[r])
            want = model.v[r]
            assert got == want, (f"cycle {bus.cycle}: {where}：{STAT_NAMES[r]}（序号 {r}）读到 {got:#x}，"
                                 f"应为 {want:#x}；模型的全部值 " +
                                 ", ".join(f"{STAT_NAMES[k]}={model.v[k]}" for k in STATS_REGS))

    # 1. 复位后全为 0；RESULT 为 0
    await check_stats("复位后")
    w, _ = await bus.read_result("（复位后）")
    assert w == 0, f"cycle {bus.cycle}: 复位后 RESULT={w:#018x}，应为 0"

    # 2. 用 PHASE（不计入）先读出一批相位的输出 o(p)；之后统计仍全为 0
    phases = [0x0000, 0x4000, 0x8000, 0xC000, 0x1000, 0x2000, 0x6000, 0xA000, 0xE000, 0x0001, 0xFFFF]
    phases += [rnd.randrange(65536) for _ in range(30)]
    phases = list(dict.fromkeys(phases))
    o = {}
    for i, p in enumerate(phases):
        await bus.write(PHASE, p)
        w, _ = await bus.read_result()
        s, c, ph, have, _ = unpack_result(w)
        assert ph == p and have == 1, (f"cycle {bus.cycle}: 写 PHASE {p:#06x} 后 RESULT={w:#018x}，"
                                       f"相位字段应为 {p:#06x}、HAVE 应为 1")
        o[p] = (s, c)
        if i % 10 == 0 or i == len(phases) - 1:
            await check_stats(f"只写过 PHASE（不计入统计）{i + 1} 次后")

    def refs_for(p, ds, dc):
        s, c = o[p]
        rs, rc = s + ds, c + dc
        assert -32768 <= rs <= 32767 and -32768 <= rc <= 32767, f"测试自身：参考值越界 p={p:#x} ds={ds} dc={dc}"
        return rs, rc

    def fit(p, d, k):
        """±d 中能放进 16 位补码的一个（优先 d 本身）。"""
        v = o[p][k]
        return d if -32768 <= v + d <= 32767 else -d

    async def counted(p, ds, dc, where):
        rs, rc = refs_for(p, ds, dc)
        await bus.write(PHASE_REF, pack_phase_ref(p, rs, rc))
        w, _ = await bus.read_result()
        s, c, ph, _, _ = unpack_result(w)
        assert ph == p and (s, c) == o[p], (f"cycle {bus.cycle}: 相位 {p:#06x} 再次计算得 (sin,cos)=({s},{c})、"
                                            f"相位字段 {ph:#06x}；第一次是 {o[p]}（同一相位应得同一结果）")
        model.add(abs(s - rs), abs(c - rc))
        await check_stats(f"{where}（相位 {p:#06x}，参考 = 输出 + (sin {ds:+d}, cos {dc:+d})）")

    # 3. 逐档、正负方向，最大误差逐步增大
    plan = [
        (0x1000, 0, 0), (0x2000, +1, 0), (0x6000, -1, +1), (0xA000, 0, -1), (0x0001, +2, -2),
        (0xE000, -2, +2), (0x1000, +3, -3), (0x2000, -3, +3), (0x6000, 0, 0), (0xA000, +7, -12),
        (0xE000, -100, +255), (0x0001, +1, -1),
    ]
    for p, ds, dc in plan:
        await counted(p, ds, dc, "逐档")
    # 4. 大偏差：输出 32767 对参考 -32768 是 65535；-32767 对 32767 是 65534（sin、cos 各一次）
    s4, c0 = o[0x4000][0], o[0x0000][1]
    sC, c8 = o[0xC000][0], o[0x8000][1]
    await counted(0xC000, 32767 - sC, 0, "大偏差 sin")      # sin 参考 32767
    await counted(0x4000, -32768 - s4, 0, "大偏差 sin")     # sin 参考 -32768
    await counted(0x8000, 0, 32767 - c8, "大偏差 cos")
    await counted(0x0000, 0, -32768 - c0, "大偏差 cos")
    await counted(0x1000, +1, +1, "大偏差之后的小误差（最大误差不应变小）")

    # 5. 统计非 0 时：PHASE 写不计入
    for p in (0x2000, 0x6000):
        await bus.write(PHASE, p)
        await bus.read_result()
        await check_stats(f"统计非 0 时写 PHASE {p:#06x}（不计入）后")

    # 6. CONTROL[0]=0 的写无作用；向只读的统计寄存器写无作用
    for v in (0x0, 0xFFFFFFFFFFFFFFFE, 0x2):
        await bus.write(CONTROL, v)
        await check_stats(f"写 CONTROL={v:#x}（[0]=0，应无作用）后")
    for r in STATS_REGS:
        await bus.write(r, 0)
    await check_stats("向统计寄存器逐个写 0（只读，应无作用）后")

    # 7. 清零：写在 Ec，紧接着在 Ec+1 读就是 0
    await bus.write(CONTROL, 1)
    model.clear()
    await check_stats("写 CONTROL=1 清零后（写在 Ec、读在 Ec+1）")

    # 8. 随机偏差（sin、cos 分别取），覆盖每一档
    devs = [0, 1, -1, 2, -2, 3, -3, 4, -9, 1000]
    for i in range(30):
        p = rnd.choice(phases)
        await counted(p, fit(p, rnd.choice(devs), 0), fit(p, rnd.choice(devs), 1), f"随机偏差 {i}")
    for r in (9, 10, 11, 12, 14, 15, 16, 17):
        assert model.v[r] > 0, f"测试自身：随机偏差没有覆盖 {STAT_NAMES[r]}"

    # 9. 连续每拍写 8 个（约 1/4 是 PHASE，不计入），只读最后一个：统计应包含其中全部 PHASE_REF
    for burst in range(6):
        seq = []
        for j in range(8):
            p = rnd.choice(phases)
            if rnd.random() < 0.25:
                seq.append((PHASE, p, None))
            else:
                seq.append((PHASE_REF, p, refs_for(p, fit(p, rnd.choice(devs), 0), fit(p, rnd.choice(devs), 1))))
        for reg, p, rr in seq:
            if reg == PHASE:
                await bus.write(PHASE, p)
            else:
                await bus.write(PHASE_REF, pack_phase_ref(p, *rr))
                model.add(abs(o[p][0] - rr[0]), abs(o[p][1] - rr[1]))
        w, _ = await bus.read_result()
        last = seq[-1][1]
        s, c, ph, _, _ = unpack_result(w)
        assert ph == last and (s, c) == o[last], (
            f"cycle {bus.cycle}: 连续每拍写 8 个后读 RESULT={w:#018x}，应为最后写入的相位 {last:#06x} 的 {o[last]}")
        await check_stats(f"第 {burst} 组连续每拍写 8 个之后")

    # 10. §4.3 (a)：PHASE_REF 写在 Ew，不读 RESULT，在 Ew+40 被采样的统计读已包含它
    p = 0x6000
    rs, rc = refs_for(p, fit(p, 2, 0), fit(p, 3, 1))
    await bus.write(PHASE_REF, pack_phase_ref(p, rs, rc))      # 返回时在 Ew 之后
    await bus.edge(39)                                         # 下一次读在 Ew+40 被采样
    model.add(abs(o[p][0] - rs), abs(o[p][1] - rc))
    await check_stats("PHASE_REF 写在 Ew、不读 RESULT，统计读从 Ew+40 起")

    # 11. 清零与在途结果，只用 spec 保证的两边：
    #     Ew <= Ec-40 的已在清零前计入并被清掉；Ew >= Ec+1（清零的下一拍写）的计入清零后的统计
    p = 0xA000
    rs, rc = refs_for(p, fit(p, -3, 0), fit(p, 1, 1))
    await bus.write(PHASE_REF, pack_phase_ref(p, rs, rc))      # Ew
    await bus.edge(39)
    await bus.write(CONTROL, 1)                                # Ec = Ew+40
    model.clear()
    q = 0x2000
    qs, qc = refs_for(q, fit(q, 1, 0), fit(q, -2, 1))
    await bus.write(PHASE_REF, pack_phase_ref(q, qs, qc))      # Ew' = Ec+1
    w, _ = await bus.read_result()
    assert (w >> 32) & 0xFFFF == q, f"cycle {bus.cycle}: RESULT={w:#018x}，相位字段应为 {q:#06x}"
    model.add(abs(o[q][0] - qs), abs(o[q][1] - qc))
    await check_stats("Ew 写 PHASE_REF、Ew+40 清零、Ec+1 再写 PHASE_REF 后（只应有后一个）")

    # 12. 再积累一些，然后复位：在 R+4 起被采样的读看到全为 0，RESULT 为 0；之后仍能正常计入
    for i in range(5):
        q = rnd.choice(phases)
        await counted(q, fit(q, 2, 0), fit(q, -3, 1), f"复位前 {i}")
    assert model.v[TOTAL] == 6, f"测试自身：TOTAL 模型 {model.v[TOTAL]}"
    await bus.reset(low=3, after=4)
    model.clear()
    await check_stats("复位后（复位前 TOTAL=6，读从 R+4 起）")
    w, _ = await bus.read_result("（复位后）")
    assert w == 0, f"cycle {bus.cycle}: 复位后 RESULT={w:#018x}，应为 0（HAVE=0）"
    await counted(0x2000, fit(0x2000, 1, 0), 0, "复位后再计入")
    bus.check_rvalid_count()


@cocotb.test()
async def test_regmap(dut):
    """寄存器表（spec §4，不是合同要求本身）：ID、INFO、未映射序号和只写寄存器读 0、写只读或未映射序号无作用。"""
    bus = await setup(dut)
    v = await bus.read_plain(ID, "ID")
    assert v == ID_VALUE, f"cycle {bus.cycle}: ID 读到 {v:#018x}，应为 {ID_VALUE:#018x}"
    v = await bus.read_plain(INFO, "INFO")
    assert (v & 0xFF) == 32, f"cycle {bus.cycle}: INFO[7:0]={v & 0xFF}，spec §4 为 L=32；INFO={v:#x}"
    assert v >> 16 == 0, f"cycle {bus.cycle}: INFO={v:#x} 的 [63:16] 应为 0"
    await bus.write(PHASE, 0x1234)
    for r in (PHASE, PHASE_REF, CONTROL, 6, 7, 19, 20, 255, 0x1FFFF, 0x3FFFF):
        v = await bus.read_plain(r, f"（序号 {r:#x}）")
        assert v == 0, f"cycle {bus.cycle}: 读序号 {r:#x} 得 {v:#x}，spec §4 要求读 0"
    for r in (ID, INFO, RESULT, 6, 0x3FFFF):
        await bus.write(r, 0xFFFFFFFFFFFFFFFF)
    v = await bus.read_plain(ID, "ID（写过之后）")
    assert v == ID_VALUE, f"cycle {bus.cycle}: 写 ID 之后 ID 读到 {v:#018x}，只读寄存器应不受写影响"
    w, _ = await bus.read_result()
    assert (w >> 32) & 0xFFFF == 0x1234 and (w >> 48) & 1, (
        f"cycle {bus.cycle}: 写其他序号后 RESULT={w:#018x}，相位字段应仍为 0x1234、HAVE=1")
    bus.check_rvalid_count()
