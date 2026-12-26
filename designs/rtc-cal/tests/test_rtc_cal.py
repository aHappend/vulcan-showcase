"""rtc_cal：SET_READ 和 ADVANCE 的测试（顶层 rtc_cal，默认参数，只经寄存器总线）。

约定见 spec/architecture.md 第 2–7 节；期望值来自 tests/rtc_model.py（datetime）。
沿号、槽位的含义见 tests/rtc_bus.py。
"""
from __future__ import annotations

import random

import cocotb

import rtc_model as m
from rtc_bus import Bus
from rtc_tb import st, st_str, show, expect, rand_fields, garbage_wd, month_ends, NAMES

TOP = "rtc_cal"
METRICS = {}

assert m.selftest() > 0          # 参考模型先自检（已知日期、回绕、闹钟区间）

L_MAX = 1000


# ===================================================================== SET_READ
ILLEGAL = [
    ((2023, 2, 29, 0, 0, 0), "2023-02-29（平年）"),
    ((2024, 1, 1, 25, 0, 0), "25 点"),
    ((2100, 1, 1, 0, 0, 0), "2100 年"),
    ((1999, 12, 31, 23, 59, 59), "1999 年"),
    ((2024, 1, 1, 24, 0, 0), "24 点"),
    ((2024, 1, 1, 0, 60, 0), "60 分"),
    ((2024, 1, 1, 0, 0, 60), "60 秒"),
    ((2024, 1, 1, 0, 0, 200), "秒 200"),
    ((2024, 1, 1, 0, 0, 255), "秒 255"),
    ((2024, 1, 1, 0, 255, 0), "分 255"),
    ((2024, 1, 1, 128, 0, 0), "时 128"),
    ((2024, 1, 0, 0, 0, 0), "日 0"),
    ((2024, 1, 32, 0, 0, 0), "1 月 32 日"),
    ((2024, 4, 31, 0, 0, 0), "4 月 31 日"),
    ((2024, 6, 31, 0, 0, 0), "6 月 31 日"),
    ((2025, 9, 31, 0, 0, 0), "9 月 31 日"),
    ((2099, 11, 31, 0, 0, 0), "11 月 31 日"),
    ((2024, 2, 30, 0, 0, 0), "闰年 2 月 30 日"),
    ((2001, 2, 29, 0, 0, 0), "2001-02-29"),
    ((2099, 2, 29, 0, 0, 0), "2099-02-29"),
    ((2100, 2, 29, 0, 0, 0), "2100-02-29"),
    ((2024, 0, 1, 0, 0, 0), "月 0"),
    ((2024, 13, 1, 0, 0, 0), "月 13"),
    ((2024, 255, 1, 0, 0, 0), "月 255"),
    ((2024, 1, 255, 0, 0, 0), "日 255"),
    ((0, 1, 1, 0, 0, 0), "年 0"),
    ((0xFFFF, 1, 1, 0, 0, 0), "年 65535"),
    ((2000 + 256, 1, 1, 0, 0, 0), "年 2256"),
    ((1999 - 256, 1, 1, 0, 0, 0), "年 1743"),
    ((2024, 2, 29 + 256 - 256, 0, 0, 0x3C), "秒 60（闰日）"),
    ((2099, 12, 31, 23, 59, 60), "2099-12-31 23:59:60"),
]


@cocotb.test()
async def test_set_read(dut):
    """SET_READ：复位值；合法设置读回、星期由日期算出；非法设置被拒绝、时间不变、ERR 置 1 且只能写 1 清除；复位。"""
    rng = random.Random(0x5E7)
    bus = Bus(dut)
    await bus.start()

    # ---- 复位值（spec 第 3、4 节）
    await expect(bus, m.R_ID, m.ID_VALUE, "复位后 ID")
    await expect(bus, m.R_TIME, m.pack_time(m.RESET_TIME), "复位后 TIME（2000-01-01 00:00:00 星期六）")
    await expect(bus, m.R_STATUS, st(), "复位后 STATUS（ALARM、ERR、BUSY、MODE 均 0）")
    await expect(bus, m.R_ALARM, m.pack_alarm(m.RESET_ALARM), "复位后 ALARM")
    await expect(bus, m.R_CTRL, 0, "复位后 CTRL（正常模式）")
    await expect(bus, m.R_ADV_CYCLES, 0, "复位后 ADV_CYCLES")
    await expect(bus, m.R_SET_TIME, 0, "SET_TIME 读 0")
    await expect(bus, m.R_ADV_N, 0, "ADV_N 读 0")
    for a in (8, 0x100, 0x1FEFF, 0x20000, 0x3FFFF):
        await expect(bus, a, 0, f"未映射索引 {a:#x} 读 0")

    # ---- 合法设置：写后紧接下一拍读（间隔 0），正常模式和测试模式都测
    fixed = [m.RESET_TIME, (2000, 2, 29, 12, 34, 56), (2004, 2, 29, 0, 0, 0), (2096, 2, 29, 23, 59, 59),
             (2099, 12, 31, 23, 59, 59), (2024, 2, 29, 1, 2, 3), (2001, 2, 28, 23, 59, 59)] + month_ends()
    cases = fixed + [rand_fields(rng) for _ in range(250)]
    checked = 0
    for i, f in enumerate(cases):
        if i == len(cases) // 2:
            await bus.write(m.R_CTRL, 1)
            await expect(bus, m.R_CTRL, 1, "CTRL 写 1 后")
        mode = int(i >= len(cases) // 2)
        wv = garbage_wd(rng, f)
        e = await bus.write(m.R_SET_TIME, wv)
        got = await bus.read(m.R_TIME)
        want = m.pack_time(f)
        assert got == want, (f"合法 SET_TIME（沿 {e}，写值 {wv:#018x}，模式 {mode}）后下一拍读 TIME 得 "
                             f"{m.fmt(got)}，应为 {m.fmt(want)}（星期由日期算出 = {m.weekday(f)}）")
        checked += 1
        if i % 16 == 0:
            await expect(bus, m.R_STATUS, st(mode=mode), f"合法设置 {m.fmt(want)} 后 STATUS（不置 ERR、不置闹钟标志）")
    await bus.write(m.R_CTRL, 0)

    # 连续两拍写 SET_TIME：第二个生效
    a1, a2 = rand_fields(rng), rand_fields(rng)
    await bus.writes([(m.R_SET_TIME, m.pack(a1)), (m.R_SET_TIME, m.pack(a2))])
    await expect(bus, m.R_TIME, m.pack_time(a2), "连续两拍写 SET_TIME 后（应为第二个）")

    # ---- 非法设置
    rejected = 0
    for k, (bad, why) in enumerate(ILLEGAL * 2):
        mode = k >= len(ILLEGAL)
        await bus.write(m.R_CTRL, int(mode))
        good = rand_fields(rng)
        await bus.writes([(m.R_SET_TIME, m.pack(good)), (m.R_STATUS, 0x3)])
        await expect(bus, m.R_STATUS, st(mode=mode), f"清 ERR 后（准备非法设置 {why}）")
        bv = m.pack(bad, rng.randrange(8))
        assert not m.valid(bad)
        e = await bus.write(m.R_SET_TIME, bv)
        got = await bus.read(m.R_TIME)
        assert got == m.pack_time(good), (f"非法 SET_TIME {why}（写值 {bv:#018x}，沿 {e}，模式 {int(mode)}）"
                                          f"应被拒绝、时间不变：读 TIME 得 {m.fmt(got)}，应为 {m.fmt(m.pack_time(good))}")
        await expect(bus, m.R_STATUS, st(err=1, mode=mode), f"非法 SET_TIME {why} 后 STATUS（ERR 应为 1）")
        rejected += 1
        if k % 4 == 0:
            # ERR 粘滞：之后的合法设置不清除它；写 STATUS bit0 不清 ERR；写 0 不清
            g2 = rand_fields(rng)
            await bus.write(m.R_SET_TIME, m.pack(g2))
            await expect(bus, m.R_TIME, m.pack_time(g2), f"非法设置 {why} 之后的合法设置")
            await expect(bus, m.R_STATUS, st(err=1, mode=mode), "合法设置不应清除 ERR（spec：只有写 STATUS bit1=1 清除）")
            await bus.write(m.R_STATUS, 0x0)
            await bus.write(m.R_STATUS, 0x1)
            await expect(bus, m.R_STATUS, st(err=1, mode=mode), "STATUS 写 0、写 bit0 后 ERR 应仍为 1")
        await bus.write(m.R_STATUS, 0x2)
        await expect(bus, m.R_STATUS, st(mode=mode), f"STATUS 写 bit1=1 后 ERR 应清 0（{why}）")
    await bus.write(m.R_CTRL, 0)

    # ---- CTRL 只有 bit0；STATUS.MODE 镜像；未映射索引的写忽略且不置 ERR
    await bus.write(m.R_CTRL, 0xFFFF_FFFF_FFFF_FFFE)
    await expect(bus, m.R_CTRL, 0, "CTRL 写 bit0=0、其余位 1 后")
    await bus.write(m.R_CTRL, 0xFFFF_FFFF_FFFF_FFFF)
    await expect(bus, m.R_CTRL, 1, "CTRL 写全 1 后（其余位读 0）")
    await expect(bus, m.R_STATUS, st(mode=1), "测试模式下 STATUS.MODE")
    t0 = rand_fields(rng)
    await bus.write(m.R_SET_TIME, m.pack(t0))
    for a in (8, 0x1234, 0x3FFFF):
        await bus.write(a, 0xFFFF_FFFF_FFFF_FFFF)
    await expect(bus, m.R_TIME, m.pack_time(t0), "写未映射索引后时间不变")
    await expect(bus, m.R_STATUS, st(mode=1), "写未映射索引不置 ERR")

    # ---- 复位：先改掉全部状态（时间、闹钟、模式、ERR、闹钟标志、ADV_CYCLES），复位期间发读不应答，复位后全部回到复位值
    st0 = (2050, 6, 15, 12, 0, 0)
    await bus.writes([(m.R_SET_TIME, m.pack(st0)), (m.R_ALARM, m.pack((2050, 6, 15, 12, 0, 5))),
                      (m.R_ADV_N, 10)])
    _, _, got = await bus.read_raw(m.R_TIME)
    assert got == m.pack_time(m.advance(st0, 10)), f"复位前的推进：读 TIME 得 {m.fmt(got)}"
    await bus.write(m.R_SET_TIME, m.pack((2023, 2, 29, 0, 0, 0)))       # 非法 → ERR
    await expect(bus, m.R_STATUS, st(alarm=1, err=1, mode=1), "复位前 STATUS（闹钟标志、ERR、测试模式都为 1）")
    await bus.reset(cycles=6, reads_during=(m.R_TIME, m.R_STATUS, m.R_ID))
    await expect(bus, m.R_TIME, m.pack_time(m.RESET_TIME), "第二次复位后 TIME")
    await expect(bus, m.R_STATUS, st(), "第二次复位后 STATUS")
    await expect(bus, m.R_ALARM, m.pack_alarm(m.RESET_ALARM), "第二次复位后 ALARM")
    await expect(bus, m.R_CTRL, 0, "第二次复位后 CTRL")
    await expect(bus, m.R_ADV_CYCLES, 0, "第二次复位后 ADV_CYCLES")
    await expect(bus, m.R_ID, m.ID_VALUE, "第二次复位后 ID")
    # 复位后仍可设置
    t1 = rand_fields(rng)
    await bus.write(m.R_SET_TIME, m.pack(t1))
    await expect(bus, m.R_TIME, m.pack_time(t1), "复位后合法设置")

    METRICS["legal_sets"] = checked
    METRICS["illegal_sets_rejected"] = rejected
    METRICS["fixed_latency_reads"] = bus.fixed_reads     # 每次都断言了延迟恰好 1 拍


# ===================================================================== ADVANCE
async def adv_case(bus: Bus, start, n: int, alarm, ctx: str, upper: int = 0):
    """测试模式下：清标志、设起点、设闹钟、写 N（连续写，间隔 0），紧接着读 TIME（应等推进结束），
    再读 STATUS、ADV_CYCLES。返回 (L, 读等待拍数)。"""
    want = m.pack_time(m.advance(start, n))
    hit = m.alarm_hit(start, alarm, n)
    es = await bus.writes([(m.R_STATUS, 0x3), (m.R_SET_TIME, m.pack(start)), (m.R_ALARM, m.pack(alarm)),
                           (m.R_ADV_N, (upper << 32) | n)])
    e = es[-1]
    er, a, got = await bus.read_raw(m.R_TIME)
    desc = f"{ctx}: 起点 {m.fmt(m.pack_time(start))} + N={n}（ADV_N 沿 {e}）"
    assert got == want, f"{desc} 读 TIME 得 {m.fmt(got)}，应为 {m.fmt(want)}"
    assert a - er <= L_MAX, f"{desc}: 推进期间的 TIME 读（沿 {er} 采样）在 {a - er} 拍后才应答，应 ≤ {L_MAX}"
    await expect(bus, m.R_STATUS, st(alarm=hit, mode=1),
                 f"{desc}，闹钟 {m.fmt(m.pack_alarm(alarm))}（模型：{'命中' if hit else '不命中'}）推进结束后 STATUS")
    L = await bus.read(m.R_ADV_CYCLES)
    assert 1 <= L <= L_MAX, f"{desc}: ADV_CYCLES={L}，spec 第 7 节要求 1 ≤ L ≤ {L_MAX}"
    assert a >= e + L + 1, (f"{desc}: TIME 读在沿 {a} 应答，早于推进结束（D = 沿 {e}+ADV_CYCLES {L} = {e + L}）"
                            f"：推进期间的读必须等推进结束（应答沿 ≥ D+1）")
    return L, a - er


@cocotb.test()
async def test_advance(dut):
    """ADVANCE：任意 N 的推进结果与模型一致；L ≤ 1,000；推进期间读 TIME 等待、读 STATUS 1 拍且 BUSY=1；
    推进期间写被丢弃并置 ERR（含沿 D）；正常模式写 ADV_N 被忽略并置 ERR；连续两拍写都生效。"""
    rng = random.Random(0xAD7)
    bus = Bus(dut)
    await bus.start()
    C, NM = m.C, m.N_MAX
    Ls, waits = [], []

    # ---- 正常模式写 ADV_N：忽略、时间不变、ERR=1、不进入忙（复位后即正常模式）
    t0 = (2031, 7, 4, 10, 20, 30)
    await bus.writes([(m.R_SET_TIME, m.pack(t0)), (m.R_STATUS, 0x3)])
    e = await bus.write(m.R_ADV_N, 12345)
    await expect(bus, m.R_STATUS, st(err=1), f"正常模式写 ADV_N（沿 {e}）后下一拍 STATUS（ERR=1、BUSY=0、MODE=0）")
    await expect(bus, m.R_TIME, m.pack_time(t0), "正常模式写 ADV_N 后 TIME 不变")
    await expect(bus, m.R_ADV_CYCLES, 0, "正常模式写 ADV_N 不应推进（ADV_CYCLES 仍为复位值 0）")
    await bus.idle(1500)
    await expect(bus, m.R_TIME, m.pack_time(t0), "正常模式写 ADV_N 1,500 拍后 TIME 仍不变")

    # ---- 连续两拍写（间隔 0）：从正常模式、ERR=1 起，一口气 CTRL=1、STATUS=3、SET_TIME、ALARM、ADV_N，下一拍读 TIME
    s1, a1 = (2024, 2, 28, 23, 59, 50), (2024, 2, 29, 0, 0, 0)
    es = await bus.writes([(m.R_CTRL, 1), (m.R_STATUS, 3), (m.R_SET_TIME, m.pack(s1)), (m.R_ALARM, m.pack(a1)),
                           (m.R_ADV_N, 15)])
    er, a, got = await bus.read_raw(m.R_TIME)
    assert got == m.pack_time(m.advance(s1, 15)), (f"连续写 CTRL/STATUS/SET_TIME/ALARM/ADV_N（沿 {es[0]}..{es[-1]}，"
                                                   f"间隔 0）后读 TIME 得 {m.fmt(got)}，应为 {m.fmt(m.pack_time(m.advance(s1, 15)))}")
    await expect(bus, m.R_STATUS, st(alarm=1, mode=1), "连续写后 STATUS（ERR 已清、闹钟命中、测试模式）")

    # ---- 推进结果：边界 + 随机 + 链式
    cases = []
    last = (2099, 12, 31, 23, 59, 59)
    for n in (0, 1, 2, 59, 60, 3599, 3600, 86399, 86400, 86401, 31536000, 31622400, 2**31 - 1, 2**31,
              C - 1, C, C + 1, NM - 1, NM):
        cases.append((last, n, "2099 年底起"))
        cases.append((m.RESET_TIME, n, "2000-01-01 起"))
    for f in month_ends():
        cases.append((f, 1, "月底/年底 +1"))
        cases.append((f, 86400, "月底/年底 +1 天"))
    for y in (2000, 2004, 2023, 2024, 2096, 2099):
        cases.append(((y, 2, 28, 23, 59, 59), 1, "2 月 28 日 +1"))
        cases.append(((y, 2, 28, 12, 0, 0), 86400, "2 月 28 日 +1 天"))
        cases.append(((y, 1, 1, 0, 0, 0), 365 * 86400, "+365 天"))
        cases.append(((y, 3, 1, 0, 0, 0), 365 * 86400, "3 月起 +365 天"))
        cases.append(((y, 2, 29 if m.is_leap(y) else 28, 23, 59, 59), C, "N=C"))
    for _ in range(260):
        k = rng.random()
        n = (rng.randrange(NM + 1) if k < 0.4 else rng.randrange(C, NM + 1) if k < 0.5
             else rng.randrange(1 << rng.randrange(1, 32)))
        st0 = rand_fields(rng) if rng.random() < 0.8 else m.from_sec(C - 1 - rng.randrange(100000))
        cases.append((st0, n, "随机"))
    for i, (s, n, why) in enumerate(cases):
        al = m.advance(s, rng.randrange(1, max(2, min(n, C - 1) + 1))) if rng.random() < 0.4 else rand_fields(rng)
        L, w = await adv_case(bus, s, n, al, f"推进 #{i} {why}", upper=rng.randrange(1 << 32) if i % 3 == 0 else 0)
        Ls.append(L)
        waits.append(w)

    # 链式推进（不重设起点，回绕多次）
    cur = rand_fields(rng)
    await bus.writes([(m.R_SET_TIME, m.pack(cur)), (m.R_STATUS, 3)])
    for j in range(12):
        n = NM if j % 3 == 0 else rng.randrange(NM + 1)
        e = await bus.write(m.R_ADV_N, n)
        er, a, got = await bus.read_raw(m.R_TIME)
        nxt = m.advance(cur, n)
        assert got == m.pack_time(nxt), (f"链式推进 #{j}: {m.fmt(m.pack_time(cur))} + N={n}（沿 {e}）读得 {m.fmt(got)}，"
                                         f"应为 {m.fmt(m.pack_time(nxt))}")
        assert a - er <= L_MAX, f"链式推进 #{j}: TIME 读 {a - er} 拍后应答，应 ≤ {L_MAX}"
        cur = nxt

    # ---- 用 STATUS 轮询量 L：写后下一拍读 STATUS 立即应答（1 拍）且 BUSY=1；BUSY 回 0 的沿与 ADV_CYCLES 一致
    poll_cases = [(last, 0), (last, 1), (m.RESET_TIME, NM), (last, NM), ((2024, 2, 29, 0, 0, 0), C),
                  ((2050, 1, 1, 0, 0, 0), C - 1)] + [(rand_fields(rng), rng.randrange(NM + 1)) for _ in range(30)]
    polled = 0
    for i, (s, n) in enumerate(poll_cases):
        await bus.writes([(m.R_STATUS, 3), (m.R_SET_TIME, m.pack(s)), (m.R_ALARM, m.pack(rand_fields(rng)))])
        e = await bus.write(m.R_ADV_N, n)
        if i % 2:
            await bus.idle(1)         # 另一种奇偶：从 E+2 起轮询
        first = True
        r_prev = None
        while True:
            r = bus.slot()
            v = await bus.read(m.R_STATUS)    # bus.read 断言延迟恰好 1 拍（不等待）
            if first and i % 2 == 0:
                assert v & m.ST_BUSY, (f"轮询 #{i}: ADV_N 在沿 {e} 写入，沿 {r} 读 STATUS 得 {st_str(v)}，"
                                       f"应 BUSY=1（spec 第 5、7 节：BUSY 从沿 E 之后为 1）")
            first = False
            if not v & m.ST_BUSY:
                break
            assert v & m.ST_MODE, f"轮询 #{i}: 推进中 STATUS {st_str(v)} 的 MODE 应为 1"
            r_prev = r
            assert r - e <= L_MAX + 2, f"轮询 #{i}: 沿 {r} 读到 BUSY 仍为 1，距 ADV_N 写入（沿 {e}）已 {r - e} 拍，超过 {L_MAX}"
        L = await bus.read(m.R_ADV_CYCLES)
        D = e + L
        lo = (r_prev + 0) if r_prev is not None else e + 1
        # 读在沿 x 采样到 BUSY=1 ⇒ D ≥ x；读在沿 r 采样到 BUSY=0 ⇒ D ≤ r-1
        assert (r_prev is None or D >= r_prev) and D <= r - 1, (
            f"轮询 #{i}: ADV_CYCLES={L} 给出推进结束沿 D={D}，但 STATUS 轮询看到 BUSY 在沿 {lo} 仍为 1、在沿 {r} 为 0")
        assert L <= L_MAX, f"轮询 #{i}: L={L} > {L_MAX}"
        # 推进结束后读 TIME 不再等待（1 拍）且为结果
        await expect(bus, m.R_TIME, m.pack_time(m.advance(s, n)), f"轮询 #{i}: BUSY=0 之后读 TIME（N={n}）")
        Ls.append(L)
        polled += 1

    # ---- 推进期间读其他索引也要等待，值为推进结束后的值
    s, n = (2077, 12, 31, 23, 59, 30), NM
    for addr, want_fn in ((m.R_ID, lambda: m.ID_VALUE), (0x3FFFF, lambda: 0), (m.R_CTRL, lambda: 1),
                          (m.R_ALARM, lambda: m.pack_alarm((2001, 1, 1, 0, 0, 0)))):
        es = await bus.writes([(m.R_STATUS, 3), (m.R_SET_TIME, m.pack(s)), (m.R_ALARM, m.pack((2001, 1, 1, 0, 0, 0))),
                               (m.R_ADV_N, n)])
        e = es[-1]
        er, a, got = await bus.read_raw(addr)
        L = await bus.read(m.R_ADV_CYCLES)
        assert got == want_fn(), f"推进期间读 {NAMES.get(addr, hex(addr))}（沿 {er}）得 {got:#x}，应为 {want_fn():#x}"
        if L >= 2:
            assert a >= e + L + 1, (f"推进期间读 {NAMES.get(addr, hex(addr))}（沿 {er} 采样）在沿 {a} 应答，"
                                    f"推进在沿 {e + L} 才结束：应等推进结束（应答沿 ≥ {e + L + 1}）")
        assert a - er <= L_MAX, f"推进期间读 {NAMES.get(addr, hex(addr))} 等了 {a - er} 拍，应 ≤ {L_MAX}"
        await expect(bus, m.R_TIME, m.pack_time(m.advance(s, n)), "推进期间读其他索引后 TIME")

    # ---- 推进期间的写：先空跑一次量 L0（同起点、同 N），再在 E+1 … D 之间写
    async def dry(s, n, al):
        await bus.writes([(m.R_STATUS, 3), (m.R_SET_TIME, m.pack(s)), (m.R_ALARM, m.pack(al))])
        await bus.write(m.R_ADV_N, n)
        await bus.read_raw(m.R_TIME)
        return await bus.read(m.R_ADV_CYCLES)

    cand = [((2099, 12, 31, 23, 59, 59), NM), ((2000, 1, 1, 0, 0, 0), NM), ((2063, 5, 17, 3, 4, 5), 2**31 + 12345),
            ((2024, 2, 29, 0, 0, 0), C - 1)]
    best = None
    for s, n in cand:
        al = (2001, 1, 1, 0, 0, 0)
        L0 = await dry(s, n, al)
        if best is None or L0 > best[2]:
            best = (s, n, L0, al)
    s, n, L0, al = best
    METRICS["write_drop_case_l"] = L0
    res = m.pack_time(m.advance(s, n))
    hit = m.alarm_hit(s, al, n)          # 这次推进是否经过闹钟（N ≥ C 时必中）
    other_t, other_a = (2011, 11, 11, 11, 11, 11), (2012, 12, 12, 12, 12, 12)
    drops = [(m.R_SET_TIME, m.pack(other_t), "SET_TIME"), (m.R_ALARM, m.pack(other_a), "ALARM"),
             (m.R_CTRL, 0, "CTRL=0"), (m.R_ADV_N, 7, "ADV_N")]
    dropped = 0
    for idx, (addr, val, name) in enumerate(drops):
        for where in ("E+1", "D"):
            if where == "D" and L0 < 1:
                continue
            await bus.writes([(m.R_STATUS, 3), (m.R_SET_TIME, m.pack(s)), (m.R_ALARM, m.pack(al))])
            e = await bus.write(m.R_ADV_N, n)
            at = e + 1 if where == "E+1" else e + L0
            await bus.write(addr, val, at=at)
            er, a, got = await bus.read_raw(m.R_TIME)
            ctx = f"推进期间（ADV_N 沿 {e}，L0={L0}，D={e + L0}）在沿 {at}（{where}）写 {name}"
            assert got == res, f"{ctx}：应被丢弃，读 TIME 得 {m.fmt(got)}，应为推进结果 {m.fmt(res)}"
            v = await bus.read(m.R_STATUS)
            assert v & m.ST_ERR, f"{ctx}：应置 ERR，STATUS 读得 {st_str(v)}"
            assert v & m.ST_MODE, f"{ctx}：CTRL 写应被丢弃，模式仍为测试模式，STATUS 读得 {st_str(v)}"
            await expect(bus, m.R_ALARM, m.pack_alarm(al), f"{ctx}：闹钟应不变")
            await expect(bus, m.R_CTRL, 1, f"{ctx}：CTRL 应不变")
            L = await bus.read(m.R_ADV_CYCLES)
            assert L == L0, f"{ctx}：ADV_CYCLES={L}，同起点同 N 的空跑为 {L0}（被丢弃的 ADV_N 不应再开始推进）"
            await bus.idle(1100)
            await expect(bus, m.R_TIME, res, f"{ctx}：1,100 拍后时间仍为推进结果（丢弃的 ADV_N 没有再推进）")
            dropped += 1
    # 沿 D+1 的写照常生效、不置 ERR
    for addr, val, name, chk in ((m.R_SET_TIME, m.pack(other_t), "SET_TIME", (m.R_TIME, m.pack_time(other_t))),
                                 (m.R_ALARM, m.pack(other_a), "ALARM", (m.R_ALARM, m.pack_alarm(other_a)))):
        await bus.writes([(m.R_STATUS, 3), (m.R_SET_TIME, m.pack(s)), (m.R_ALARM, m.pack(al))])
        e = await bus.write(m.R_ADV_N, n)
        await bus.write(addr, val, at=e + L0 + 1)
        ctx = f"推进（ADV_N 沿 {e}，D={e + L0}）结束后的沿 {e + L0 + 1} 写 {name}"
        await expect(bus, chk[0], chk[1], f"{ctx}：应生效")
        await expect(bus, m.R_STATUS, st(alarm=hit, mode=1),
                     f"{ctx}：不置 ERR（闹钟标志按模型 {'命中' if hit else '不命中'}）")
    # CTRL=0 在 D+1 生效
    await bus.writes([(m.R_STATUS, 3), (m.R_SET_TIME, m.pack(s)), (m.R_ALARM, m.pack(al))])
    e = await bus.write(m.R_ADV_N, n)
    await bus.write(m.R_CTRL, 0, at=e + L0 + 1)
    await expect(bus, m.R_STATUS, st(alarm=hit), f"推进结束后的沿 {e + L0 + 1} 写 CTRL=0：应回正常模式、不置 ERR"
                                                 f"（闹钟标志按模型 {'命中' if hit else '不命中'}）")
    await bus.write(m.R_CTRL, 1)
    # 推进期间写 STATUS（W1C）照常生效：E+1 写 SET_TIME（丢弃、置 ERR），E+2 写 STATUS=2 清 ERR
    if L0 >= 2:
        await bus.writes([(m.R_STATUS, 3), (m.R_SET_TIME, m.pack(s)), (m.R_ALARM, m.pack(al))])
        e = await bus.write(m.R_ADV_N, n)
        await bus.writes([(m.R_SET_TIME, m.pack(other_t)), (m.R_STATUS, 0x2)])
        await bus.read_raw(m.R_TIME)
        await expect(bus, m.R_STATUS, st(alarm=hit, mode=1), f"推进期间沿 {e + 1} 写 SET_TIME（置 ERR）、沿 {e + 2} 写 STATUS=2："
                                                 f"W1C 在忙期间照常生效，ERR 应为 0")
        await expect(bus, m.R_TIME, res, "推进期间被丢弃的 SET_TIME 不改时间")

    METRICS["advance_cases"] = len(cases) + 12 + polled
    METRICS["adv_cycles_max"] = max(Ls)
    METRICS["adv_cycles_min"] = min(Ls)
    METRICS["busy_read_wait_max_cycles"] = max(waits)
    METRICS["dropped_writes_checked"] = dropped
    dut._log.info(f"ADV_CYCLES min {min(Ls)} max {max(Ls)}; TIME 读最长等待 {max(waits)} 拍")
