"""wdt_timer 的 cocotb 测试：每个需求一个测试，都在交付的顶层 wdt_timer 上跑。

台架（wdt_bench.Bench）每拍把 reg_rvalid、应答拍的 reg_rdata 和逐拍参考模型（wdt_ref.Model，
按 spec/architecture.md 写成）比较；测试另外用 spec 的推论直接断言关键数字（周期、停留、超时沿、W），
所以即使模型错了，这些数字也会单独暴露出来。
"""

import random

import cocotb

import wdt_ref as R
from wdt_bench import Bench

TOP = "wdt_timer"
METRICS = {}

MAGIC = R.MAGIC


def expect(cond, msg):
    if not cond:
        raise AssertionError(msg)


async def new_bench(dut, label):
    b = Bench(dut, label)
    await b.start()
    await b.reset()
    return b


async def at(b, edge):
    """空闲到下一个 step 正好落在沿 `edge`。"""
    n = edge - 1 - b.m.edge_no
    expect(n >= 0, f"测试内部：目标沿 {edge} 已经过去（当前 {b.m.edge_no}）")
    await b.idle(n)


async def tmr_stop_clear(b):
    await b.write(R.TMR_CTRL, 0)
    await b.write(R.TMR_FLAGS, 3)


async def tmr_cfg(b, psc, c0, c1):
    await b.write(R.TMR_PSC, psc)
    await b.write(R.TMR_CMP0, c0)
    await b.write(R.TMR_CMP1, c1)


async def wdt_off_clear(b):
    await b.write(R.WDT_CTRL, 0)
    await b.write(R.WDT_FLAGS, 7)
    await b.write(R.WDT_RESETS, 0)


# ===========================================================================
# FUNC_TIMER
# ===========================================================================
@cocotb.test()
async def test_func_timer(dut):
    b = await new_bench(dut, "FUNC_TIMER")

    # --- A. 用户的例子：PSC=0、CMP0=100、CMP1=250、自动重装，逐拍读 TMR_COUNT ---
    await tmr_cfg(b, 0, 100, 250)
    S = await b.write(R.TMR_CTRL, 1)
    vals = await b.reads([R.TMR_COUNT] * 560)       # 第 i 个读返回 X[S+i]
    for i, v in enumerate(vals):
        expect(v == i % 251, f"A: 启动沿 S={S}，X[S+{i}].count 读到 {v}，按周期 251 应为 {i % 251}")
    zeros = [i for i, v in enumerate(vals) if v == 0]
    expect(zeros[:3] == [0, 251, 502], f"A: 计数回 0 的位置 {zeros[:3]}，周期应为 251")
    expect(vals.count(250) == 2, "A: 在 CMP1=250 上每个周期应停留 1 拍")
    # 标志置位的拍：逐拍读 TMR_FLAGS
    await tmr_stop_clear(b)
    S = await b.write(R.TMR_CTRL, 1)
    fl = await b.reads([R.TMR_FLAGS] * 260)
    expect(fl[99] == 0 and fl[100] == 1, f"A: FLAG0 应在 count 变为 100 的沿 S+100 置位，读到 "
           f"X[S+99]={fl[99]}, X[S+100]={fl[100]}")
    expect(fl[249] == 1 and fl[250] == 3, f"A: FLAG1 应在 S+250 置位，读到 X[S+249]={fl[249]}, "
           f"X[S+250]={fl[250]}")

    # --- B. PSC=9：每个值保持 10 拍，在 CMP1 上停留 10 拍，周期 (5+1)*10 = 60 ---
    await tmr_stop_clear(b)
    await tmr_cfg(b, 9, 3, 5)
    S = await b.write(R.TMR_CTRL, 1)
    vals = await b.reads([R.TMR_COUNT] * 185)
    for i, v in enumerate(vals):
        expect(v == (i // 10) % 6, f"B: PSC=9，X[S+{i}].count 读到 {v}，应为 {(i // 10) % 6}")
    expect(vals[:60].count(5) == 10, "B: PSC=9 时在 CMP1 上应停留 10 拍")

    # --- C. 随机 PSC / CMP，逐拍对照闭式 ---
    for _ in range(4):
        psc = random.randrange(1, 40)
        c1 = random.randrange(1, 12)
        c0 = random.randrange(0, 14)
        await tmr_stop_clear(b)
        await tmr_cfg(b, psc, c0, c1)
        S = await b.write(R.TMR_CTRL, 1)
        n = min(2 * (c1 + 1) * (psc + 1) + 5, 1500)
        vals = await b.reads([R.TMR_COUNT] * n)
        for i, v in enumerate(vals):
            want = (i // (psc + 1)) % (c1 + 1)
            expect(v == want, f"C: PSC={psc} CMP1={c1}，X[S+{i}].count 读到 {v}，应为 {want}")
        f = await b.read(R.TMR_FLAGS)
        expect(f == (3 if c0 <= c1 else 2), f"C: PSC={psc} CMP0={c0} CMP1={c1} 两个周期后 "
               f"TMR_FLAGS={f}")
    # 大预分频 PSC=65535，CMP1=2：周期 3*65536 拍，看计数点前后
    await tmr_stop_clear(b)
    await tmr_cfg(b, 65535, 1, 2)
    S = await b.write(R.TMR_CTRL, 1)
    for k, want in ((65535, [0, 1]), (2 * 65536 - 1, [1, 2]), (3 * 65536 - 1, [2, 0, 0])):
        await at(b, S + k + 1)
        v = await b.reads([R.TMR_COUNT] * len(want))
        expect(v == want, f"C: PSC=65535，X[S+{k}..].count 读到 {v}，应为 {want}（计数点在 "
               f"S+65536·k）")
    f = await b.read(R.TMR_FLAGS)
    expect(f == 3, f"C: PSC=65535 一个周期后 TMR_FLAGS={f}，应为 3")

    # --- D. 单次：停在 CMP1，RUN 读 0 ---
    await tmr_stop_clear(b)
    await tmr_cfg(b, 0, 100, 250)
    S = await b.write(R.TMR_CTRL, 3)
    ctl = await b.reads([R.TMR_CTRL, R.TMR_COUNT] * 140)
    for j in range(140):
        i_c, i_n = 2 * j, 2 * j + 1                # 读在沿 S+1+i，返回 X[S+i]
        expect(ctl[i_n] == min(i_n, 250), f"D: 单次，X[S+{i_n}].count={ctl[i_n]}，"
               f"应为 {min(i_n, 250)}")
        want = 3 if i_c < 250 else 2
        expect(ctl[i_c] == want, f"D: 单次，X[S+{i_c}] TMR_CTRL={ctl[i_c]}，应为 {want}")
    await b.idle(3000)
    v = await b.reads([R.TMR_CTRL, R.TMR_COUNT, R.TMR_FLAGS])
    expect(v == [2, 250, 3], f"D: 单次停住 3000 拍后读到 CTRL/COUNT/FLAGS={v}，应为 [2, 250, 3]")
    # 单次停住后清标志，不再置位
    await b.write(R.TMR_FLAGS, 3)
    await b.idle(300)
    v = await b.read(R.TMR_FLAGS)
    expect(v == 0, f"D: 单次停住后清标志再等 300 拍，TMR_FLAGS={v}，应为 0")
    # 单次 + PSC=3：停在 S+CMP1*(PSC+1)
    await tmr_cfg(b, 3, 2, 7)
    S = await b.write(R.TMR_CTRL, 3)
    await at(b, S + 7 * 4)
    v = await b.reads([R.TMR_CTRL, R.TMR_CTRL, R.TMR_COUNT])
    expect(v == [3, 2, 7], f"D: PSC=3 单次应在 S+28 停：X[S+27], X[S+28] 的 CTRL 和 X[S+29] 的 COUNT "
           f"读到 {v}，应为 [3, 2, 7]")

    # --- E. CMP1=0 ---
    await tmr_stop_clear(b)
    await tmr_cfg(b, 0, 5, 0)                       # CMP0 > CMP1
    S = await b.write(R.TMR_CTRL, 1)
    v = await b.reads([R.TMR_FLAGS] + [R.TMR_COUNT] * 20)
    expect(v[0] == 2, f"E: CMP1=0 自动重装，启动沿应置 FLAG1，X[S] TMR_FLAGS={v[0]}")
    expect(all(x == 0 for x in v[1:]), f"E: CMP1=0 自动重装，count 应一直为 0：{v[1:]}")
    c = await b.write(R.TMR_FLAGS, 3)
    v = await b.read(R.TMR_FLAGS)
    expect(v == 2, f"E: CMP1=0、PSC=0 每拍都回 0 置 FLAG1，清除同沿置位优先：读到 {v}，应为 2")
    await b.write(R.TMR_CTRL, 0)
    await b.write(R.TMR_FLAGS, 3)
    await b.write(R.TMR_CMP0, 0)
    S = await b.write(R.TMR_CTRL, 3)                # 单次，CMP1=0：启动沿就停
    v = await b.reads([R.TMR_CTRL, R.TMR_COUNT, R.TMR_FLAGS])
    expect(v == [2, 0, 3], f"E: CMP1=0 单次启动沿应停：CTRL/COUNT/FLAGS={v}，应为 [2, 0, 3]")

    # --- F. CMP0 > CMP1，自动重装：FLAG0 永远不置 ---
    await tmr_stop_clear(b)
    await tmr_cfg(b, 1, 300, 250)
    S = await b.write(R.TMR_CTRL, 1)
    await b.idle(5 * 251 * 2 + 37)
    v = await b.read(R.TMR_FLAGS)
    expect(v == 2, f"F: CMP0=300>CMP1=250，5 个周期后 TMR_FLAGS={v}，应为 2（FLAG0 不置）")

    # --- G. 运行中改 CMP1 / PSC / CMP0 ---
    await tmr_stop_clear(b)
    await tmr_cfg(b, 0, 7000, 1000)
    S = await b.write(R.TMR_CTRL, 1)
    await at(b, S + 500)
    c = await b.write(R.TMR_CMP1, 100)              # 沿 S+500：仍用旧 CMP1 推进到 500
    v = await b.reads([R.TMR_COUNT] * 4)
    expect(v == [500, 0, 1, 2], f"G: 沿 S+500 把 CMP1 改成 100（小于 count），下一个计数点应回 0："
           f"读到 {v}")
    f = await b.read(R.TMR_FLAGS)
    expect(f == 0, f"G: 改 CMP1 回 0 时 0 不等于 CMP0/CMP1，不应置标志：TMR_FLAGS={f}")
    # 单次中把 CMP1 改到小于 count：下一个计数点停，count 不变
    await tmr_stop_clear(b)
    await tmr_cfg(b, 0, 7000, 1000)
    S = await b.write(R.TMR_CTRL, 3)
    await at(b, S + 300)
    await b.write(R.TMR_CMP1, 10)
    v = await b.reads([R.TMR_CTRL, R.TMR_CTRL, R.TMR_COUNT, R.TMR_CTRL])
    expect(v == [3, 2, 300, 2], f"G: 单次中 CMP1 改小，应在下一个计数点停住、count 不变：{v}")
    # 运行中把 PSC 改小到低于 pcnt：下一个沿就是计数点
    await tmr_stop_clear(b)
    await tmr_cfg(b, 20, 7000, 1000)
    S = await b.write(R.TMR_CTRL, 1)
    await at(b, S + 21 * 3 + 15)                    # count=3，pcnt=15
    await b.write(R.TMR_PSC, 5)
    v = await b.reads([R.TMR_COUNT] * 14)
    expect(v[:8] == [3, 4, 4, 4, 4, 4, 4, 5], f"G: pcnt=15 时把 PSC 改成 5，下一沿应计数、"
           f"此后每 6 拍一个计数点：读到 {v}")
    # 运行中改 CMP0：等于当前 count 不置标志，改到前方会在到达时置
    await at(b, b.m.edge_no + 2)
    cur = b.m.count
    await b.write(R.TMR_CTRL, 0)                    # 停住，count 固定
    cur = await b.read(R.TMR_COUNT)
    await b.write(R.TMR_CMP0, cur)
    await b.idle(20)
    f = await b.read(R.TMR_FLAGS)
    expect(f == 0, f"G: 把 CMP0 写成当前 count={cur} 不应置 FLAG0：TMR_FLAGS={f}")

    # --- H. T3 / T1 的同沿情况 ---
    # 单次运行中，在 count 到 CMP1 的沿写 RUN=1：自动停止优先
    await tmr_stop_clear(b)
    await tmr_cfg(b, 0, 3, 20)
    S = await b.write(R.TMR_CTRL, 3)
    await at(b, S + 20)
    await b.write(R.TMR_CTRL, 3)
    v = await b.reads([R.TMR_CTRL, R.TMR_COUNT])
    expect(v == [2, 20], f"H: 沿 S+20（单次到 CMP1）写 RUN=1，自动停止优先：CTRL/COUNT={v}")
    # 单次运行中，在要停的沿写 {ONESHOT=0, RUN=1}：用旧 ONESHOT 推进 → 仍停，ONESHOT 取新值 0
    await tmr_stop_clear(b)
    S = await b.write(R.TMR_CTRL, 3)
    await at(b, S + 20)
    await b.write(R.TMR_CTRL, 1)
    v = await b.reads([R.TMR_CTRL, R.TMR_COUNT])
    expect(v == [0, 20], f"H: 沿 S+20 写 RUN=1、ONESHOT=0：本沿用旧 ONESHOT 停住，读到 {v}，"
           f"应为 [0, 20]")
    # 自动重装中，在回 0 的计数点写 {ONESHOT=1, RUN=1}：本沿仍回 0，之后按单次停在 CMP1
    await tmr_stop_clear(b)
    S = await b.write(R.TMR_CTRL, 1)
    await at(b, S + 21)                             # count 在 S+20 变为 20，S+21 回 0
    await b.write(R.TMR_CTRL, 3)
    v = await b.reads([R.TMR_COUNT, R.TMR_CTRL])
    expect(v == [0, 3], f"H: 沿 S+21 改为单次：本沿用旧模式回 0，读到 COUNT/CTRL={v}")
    await b.idle(40)
    v = await b.reads([R.TMR_COUNT, R.TMR_CTRL])
    expect(v == [20, 2], f"H: 改为单次后应停在 CMP1=20：COUNT/CTRL={v}")
    # 运行中写 RUN=1：不重新开始
    await tmr_stop_clear(b)
    await tmr_cfg(b, 0, 7000, 1000)
    S = await b.write(R.TMR_CTRL, 1)
    await at(b, S + 50)
    await b.write(R.TMR_CTRL, 1)
    v = await b.read(R.TMR_COUNT)
    expect(v == 50, f"H: 沿 S+50 运行中写 RUN=1 不应重新开始：X[S+50].count={v}，应为 50")
    # 在计数点那一沿停止：本沿不推进
    await tmr_cfg(b, 4, 7000, 1000)
    await b.idle(30)
    tick = None
    for k in range(1, 8):
        mm = b.m.copy()
        mm.advance(k - 1)
        if mm.pcnt >= mm.psc:
            tick = b.m.edge_no + k
            break
    await at(b, tick)
    mm = b.m.copy()
    await b.write(R.TMR_CTRL, 0)
    v = await b.read(R.TMR_COUNT)
    expect(v == mm.count, f"H: 在计数点沿 {tick} 写 RUN=0，本沿不推进：count={v}，应为 {mm.count}")
    await b.idle(30)
    v2 = await b.read(R.TMR_COUNT)
    expect(v2 == v, f"H: 停止后 count 应保持 {v}，读到 {v2}")
    # 重新启动：count、pcnt 都从 0
    S = await b.write(R.TMR_CTRL, 1)
    v = await b.reads([R.TMR_COUNT] * 12)
    expect(v == [0] * 5 + [1] * 5 + [2] * 2, f"H: 重新启动后 count 应从 0、每 5 拍加 1：{v}")

    # --- I. 清标志与置位同沿：置位优先 ---
    await tmr_stop_clear(b)
    await tmr_cfg(b, 0, 10, 20)
    S = await b.write(R.TMR_CTRL, 1)
    await at(b, S + 10)
    await b.write(R.TMR_FLAGS, 3)
    v = await b.read(R.TMR_FLAGS)
    expect(v == 1, f"I: 沿 S+10 FLAG0 置位同时写 1 清除：置位优先，读到 {v}，应为 1")
    await b.write(R.TMR_FLAGS, 1)
    v = await b.read(R.TMR_FLAGS)
    expect(v == 0, f"I: 不同沿清 FLAG0 应清掉：读到 {v}")

    # --- J. 32 位计数：PSC=0、CMP1=0xFFFFFFFF 跑 120 万拍 ---
    await tmr_stop_clear(b)
    await tmr_cfg(b, 0, 1_100_000, R.M32)
    S = await b.write(R.TMR_CTRL, 1)
    await at(b, S + 1_200_001)
    v = await b.reads([R.TMR_COUNT, R.TMR_FLAGS])
    expect(v == [1_200_000, 1], f"J: 120 万拍后 COUNT/FLAGS={v}，应为 [1200000, 1]")
    await b.write(R.TMR_CTRL, 0)
    await b.idle(10)


# ===========================================================================
# FUNC_WDT
# ===========================================================================
@cocotb.test()
async def test_func_wdt(dut):
    b = await new_bench(dut, "FUNC_WDT")

    # --- A. 使能后从 0 计时，计满 T 超时，立刻从 0 重新计时 ---
    await b.write(R.WDT_TIMEOUT, 100)
    E = await b.write(R.WDT_CTRL, 1)
    vals = await b.reads([R.WDT_COUNT] * 250)       # 第 i 个读返回 X[E+i]
    for i, v in enumerate(vals):
        expect(v == i % 100, f"A: T=100，X[E+{i}].wcount 读到 {v}，应为 {i % 100}")
    r = await b.reads([R.WDT_RESETS, R.WDT_FLAGS])
    expect(r == [2, 5], f"A: 两次计满超时后 RESETS/FLAGS={r}，应为 [2, 5]")
    # 复位次数逐拍：再开一次，逐拍读
    await wdt_off_clear(b)
    await b.write(R.WDT_TIMEOUT, 30)
    E = await b.write(R.WDT_CTRL, 1)
    vals = await b.reads([R.WDT_RESETS] * 95)
    for i, v in enumerate(vals):
        expect(v == i // 30, f"A: T=30，X[E+{i}].RESETS 读到 {v}，应为 {i // 30}")
    expect(vals[29] == 0 and vals[30] == 1, "A: 第一次超时应在沿 E+T")

    # --- B. 喂狗边界：超时前一拍、超时那一拍、超时后一拍 ---
    T = 50
    await wdt_off_clear(b)
    await b.write(R.WDT_TIMEOUT, T)
    E = await b.write(R.WDT_CTRL, 1)
    await at(b, E + 17)
    F = await b.write(R.WDT_FEED, MAGIC)
    await at(b, F + T - 1)
    F = await b.write(R.WDT_FEED, MAGIC)            # 超时前一拍
    v = await b.reads([R.WDT_RESETS, R.WDT_FLAGS, R.WDT_COUNT])
    expect(v == [0, 0, 2], f"B: 在 F+T-1 喂狗不应超时：RESETS/FLAGS/COUNT={v}，应为 [0, 0, 2]")
    await at(b, F + T)
    F = await b.write(R.WDT_FEED, MAGIC)            # 正好在超时那一拍
    v = await b.reads([R.WDT_RESETS, R.WDT_FLAGS, R.WDT_COUNT])
    expect(v == [0, 0, 2], f"B: 在 F+T（超时那一拍）喂狗：喂狗优先，不超时；读到 {v}，应为 [0, 0, 2]")
    await at(b, F + T + 1)
    F2 = await b.write(R.WDT_FEED, MAGIC)           # 超时后一拍：超时已在 F+T 发生
    v = await b.reads([R.WDT_RESETS, R.WDT_FLAGS, R.WDT_COUNT])
    expect(v == [1, 5, 2], f"B: 在 F+T+1 喂狗，超时已在 F+T 发生：RESETS/FLAGS/COUNT={v}，"
           f"应为 [1, 5, 2]")
    # 有效喂狗后下一次超时在 F2+T
    await b.write(R.WDT_FLAGS, 7)
    await at(b, F2 + T)
    v = await b.reads([R.WDT_RESETS, R.WDT_RESETS])
    expect(v == [1, 2], f"B: 有效喂狗在沿 {F2}，下一次超时应在 F+T：X[F+T-1], X[F+T] 的 RESETS={v}")

    # --- C. 写错魔数：各种错值，RESETS 恰好加 1，置 BAD_FEED 与 WDT_FLAG，wcount 回 0 ---
    T = 1000
    await wdt_off_clear(b)
    await b.write(R.WDT_TIMEOUT, T)
    await b.write(R.WDT_CTRL, 1)
    bads = [0, MAGIC + 1, MAGIC - 1, MAGIC ^ 0x8000_0000, MAGIC ^ 1, (1 << 32) | MAGIC,
            (0xFFFF_FFFF << 32) | MAGIC, (1 << 63) | MAGIC, MAGIC << 32, R.M64, 0x5AFE_C0DE_0000_0000,
            0xC0DE_5AFE, random.randrange(1 << 64) | (1 << 40)]
    for k, bv in enumerate(bads):
        await b.idle(random.randrange(3, 40))
        await b.write(R.WDT_FLAGS, 7)
        B = await b.write(R.WDT_FEED, bv)
        v = await b.reads([R.WDT_RESETS, R.WDT_FLAGS, R.WDT_COUNT])
        expect(v == [k + 1, 3, 2], f"C: 写错魔数 {bv:#018x}：X[B].RESETS/X[B+1].FLAGS/X[B+2].COUNT"
               f"={v}，应为 [{k + 1}, 3, 2]")
    # 写错之后下一次计满超时在 B+T
    B = await b.write(R.WDT_FEED, 0x1234)
    n0 = len(bads) + 1
    await at(b, B + T)
    v = await b.reads([R.WDT_RESETS, R.WDT_RESETS])
    expect(v == [n0, n0 + 1], f"C: 写错魔数在沿 B，下一次计满超时应在 B+T：RESETS={v}")
    # 有效喂狗夹在中间不加 RESETS
    await b.write(R.WDT_FEED, MAGIC)
    v = await b.read(R.WDT_RESETS)
    expect(v == n0 + 1, f"C: 有效喂狗不应加 RESETS：{v}")

    # --- D. 写错与计满超时同沿：RESETS 只加 1，BAD_FEED 和 EXPIRED 都置 ---
    T = 40
    await wdt_off_clear(b)
    await b.write(R.WDT_TIMEOUT, T)
    E = await b.write(R.WDT_CTRL, 1)
    await at(b, E + T)
    await b.write(R.WDT_FEED, MAGIC + 2)
    v = await b.reads([R.WDT_RESETS, R.WDT_FLAGS, R.WDT_COUNT])
    expect(v == [1, 7, 2], f"D: 写错魔数与计满超时同沿：RESETS/FLAGS/COUNT={v}，应为 [1, 7, 2]")

    # --- E. T=0 与 T=1：使能后每个沿都超时 ---
    for T in (0, 1):
        await wdt_off_clear(b)
        await b.write(R.WDT_TIMEOUT, T)
        E = await b.write(R.WDT_CTRL, 1)
        v = await b.reads([R.WDT_RESETS] * 20)
        expect(v == list(range(20)), f"E: T={T}，X[E..E+19].RESETS 读到 {v}，应为 0..19")
        v = await b.reads([R.WDT_COUNT, R.WDT_FLAGS])
        expect(v == [0, 5], f"E: T={T} COUNT/FLAGS={v}")
        await b.write(R.WDT_FEED, MAGIC)            # 有效喂狗：本沿不超时
        v = await b.reads([R.WDT_COUNT])
        await b.write(R.WDT_CTRL, 0)

    # --- F. 未使能：喂狗一律忽略 ---
    await wdt_off_clear(b)
    await b.write(R.WDT_TIMEOUT, 5)
    for bv in (0, MAGIC, MAGIC + 1, R.M64):
        await b.write(R.WDT_FEED, bv)
    await b.idle(50)
    v = await b.reads([R.WDT_RESETS, R.WDT_FLAGS, R.WDT_COUNT, R.WDT_CTRL])
    expect(v == [0, 0, 0, 0], f"F: 未使能时喂狗/等待不应有任何效果：RESETS/FLAGS/COUNT/CTRL={v}")

    # --- G. 关闭保持计数，再使能从 0 ---
    await b.write(R.WDT_TIMEOUT, 100000)
    E = await b.write(R.WDT_CTRL, 1)
    await at(b, E + 300)
    D = await b.write(R.WDT_CTRL, 0)
    v1 = await b.read(R.WDT_COUNT)
    await b.idle(200)
    v2 = await b.read(R.WDT_COUNT)
    expect(v1 == v2 == 299, f"G: 沿 E+300 关闭，wcount 应保持 X[E+299]=299：读到 {v1}, {v2}")
    E = await b.write(R.WDT_CTRL, 1)
    v = await b.reads([R.WDT_COUNT] * 3)
    expect(v == [0, 1, 2], f"G: 再使能后应从 0 计时：{v}")
    await b.write(R.WDT_CTRL, 1)                    # W3：运行中写 EN=1 照常计时
    v = await b.read(R.WDT_COUNT)
    expect(v == 5, f"G: 运行中写 EN=1 不应重新开始：wcount={v}，应为 5")

    # --- H. 清复位次数 / 清标志与事件同沿 ---
    T = 60
    await wdt_off_clear(b)
    await b.write(R.WDT_TIMEOUT, T)
    E = await b.write(R.WDT_CTRL, 1)
    await at(b, E + T)
    await b.write(R.WDT_RESETS, 0xDEAD)
    v = await b.read(R.WDT_RESETS)
    expect(v == 1, f"H: 清复位次数与计满超时同沿，应得 1：读到 {v}")
    await b.write(R.WDT_RESETS, 0)
    v = await b.read(R.WDT_RESETS)
    expect(v == 0, f"H: 不同沿清复位次数应得 0：读到 {v}")
    await at(b, E + 2 * T)
    await b.write(R.WDT_FLAGS, 7)
    v = await b.reads([R.WDT_FLAGS, R.WDT_RESETS])
    expect(v == [5, 1], f"H: 清标志与计满超时同沿，置位优先：FLAGS/RESETS={v}，应为 [5, 1]")
    await b.write(R.WDT_FLAGS, 4)
    v = await b.read(R.WDT_FLAGS)
    expect(v == 1, f"H: 只清 EXPIRED：FLAGS={v}，应为 1")

    # --- I. 运行中改 T：下一沿起用新值 ---
    await wdt_off_clear(b)
    await b.write(R.WDT_TIMEOUT, 1000)
    E = await b.write(R.WDT_CTRL, 1)
    await at(b, E + 500)
    await b.write(R.WDT_TIMEOUT, 100)               # 沿 E+500 仍用旧 T：wcount=500
    v = await b.reads([R.WDT_COUNT, R.WDT_RESETS, R.WDT_COUNT])
    expect(v == [500, 1, 1], f"I: 运行中把 T 改成 100（小于 wcount）：下一沿超时，读到 {v}")

    # --- J. 长计数与定时器互不影响 ---
    await wdt_off_clear(b)
    await b.write(R.WDT_TIMEOUT, R.M32)
    await tmr_stop_clear(b)
    await tmr_cfg(b, 2, 5, 9)
    S = await b.write(R.TMR_CTRL, 1)
    E = await b.write(R.WDT_CTRL, 1)
    await at(b, E + 1_000_001)
    v = await b.reads([R.WDT_COUNT, R.WDT_RESETS, R.TMR_COUNT])
    expect(v == [1_000_000, 0, ((E + 1_000_002 - S) // 3) % 10],
           f"J: 100 万拍后 WDT_COUNT/RESETS/TMR_COUNT={v}")
    # 看门狗超时不影响定时器
    await b.write(R.WDT_TIMEOUT, 7)
    await b.idle(100)
    v = await b.reads([R.TMR_CTRL, R.TMR_COUNT])
    await b.write(R.WDT_CTRL, 0)
    await b.write(R.TMR_CTRL, 0)
    await b.idle(5)


# ===========================================================================
# FUNC_REGS
# ===========================================================================
@cocotb.test()
async def test_func_regs(dut):
    b = await new_bench(dut, "FUNC_REGS")
    d = dut

    # --- 复位值 ---
    vals = await b.check_all()
    for a, v in zip(R.MAPPED, vals):
        expect(v == R.RESET_VALUES[a], f"复位值：{R.name(a)} 读到 {v:#x}，应为 {R.RESET_VALUES[a]:#x}")

    # --- 读延迟 L=1：读在沿 T，rvalid 在沿 T 之后那一拍 ---
    t = await b.read_issue(R.ID)
    steps = 0
    while steps < 1100:
        await b.step()
        steps += 1
        if int(d.reg_rvalid.value):
            break
    expect(steps == 1, f"普通读：应在读选通之后的下一拍应答（L=1），实际第 {steps} 拍")
    METRICS["read_latency_cycles"] = steps

    # --- 延时读：每次正好挂 W=1000 拍 ---
    holds = []
    for a in (R.DELAY_LO, R.DELAY_HI, 0x1ABC, random.randrange(R.DELAY_LO, R.DELAY_HI + 1)):
        await b.idle(random.randrange(1, 5))
        t = await b.read_issue(a)
        steps = 0
        while steps < 1100:
            await b.step()
            steps += 1
            if int(d.reg_rvalid.value):
                break
        hold = steps - 1                            # rvalid 在沿 T+hold 之后的那一拍
        expect(hold == R.W, f"延时读 {a:#x}：rvalid 在沿 T+{hold} 之后，应正好在 T+{R.W} 之后")
        expect(int(d.reg_rdata.value) == R.DELAY_VALUE, f"延时读 {a:#x} 应答 "
               f"{int(d.reg_rdata.value):#x}，应为 0x3e8")
        holds.append(hold)
    lat = max(holds) + 1 + 1                        # board_replay 计法：选通拍算 1
    expect(lat < 1023 and lat + 16 <= 1023, f"W+L 应严格小于 1023 并留余量：{lat}")
    METRICS["delay_hold_cycles"] = max(holds)

    # --- 挂起期间的读被忽略，写照常执行 ---
    await b.write(R.TMR_CMP0, 0x1111)
    T = await b.read_issue(0x1234)
    await b.read_issue(R.ID)                        # T+1：忽略
    await b.write(R.TMR_CMP0, 0x2222)               # T+2：写照常
    await at(b, T + 500)
    await b.read_issue(0x1235)                      # 挂起中的延时读：忽略，不延长
    await at(b, T + R.W)
    await b.read_issue(R.VERSION)                   # T+W：仍忽略
    r = await b.read_issue(R.TMR_CMP0)              # T+W+1：照常
    await b.idle(1)
    expect(('r', R.TMR_CMP0, r) in b.resp and b.resp[('r', R.TMR_CMP0, r)] == 0x2222,
           "挂起期间的写应生效，T+W+1 的读应照常应答 0x2222")
    expect(('r', R.ID, T + 1) not in b.resp and ('r', R.VERSION, T + R.W) not in b.resp,
           "挂起期间的读不应应答")
    await b.idle(1100)                              # 确认 T+500 的延时读没有产生应答

    # --- RW 寄存器：写什么读什么（只保留表中的位），高 32 位忽略 ---
    for _ in range(40):
        a = random.choice([R.TMR_PSC, R.TMR_CMP0, R.TMR_CMP1, R.WDT_TIMEOUT])
        v = random.randrange(1 << 64)
        await b.write(a, v)
        mask = 0xFFFF if a == R.TMR_PSC else R.M32
        got = await b.read(a)
        expect(got == v & mask, f"{R.name(a)} 写 {v:#018x} 读回 {got:#x}，应为 {v & mask:#x}")
    await b.write(R.TMR_CMP1, R.M32)
    for v in (0xFFFF_FFFF_FFFF_FFFE, 0xF0, 0b10, 0b11 | (1 << 40), 0, 0b01, 0):
        await b.write(R.TMR_CTRL, v)
        got = await b.read(R.TMR_CTRL)
        expect(got == v & 3 or (v & 1 == 0 and got == v & 2), f"TMR_CTRL 写 {v:#x} 读回 {got:#x}")
    for v in (R.M64 - 1, 1 | (0xFF << 32), 0x2, 0):
        await b.write(R.WDT_CTRL, v)
        got = await b.read(R.WDT_CTRL)
        expect(got == v & 1, f"WDT_CTRL 写 {v:#x} 读回 {got:#x}")

    # --- 只读寄存器的写被忽略；WDT_FEED 读 0；DELAY 写忽略 ---
    for a in (R.ID, R.VERSION, R.TMR_COUNT, R.WDT_COUNT, R.WDT_FEED, R.DELAY_LO, 0x1800):
        await b.write(a, random.randrange(1 << 64))
    vals = await b.check_all()
    expect(vals[0] == R.ID_VALUE and vals[1] == 1 and vals[R.MAPPED.index(R.WDT_FEED)] == 0,
           f"ID/VERSION/WDT_FEED 写后读出应不变：{vals[:2]}")

    # --- W1C：TMR_FLAGS、WDT_FLAGS 逐位清；WDT_RESETS 任何写清 0 ---
    await tmr_stop_clear(b)
    await tmr_cfg(b, 0, 3, 5)
    await b.write(R.TMR_CTRL, 3)
    await b.idle(10)
    for wv, want in ((0xFFFF_FFFF_FFFF_FFFC, 3), (1, 2), (0, 2), (2, 0)):
        await b.write(R.TMR_FLAGS, wv)
        got = await b.read(R.TMR_FLAGS)
        expect(got == want, f"TMR_FLAGS 写 {wv:#x} 后读到 {got}，应为 {want}")
    await wdt_off_clear(b)
    await b.write(R.WDT_TIMEOUT, 20)
    await b.write(R.WDT_CTRL, 1)
    await b.write(R.WDT_FEED, 7)
    await b.idle(30)
    await b.write(R.WDT_CTRL, 0)
    got = await b.reads([R.WDT_FLAGS, R.WDT_RESETS])
    expect(got == [7, 2], f"一次写错加一次超时后 FLAGS/RESETS={got}，应为 [7, 2]")
    for wv, want in ((0xFFFF_FFFF_FFFF_FFF8, 7), (2, 5), (4, 1), (0, 1), (1, 0)):
        await b.write(R.WDT_FLAGS, wv)
        got = await b.read(R.WDT_FLAGS)
        expect(got == want, f"WDT_FLAGS 写 {wv:#x} 后读到 {got}，应为 {want}")
    for wv in (0, 1 << 63):
        await b.write(R.WDT_CTRL, 1)
        await b.idle(45)
        await b.write(R.WDT_CTRL, 0)
        before = await b.read(R.WDT_RESETS)
        await b.write(R.WDT_RESETS, wv)
        got = await b.read(R.WDT_RESETS)
        expect(before > 0 and got == 0, f"WDT_RESETS 写 {wv:#x} 应清 0：前 {before}，后 {got}")

    # --- 把每个寄存器设成非零值，再扫描全部 2^18 个索引（延时窗口除外）---
    await tmr_cfg(b, 0xA5A5, 0x1234_5678, 0x8765_4321)
    await b.write(R.TMR_CTRL, 1)
    await b.write(R.WDT_TIMEOUT, 0xF000_0000)
    await b.write(R.WDT_CTRL, 1)
    await b.write(R.WDT_FEED, 3)
    sweep = [a for a in range(1 << 18) if not R.is_delay(a)]
    nz = 0
    for i in range(0, len(sweep), 4096):
        vals = await b.reads(sweep[i:i + 4096])
        for a, v in zip(sweep[i:i + 4096], vals):
            if a not in R.NAMES:
                expect(v == 0, f"未定义索引 {a:#07x} 读出 {v:#x}，应为 0")
            else:
                nz += 1
    expect(nz == len(R.MAPPED), "扫描中映射寄存器的个数不对")

    # --- 未定义索引的写被忽略（随机索引、邻近 0x1FF00、映射寄存器的单比特别名）---
    cand = set(random.sample(sweep, 3000))
    cand |= set(range(0x1FEF0, 0x20000)) | {0x3FFFF, 0x3FF00, 0x2000, 0x0FFF, 0x0FFE}
    cand |= set(range(0x2, 0x40))
    for a in R.MAPPED:
        for k in range(18):
            cand.add(a ^ (1 << k))
    cand = sorted(x for x in cand if x not in R.NAMES and not R.is_delay(x))
    for a in cand:
        await b.write(a, random.choice([R.M64, random.randrange(1 << 64), 1, 3, 7, MAGIC]))
    await b.idle(2)
    await b.check_all()
    expect(b.m.tmo == 0xF000_0000 and b.m.cmp0 == 0x1234_5678 and b.m.psc == 0xA5A5,
           "测试内部：模型的配置不应被未定义索引的写改变")

    # --- 复位：挂起的延时读被取消，所有寄存器回到复位值 ---
    T = await b.read_issue(0x1777)
    await at(b, T + 100)
    for _ in range(3):
        await b.step(rst_n=0)
    await b.idle(R.W + 50)                          # 被取消的延时读不应应答（每拍比较 rvalid）
    vals = await b.check_all()
    for a, v in zip(R.MAPPED, vals):
        expect(v == R.RESET_VALUES[a], f"复位后：{R.name(a)} 读到 {v:#x}，应为 {R.RESET_VALUES[a]:#x}")


# ===========================================================================
# FUNC_RANDOM
# ===========================================================================
def _small(rng, hi=300):
    return rng.choice([0, 1, 2, rng.randrange(0, 16), rng.randrange(0, hi), rng.randrange(0, hi)])


def _bad_value(rng):
    k = rng.randrange(6)
    if k == 0:
        return MAGIC ^ (1 << rng.randrange(32))
    if k == 1:
        return MAGIC | (rng.randrange(1, 1 << 32) << 32)
    if k == 2:
        return MAGIC ^ (1 << rng.randrange(32, 64))
    if k == 3:
        return rng.choice([0, R.M64, MAGIC + 1, MAGIC - 1, MAGIC << 32])
    v = rng.randrange(1 << 64)
    return v if v != MAGIC else 0


@cocotb.test()
async def test_func_random(dut):
    b = await new_bench(dut, "FUNC_RANDOM")
    rng = random.Random(random.getrandbits(64))
    N_OPS = 20_400
    ops = 0
    kinds = {}
    status_regs = [R.TMR_CTRL, R.TMR_COUNT, R.TMR_FLAGS, R.WDT_CTRL, R.WDT_COUNT, R.WDT_FLAGS,
                   R.WDT_RESETS]
    all_regs = list(R.MAPPED)

    def wdt_deadline():
        """下一次计满超时的沿（看门狗使能时）。"""
        m = b.m
        if not m.en:
            return None
        return m.edge_no + max(m.tmo - m.wcount, 1)

    def tflag_edge():
        """下一次定时器标志置位的沿（3000 拍内）。"""
        mm = b.m.copy()
        mm.tflags = 0
        for i in range(1, 3000):
            mm.edge()
            if mm.tflags:
                return b.m.edge_no + i
        return None

    def tmr_tick():
        m = b.m
        if not m.run:
            return None
        return m.edge_no + max(m.psc - m.pcnt, 0) + 1

    while ops < N_OPS:
        k = rng.choices(
            ["tcfg", "tctl", "tchg", "wcfg", "wctl", "feed", "feed_edge", "bad", "bad_edge",
             "clrf", "clrf_edge", "clrr", "wait", "dwait", "rd"],
            weights=[6, 5, 5, 6, 4, 10, 8, 6, 3, 6, 4, 4, 14, 3, 6])[0]
        m = b.m
        touched = []
        if k == "tcfg":
            if rng.random() < 0.7:
                await b.write(R.TMR_CTRL, rng.choice([0, 2]))
            psc = rng.choice([0, 0, 0, 1, rng.randrange(0, 16), rng.randrange(0, 1 << 16)
                              if rng.random() < 0.05 else 3])
            c1 = rng.choice([_small(rng), _small(rng, 40), rng.randrange(1 << 32)
                             if rng.random() < 0.1 else 5])
            c0 = rng.choice([_small(rng), c1, max(c1 - 1, 0), c1 + 1, 0])
            for a, v in ((R.TMR_PSC, psc), (R.TMR_CMP0, c0 & R.M32), (R.TMR_CMP1, c1)):
                await b.write(a, v | (rng.randrange(1 << 32) << 32 if rng.random() < 0.2 else 0))
            await b.write(R.TMR_CTRL, rng.choice([1, 3, 1, 3, 0]))
            touched = [R.TMR_PSC, R.TMR_CMP0, R.TMR_CMP1, R.TMR_CTRL]
        elif k == "tctl":
            tk = tmr_tick()
            if tk is not None and rng.random() < 0.5:
                await at(b, tk + rng.choice([-1, 0, 0, 1]) if tk - 1 > m.edge_no else tk)
            await b.write(R.TMR_CTRL, rng.randrange(4) | (rng.randrange(4) << 2))
            touched = [R.TMR_CTRL, R.TMR_COUNT]
        elif k == "tchg":
            a = rng.choice([R.TMR_PSC, R.TMR_CMP0, R.TMR_CMP1])
            v = rng.choice([_small(rng), m.count, m.count + 1, max(m.count - 1, 0),
                            m.count + rng.randrange(1, 30)]) & R.M32
            tk = tmr_tick()
            if tk is not None and rng.random() < 0.5 and tk - 1 > m.edge_no:
                await at(b, tk + rng.choice([-1, 0]))
            await b.write(a, v)
            touched = [a, R.TMR_COUNT, R.TMR_FLAGS]
        elif k == "wcfg":
            if rng.random() < 0.5:
                await b.write(R.WDT_CTRL, 0)
            T = rng.choice([0, 1, 2, _small(rng), _small(rng, 2000), rng.randrange(1 << 32)
                            if rng.random() < 0.2 else 100])
            await b.write(R.WDT_TIMEOUT, T | (rng.randrange(1 << 32) << 32 if rng.random() < 0.2
                                              else 0))
            await b.write(R.WDT_CTRL, rng.choice([1, 1, 1, 0]))
            touched = [R.WDT_TIMEOUT, R.WDT_CTRL, R.WDT_COUNT]
        elif k == "wctl":
            await b.write(R.WDT_CTRL, rng.randrange(4))
            touched = [R.WDT_CTRL, R.WDT_COUNT]
        elif k in ("feed", "feed_edge", "bad", "bad_edge"):
            dl = wdt_deadline()
            if k.endswith("_edge") and dl is not None:
                off = rng.choice([-1, 0, 1]) if k == "feed_edge" else rng.choice([-1, 0, 0, 1])
                tgt = dl + off
                if tgt > m.edge_no and tgt - m.edge_no < 200_000:
                    await at(b, tgt)
            v = MAGIC if k.startswith("feed") else _bad_value(rng)
            await b.write(R.WDT_FEED, v)
            touched = [R.WDT_RESETS, R.WDT_FLAGS, R.WDT_COUNT]
        elif k in ("clrf", "clrf_edge"):
            a = rng.choice([R.TMR_FLAGS, R.WDT_FLAGS])
            if k == "clrf_edge":
                tgt = wdt_deadline() if a == R.WDT_FLAGS else tflag_edge()
                if tgt is not None and m.edge_no < tgt < m.edge_no + 200_000:
                    await at(b, tgt)
            await b.write(a, rng.randrange(8) | (rng.randrange(1 << 61) << 3 if rng.random() < 0.2
                                                  else 0))
            touched = [a]
        elif k == "clrr":
            dl = wdt_deadline()
            if dl is not None and rng.random() < 0.4 and m.edge_no < dl < m.edge_no + 200_000:
                await at(b, dl)
            await b.write(R.WDT_RESETS, rng.randrange(1 << 64))
            touched = [R.WDT_RESETS]
        elif k == "wait":
            n = rng.choice([0, 1, 2, rng.randrange(0, 12), rng.randrange(0, 12),
                            rng.randrange(10, 300), rng.randrange(300, 3000),
                            rng.randrange(1000, 60_000) if rng.random() < 0.15 else 7])
            await b.idle(n)
            touched = rng.sample(status_regs, 2)
        elif k == "dwait":
            T = await b.read_issue(rng.randrange(R.DELAY_LO, R.DELAY_HI + 1))
            if rng.random() < 0.5:                  # 挂起期间：写照常，读被忽略
                await at(b, T + rng.randrange(1, 900))
                await b.write(rng.choice([R.TMR_FLAGS, R.WDT_FLAGS]), rng.randrange(8))
                await b.read_issue(rng.choice(all_regs + [0x1555]))
            await at(b, T + R.W + 1)
            touched = rng.sample(status_regs, 2)
        else:
            touched = rng.sample(all_regs, 3) + [rng.randrange(1 << 18)]
            touched = [a for a in touched if not R.is_delay(a)]
        # 读回：本操作碰到的寄存器加随机的状态寄存器，每个都和模型逐位比较
        rd = list(dict.fromkeys(touched + rng.sample(status_regs, rng.randrange(1, 3))))
        rng.shuffle(rd)
        if rng.random() < 0.5:
            await b.reads(rd)
        else:
            for a in rd:
                await b.read(a)
                if rng.random() < 0.3:
                    await b.idle(rng.randrange(1, 6))
        ops += 1
        kinds[k] = kinds.get(k, 0) + 1
        # 周期性地让看门狗/定时器不要一直处于极长的超时值，以免状态太单一
        if ops % 2000 == 0:
            await b.check_all()
    await b.check_all()
    cocotb.log.info(f"FUNC_RANDOM: {ops} 次操作 {kinds}，比对过的读 {b.reads_checked}，"
                    f"仿真 {b.m.edge_no} 拍")
    expect(b.reads_checked >= ops, "比对过的读应不少于操作数")
    METRICS["random_ops"] = ops
