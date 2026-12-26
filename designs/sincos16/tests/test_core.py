"""计算核心 sincos16_core（顶层里的 u_core）单独的测试：PIPE（spec/architecture.md §3）。

计拍（spec §3）：输入在上升沿 E0 被采样（E0 之前驱动），结果在沿 E0+L 之后（RisingEdge 后 ReadOnly）可见，
L = 32。设 R 为复位后第一个采样到 rst_n=1 的沿：R 及以前采样到的 in_valid 丢弃，从 R+1 起每拍接收。
本测试在 R 及复位期间故意驱动 in_valid=1（必须不产生输出），从 R+1 起开始真正的输入。
"""
import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge

from sincos_common import FULL, ref, s16

TOP = "sincos16_core"
METRICS = {}
L_SPEC = 32
QUAD = {0x0000: (0, 32767), 0x4000: (32767, 0), 0x8000: (0, -32767), 0xC000: (-32767, 0)}


def make_schedule(rnd, phases):
    """sched[i]（i >= 1）是在沿 R+i 被采样的 (in_valid, in_phase)；连续段与气泡交替，气泡里相位是随机垃圾。"""
    sched = [None]
    it = iter(phases)
    left = len(phases)
    first = True
    while left:
        run = 3000 if first else rnd.choice([1, 1, 2, 3, 7, 31, 32, 33, 100, rnd.randint(1, 3000)])
        first = False
        for _ in range(min(run, left)):
            sched.append((1, next(it)))
            left -= 1
        if left:
            gap = rnd.choice([1, 1, 1, 2, 3, 5, 31, 32, 33, 64, rnd.randint(1, 100)])
            for _ in range(gap):
                sched.append((0, rnd.randrange(65536)))
    return sched


def check_value(p, s, c):
    rs, rc = ref(p)
    msgs = []
    if not (-FULL <= s <= FULL and -FULL <= c <= FULL):
        msgs.append(f"输出 (sin {s}, cos {c}) 超出 [-32767, 32767]")
    if p in QUAD and (s, c) != QUAD[p]:
        msgs.append(f"象限点应准确等于 {QUAD[p]}")
    if abs(s - rs) > 2 or abs(c - rc) > 2:
        msgs.append(f"参考 (sin {rs}, cos {rc})，误差 ({abs(s - rs)}, {abs(c - rc)}) 超过 2")
    return msgs


async def run_stream(dut, sched, tag, fails, counts):
    """从沿 R（索引 0）起逐拍驱动 sched，并在每个沿之后检查输出。返回首个 out_valid=1 的沿索引。"""
    first_out = None
    n_total = len(sched) - 1 + L_SPEC + 8
    for n in range(0, n_total + 1):
        if n > 0:
            await RisingEdge(dut.clk)          # 沿 R+n，采样 sched[n]
        nxt = sched[n + 1] if n + 1 < len(sched) else (0, (n * 7919) & 0xFFFF)
        dut.in_valid.value = nxt[0]
        dut.in_phase.value = nxt[1]
        await ReadOnly()
        k = n - L_SPEC
        exp = sched[k] if 1 <= k < len(sched) else (0, None)
        ov = dut.out_valid.value
        if not ov.is_resolvable:
            fails.append(f"{tag} 沿 R+{n}: out_valid 含 X/Z")
            if len(fails) > 20:
                return first_out
            continue
        ov = int(ov)
        if ov and first_out is None:
            first_out = n
        if exp[0]:
            counts["expected"] += 1
            if not ov:
                fails.append(f"{tag} 沿 R+{n}: out_valid=0，应为 1（相位 {exp[1]:#06x} 在沿 R+{k} 被采样，L=32）")
            else:
                s, c = s16(int(dut.out_sin.value)), s16(int(dut.out_cos.value))
                msgs = check_value(exp[1], s, c)
                if msgs:
                    fails.append(f"{tag} 沿 R+{n}: 相位 {exp[1]:#06x}（沿 R+{k} 采样）输出 (sin {s}, cos {c})：" +
                                 "；".join(msgs))
                else:
                    counts["ok"] += 1
        elif ov:
            fails.append(f"{tag} 沿 R+{n}: out_valid=1，但沿 R+{k} 没有被接收的输入（32 拍前无输入时应为 0）")
        if len(fails) > 20:
            return first_out
    return first_out


async def reset_with_garbage(dut, rnd, low=5):
    """复位期间和沿 R 上都驱动 in_valid=1（spec：必须丢弃）。返回时处在沿 R 之前、R 的输入已驱动好。"""
    dut.rst_n.value = 0
    for _ in range(low):
        dut.in_valid.value = 1
        dut.in_phase.value = rnd.randrange(65536)
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    dut.in_valid.value = 1                      # 在沿 R 被采样：应丢弃
    dut.in_phase.value = rnd.randrange(65536)


@cocotb.test()
async def test_pipe(dut):
    """全部 65536 个相位（随机排列）从 R+1 起输入，开头连续 3000 拍，之后连续段（1..3000 拍）与气泡（1..100 拍，
    含 31/32/33/64）交替；每个结果都必须恰好在 32 拍后出现、值正确（误差 ≤ 2、象限点准确、范围），没有输入的
    32 拍之后 out_valid=0。复位期间和沿 R 上的 in_valid=1 必须不产生输出。METRICS["latency_cycles"] 记测得的 L。
    """
    Clock(dut.clk, 10, unit="ns").start()
    rnd = random.Random(0xC0DE)
    dut.in_valid.value = 0
    dut.in_phase.value = 0
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    phases = list(range(65536))
    rnd.shuffle(phases)
    sched = make_schedule(rnd, phases)
    nvalid = sum(1 for x in sched[1:] if x[0])
    assert nvalid == 65536
    await reset_with_garbage(dut, rnd)
    await RisingEdge(dut.clk)                   # 沿 R
    fails = []
    counts = {"expected": 0, "ok": 0}
    first_out = await run_stream(dut, sched, "test_pipe", fails, counts)
    assert not fails, f"{len(fails)} 处不对（列出前 20 个）：\n" + "\n".join(fails[:20])
    assert counts["expected"] == 65536 and counts["ok"] == 65536, f"只检查了 {counts}，应为 65536 个结果"
    lat = first_out - 1                         # 第一个输入在沿 R+1 被采样
    assert lat == L_SPEC, f"测得的延迟 {lat} 拍，spec §3 为 {L_SPEC}"
    METRICS["latency_cycles"] = lat
    dut._log.info(f"PIPE: 65536 个结果都在 {lat} 拍后出现且值正确；输入共 {len(sched) - 1} 拍"
                  f"（其中气泡 {len(sched) - 1 - 65536} 拍）")


@cocotb.test()
async def test_core_reset(dut):
    """复位（spec §3，不是合同要求本身）：流水中途复位，在途的操作全部丢弃（之后 out_valid=0），
    复位释放后从 R+1 起照常接收，延迟仍为 32。"""
    Clock(dut.clk, 10, unit="ns").start()
    rnd = random.Random(0x5E7)
    dut.in_valid.value = 0
    dut.in_phase.value = 0
    dut.rst_n.value = 0
    await RisingEdge(dut.clk)
    await reset_with_garbage(dut, rnd)
    await RisingEdge(dut.clk)                   # 沿 R
    # 先连续输入 20 拍（在沿 R+1..R+20 采样，本应在 R+33..R+52 出来），不等它们出来
    fails = []
    for n in range(1, 21):
        dut.in_valid.value = 1
        dut.in_phase.value = rnd.randrange(65536)
        await RisingEdge(dut.clk)
    # 第二次复位（rst_n=0 在 R+21..R+23 被采样）：在途的 20 个必须丢弃，新 R' 之后的检查会看到它们是否还出来
    dut.rst_n.value = 0
    for n in range(3):
        dut.in_valid.value = 1
        dut.in_phase.value = rnd.randrange(65536)
        await RisingEdge(dut.clk)               # 第一个是 rst_n=0 被采样的沿 Er
    dut.rst_n.value = 1
    dut.in_valid.value = 1
    dut.in_phase.value = rnd.randrange(65536)
    await RisingEdge(dut.clk)                   # 新的沿 R
    sched = [None] + [(1, rnd.randrange(65536)) for _ in range(40)] + [(0, 0)] * 5 + \
            [(1, p) for p in (0x0000, 0x4000, 0x8000, 0xC000)]
    counts = {"expected": 0, "ok": 0}
    first_out = await run_stream(dut, sched, "复位之后", fails, counts)
    assert not fails, f"{len(fails)} 处不对：\n" + "\n".join(fails[:20])
    assert counts["ok"] == 44, f"复位后只看到 {counts}"
    assert first_out == 1 + L_SPEC, f"复位后第一个结果在沿 R+{first_out}，应在 R+{1 + L_SPEC}"
