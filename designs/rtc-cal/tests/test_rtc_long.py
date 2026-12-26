"""rtc_cal：ALARM 和 NORMAL 的测试（顶层 rtc_cal，默认 TICKS_PER_SEC = 100,000,000，只经寄存器总线）。

长运行：空闲拍用一个 Timer 跳过（tests/rtc_bus.py），每拍没有 Python 工作。
请用 simulate 的 waves="none"、coverage=false 运行本模块（约 5 亿拍）。

走秒沿的定位（spec 第 2、5、6 节）。读在沿 R 被采样，读到的是沿 R-1 之后的值；总线上一次读要占两拍，
不能在相邻两沿各发一次读，所以每个秒沿从两边夹住：
- 上界：在沿 X+1 读 TIME 读到 T+1  ⇒ 走秒沿 ≤ X。
- 下界（第 1、2 秒）：旧闹钟 = T+1，在沿 X-1 写 ALARM=Z（不会到达）。走秒若在沿 ≤ X-1，就和旧闹钟 T+1
  比较而置标志（沿 X-1 本身按 spec 第 5 节“同沿和旧闹钟比较”）；读到标志为 0 ⇒ 走秒沿 ≥ X。
- 下界（切回正常模式后的第一秒）：闹钟 = U+1，在沿 X 写 STATUS=1（清标志）。走秒若在沿 < X，标志先置后被清；
  在沿 X 则置位优先（spec 第 4、5 节）；读到标志为 1 且沿 X+1 读到 U+1 ⇒ 走秒沿 = X。
"""
from __future__ import annotations

import random

import cocotb

import rtc_model as m
from rtc_bus import Bus
from rtc_tb import st, st_str, expect, rand_fields

TOP = "rtc_cal"
METRICS = {}
P = 100_000_000                  # 顶层默认 TICKS_PER_SEC

assert m.selftest() > 0


# ===================================================================== ALARM
async def adv(bus: Bus, start, n, alarm, ctx, clear=True):
    items = ([(m.R_STATUS, 0x1)] if clear else []) + [(m.R_SET_TIME, m.pack(start)), (m.R_ALARM, m.pack(alarm)),
                                                      (m.R_ADV_N, n)]
    es = await bus.writes(items)
    _, _, got = await bus.read_raw(m.R_TIME)
    want = m.pack_time(m.advance(start, n))
    assert got == want, f"{ctx}: 起点 {m.fmt(m.pack_time(start))} + N={n} 读 TIME 得 {m.fmt(got)}，应为 {m.fmt(want)}"
    return es[-1]


@cocotb.test()
async def test_alarm(dut):
    """ALARM：闹钟设置与读回、非法闹钟被拒；推进经过/停在闹钟上置标志，未到/d=0 不置；N≥C 必中；回绕；
    标志保持到写 1 清除、同沿置位优先、可再次触发；设置时间/闹钟不置标志；默认参数下正常走秒到点置标志（等满 1 秒）。"""
    rng = random.Random(0xA1A)
    bus = Bus(dut)
    await bus.start()
    hits = misses = 0

    # ---- 闹钟寄存器：读回（星期位读 0），非法闹钟被拒（原闹钟不变、ERR=1），不置标志
    await expect(bus, m.R_ALARM, m.pack_alarm(m.RESET_ALARM), "复位后 ALARM")
    for _ in range(40):
        f = rand_fields(rng)
        await bus.write(m.R_ALARM, m.pack(f, rng.randrange(8), rng.randrange(32)))
        await expect(bus, m.R_ALARM, m.pack_alarm(f), "合法 ALARM 写后读回（星期位、[63:59] 读 0）")
    good = (2042, 8, 9, 10, 11, 12)
    await bus.writes([(m.R_ALARM, m.pack(good)), (m.R_STATUS, 3)])
    for bad in ((2100, 1, 1, 0, 0, 0), (2023, 2, 29, 0, 0, 0), (2024, 1, 1, 25, 0, 0), (2024, 1, 1, 0, 0, 60),
                (2024, 13, 1, 0, 0, 0), (2024, 4, 31, 0, 0, 0), (2024, 1, 0, 0, 0, 0), (1999, 12, 31, 23, 59, 59)):
        await bus.write(m.R_ALARM, m.pack(bad))
        await expect(bus, m.R_ALARM, m.pack_alarm(good), f"非法 ALARM {bad} 应被拒，原闹钟不变")
        await expect(bus, m.R_STATUS, st(err=1), f"非法 ALARM {bad} 后 ERR 应为 1")
        await bus.write(m.R_STATUS, 2)

    # ---- 设置时间/闹钟本身不置标志（正常模式和测试模式）
    for mode in (0, 1):
        await bus.write(m.R_CTRL, mode)
        f = rand_fields(rng)
        await bus.writes([(m.R_STATUS, 3), (m.R_ALARM, m.pack(f)), (m.R_SET_TIME, m.pack(f))])
        await expect(bus, m.R_STATUS, st(mode=mode), f"模式 {mode}: 设置时间等于闹钟 {f} 后不应置标志")
        g = rand_fields(rng)
        await bus.writes([(m.R_SET_TIME, m.pack(g)), (m.R_ALARM, m.pack(g))])
        await expect(bus, m.R_STATUS, st(mode=mode), f"模式 {mode}: 设置闹钟等于当前时间 {g} 后不应置标志")
    # 此时测试模式

    # ---- 推进与闹钟
    C, NM = m.C, m.N_MAX
    s = (2030, 5, 31, 23, 59, 50)
    directed = [
        (s, 20, m.advance(s, 10), "经过闹钟（d<N）"),
        (s, 20, m.advance(s, 20), "停在闹钟上（d=N）"),
        (s, 20, m.advance(s, 21), "差 1 秒未到（d=N+1）"),
        (s, 20, m.advance(s, 1), "第 1 秒即闹钟（d=1）"),
        (s, 20, s, "闹钟等于起点（d=0，N<C）"),
        (s, C - 1, s, "闹钟等于起点，N=C-1"),
        (s, C, s, "闹钟等于起点，N=C（走满一周期）"),
        (s, NM, m.advance(s, -1), "N=N_MAX ≥ C，必中"),
        (s, 0, s, "N=0，闹钟等于起点"),
        (s, 0, m.advance(s, 1), "N=0，闹钟在下一秒"),
        ((2099, 12, 31, 23, 59, 59), 1, (2000, 1, 1, 0, 0, 0), "回绕的那一秒"),
        ((2099, 12, 31, 23, 59, 50), 15, (2000, 1, 1, 0, 0, 5), "跨回绕经过闹钟"),
        ((2099, 12, 31, 23, 59, 50), 14, (2000, 1, 1, 0, 0, 5), "跨回绕差 1 秒"),
        ((2000, 1, 1, 0, 0, 5), C - 5, (2099, 12, 31, 23, 59, 59), "近一周期，停在 2099 年底"),
        ((2024, 2, 28, 23, 59, 59), 86400, (2024, 2, 29, 12, 0, 0), "闰日中经过"),
        ((2023, 2, 28, 23, 59, 59), 86400, (2023, 3, 1, 12, 0, 0), "平年 3 月 1 日经过"),
    ]
    for i in range(80):
        st0 = rand_fields(rng)
        n = rng.choice([rng.randrange(1, 1000), rng.randrange(NM + 1), rng.randrange(1, 10**7)])
        k = rng.random()
        if k < 0.35:
            al = m.advance(st0, rng.randrange(1, min(n, C - 1) + 1))
        elif k < 0.55:
            al = m.advance(st0, min(n, C - 1))
        elif k < 0.75:
            al = m.advance(st0, n + 1) if n + 1 < C else st0
        else:
            al = rand_fields(rng)
        directed.append((st0, n, al, f"随机 #{i}"))
    for st0, n, al, why in directed:
        hit = m.alarm_hit(st0, al, n)
        await adv(bus, st0, n, al, why)
        await expect(bus, m.R_STATUS, st(alarm=hit, mode=1),
                     f"{why}: 起点 {m.fmt(m.pack_time(st0))} N={n} 闹钟 {m.fmt(m.pack_alarm(al))}（模型：{'命中' if hit else '不命中'}）")
        hits += hit
        misses += not hit

    # ---- 标志保持，直到写 1 清除
    await adv(bus, s, 20, m.advance(s, 5), "保持-置位")
    await expect(bus, m.R_STATUS, st(alarm=1, mode=1), "保持：推进经过闹钟后")
    await bus.writes([(m.R_ADV_N, 3)])
    await bus.read_raw(m.R_TIME)
    await expect(bus, m.R_STATUS, st(alarm=1, mode=1), "保持：再推进（不经过闹钟）后标志应仍为 1")
    await bus.writes([(m.R_SET_TIME, m.pack(rand_fields(rng))), (m.R_ALARM, m.pack(rand_fields(rng))),
                      (m.R_STATUS, 0x2), (m.R_STATUS, 0x0)])
    await bus.idle(3000)
    await expect(bus, m.R_STATUS, st(alarm=1, mode=1), "保持：设置时间、设置闹钟、写 STATUS bit1 / 0、3,000 拍后标志应仍为 1")
    await bus.write(m.R_STATUS, 0x1)
    await expect(bus, m.R_STATUS, st(mode=1), "写 STATUS bit0=1 后标志应清 0")

    # ---- 再次触发（合同 assumptions 的例子）
    a10, z = (2000, 1, 1, 0, 0, 10), (2000, 1, 1, 0, 0, 0)
    await adv(bus, z, 10, a10, "再触发-第一次")
    await expect(bus, m.R_STATUS, st(alarm=1, mode=1), "闹钟 00:00:10、起点 00:00:00、N=10：应置标志")
    await bus.write(m.R_STATUS, 1)
    await expect(bus, m.R_STATUS, st(mode=1), "清除后")
    await bus.writes([(m.R_SET_TIME, m.pack(z)), (m.R_ADV_N, 10)])     # 不重写闹钟
    await bus.read_raw(m.R_TIME)
    await expect(bus, m.R_STATUS, st(alarm=1, mode=1), "清除后把时间设回 00:00:00 再走 N=10（不重写闹钟）：应再次置标志")

    # ---- 同沿：推进结束的沿 D 置标志，同沿写 STATUS=1 清除 → 置位优先
    s2, n2 = (2088, 8, 8, 8, 8, 0), 100
    a2 = m.advance(s2, 50)
    await adv(bus, s2, n2, a2, "同沿-空跑")
    L0 = await bus.read(m.R_ADV_CYCLES)
    await bus.writes([(m.R_STATUS, 1), (m.R_SET_TIME, m.pack(s2)), (m.R_ALARM, m.pack(a2))])
    e = await bus.write(m.R_ADV_N, n2)
    await bus.write(m.R_STATUS, 0x1, at=e + L0)
    await bus.read_raw(m.R_TIME)
    await expect(bus, m.R_STATUS, st(alarm=1, mode=1),
                 f"推进（ADV_N 沿 {e}，L={L0}）在沿 D={e + L0} 置标志，同沿写 STATUS=1：置位优先，标志应为 1")
    await bus.write(m.R_STATUS, 0x1, at=None)
    await expect(bus, m.R_STATUS, st(mode=1), "之后写 STATUS=1 清除")

    # ---- 正常走秒到点置标志（默认 TICKS_PER_SEC，等满 1 秒）
    T = (2024, 2, 28, 23, 59, 59)
    A = m.advance(T, 1)                  # 2024-02-29 00:00:00
    await bus.writes([(m.R_CTRL, 0), (m.R_STATUS, 3), (m.R_ALARM, m.pack(A))])
    es = await bus.write(m.R_SET_TIME, m.pack(T))
    await expect(bus, m.R_STATUS, st(), "正常模式设置时间（闹钟 = 下一秒）后：不置标志")
    await expect(bus, m.R_STATUS, st(), f"沿 {es + P}（走秒沿，读到沿 {es + P - 1} 之后的值）：标志应还为 0",
                 at=es + P)
    await expect(bus, m.R_TIME, m.pack_time(A), f"沿 {es + P + 2} 读 TIME：应已走到闹钟时间", at=es + P + 2)
    await expect(bus, m.R_STATUS, st(alarm=1), "正常走秒到闹钟时间那一秒：标志应为 1")
    await bus.idle(50_000_000)
    await expect(bus, m.R_STATUS, st(alarm=1), "正常模式下标志保持（半秒后）")
    await expect(bus, m.R_TIME, m.pack_time(A), "半秒后时间未变")
    await bus.write(m.R_STATUS, 1)
    await expect(bus, m.R_STATUS, st(), "正常模式下写 1 清除")

    METRICS["alarm_cases_hit"] = hits
    METRICS["alarm_cases_miss"] = misses


# ===================================================================== NORMAL
@cocotb.test()
async def test_normal(dut):
    """NORMAL：默认参数下设置时间后第 1、2 秒各正好 100,000,000 拍（沿号精确定位）；其他写不改变节拍；
    测试模式下暂停（跨过原本的走秒沿）；切回正常模式后第一秒完整（100,000,000 拍）。"""
    bus = Bus(dut)
    await bus.start()
    T = (2099, 12, 31, 23, 59, 58)
    T1, T2 = m.advance(T, 1), m.advance(T, 2)        # 23:59:59，2000-01-01 00:00:00（正常走秒回绕）
    Z = (2050, 1, 1, 0, 0, 0)                         # 不会到达的闹钟

    # ---- 第 1、2 秒
    await bus.writes([(m.R_CTRL, 0), (m.R_STATUS, 3), (m.R_ALARM, m.pack(T1))])
    es = await bus.write(m.R_SET_TIME, m.pack(T))
    await expect(bus, m.R_TIME, m.pack_time(T), "设置时间后")
    # 不改变节拍的写（spec 第 6 节）：ALARM、STATUS、非法 SET_TIME、正常模式下 CTRL=0、正常模式下 ADV_N
    await bus.writes([(m.R_ALARM, m.pack(T1)), (m.R_STATUS, 3), (m.R_SET_TIME, m.pack((2023, 2, 29, 0, 0, 0))),
                      (m.R_CTRL, 0), (m.R_ADV_N, 5)], at=es + 1000)
    await expect(bus, m.R_STATUS, st(err=1), "非法 SET_TIME 与正常模式 ADV_N 后 ERR=1")
    await expect(bus, m.R_TIME, m.pack_time(T), "非法 SET_TIME、正常模式 ADV_N 后时间不变")
    await bus.write(m.R_STATUS, 2)
    await bus.writes([(m.R_ALARM, m.pack(T1))], at=es + 37_000_000)
    await expect(bus, m.R_STATUS, st(), "第 1 秒中途 STATUS")

    async def second(n: int, Tprev, Tnext):
        X = es + n * P
        await expect(bus, m.R_TIME, m.pack_time(Tprev), f"第 {n} 秒：沿 {X - 3}（走秒沿前 3 拍）TIME", at=X - 3)
        await bus.write(m.R_ALARM, m.pack(Z), at=X - 1)
        got = await bus.read(m.R_TIME, at=X + 1)
        assert got == m.pack_time(Tnext), (f"第 {n} 秒：沿 {X + 1} 读 TIME（沿 {X} 之后的值）得 {m.fmt(got)}，应为 "
                                           f"{m.fmt(m.pack_time(Tnext))}：第 {n} 次走秒应在沿 SET_TIME({es})+{n}*{P}={X}，"
                                           f"读得旧值说明走秒晚于沿 {X}（这一秒多于 {P} 拍）")
        v = await bus.read(m.R_STATUS, at=X + 3)
        assert v == st(), (f"第 {n} 秒：旧闹钟 = {m.fmt(m.pack_alarm(Tnext))}，沿 {X - 1} 改写为 2050 年；STATUS 读得 "
                           f"{st_str(v)}，应为 0：闹钟标志为 1 说明走到 {m.fmt(m.pack_alarm(Tnext))} 的走秒在沿 ≤ {X - 1}"
                           f"（这一秒少于 {P} 拍）")

    await second(1, T, T1)
    await bus.write(m.R_ALARM, m.pack(T2), at=es + P + 10)
    await second(2, T1, T2)
    METRICS["second1_cycles"] = P
    METRICS["second2_cycles"] = P

    # ---- 测试模式暂停：在第 3 秒内进入测试模式，再在测试模式下设一次时间，跨过两个原本会走秒的沿
    ep = await bus.write(m.R_CTRL, 1, at=es + 2 * P + 10)
    U = (2024, 2, 29, 23, 59, 59)
    eu = await bus.write(m.R_SET_TIME, m.pack(U), at=ep + 10)
    await expect(bus, m.R_STATUS, st(mode=1), "进入测试模式后")
    await expect(bus, m.R_TIME, m.pack_time(U), f"沿 {es + 3 * P + 5}（原本第 3 次走秒沿 {es + 3 * P} 之后）：测试模式下不走秒",
                 at=es + 3 * P + 5)
    await expect(bus, m.R_TIME, m.pack_time(U), f"沿 {eu + P + 1000}（测试模式下 SET_TIME 后 1 秒多）：测试模式下不走秒",
                 at=eu + P + 1000)

    # ---- 切回正常模式后的第一秒
    U1 = m.advance(U, 1)                              # 2024-03-01 00:00:00
    await bus.writes([(m.R_STATUS, 3), (m.R_ALARM, m.pack(U1))])
    em = await bus.write(m.R_CTRL, 0)
    await expect(bus, m.R_STATUS, st(), "切回正常模式后")
    X = em + P
    await expect(bus, m.R_TIME, m.pack_time(U), f"切回后：沿 {X - 2} TIME 仍为原值", at=X - 2)
    await bus.write(m.R_STATUS, 0x1, at=X)
    got = await bus.read(m.R_TIME)
    assert got == m.pack_time(U1), (f"切回正常模式（CTRL=0 在沿 {em}）后：沿 {X + 1} 读 TIME 得 {m.fmt(got)}，应为 "
                                    f"{m.fmt(m.pack_time(U1))}：第一次走秒应在沿 {em}+{P}={X}，读得旧值说明晚于沿 {X}")
    v = await bus.read(m.R_STATUS)
    assert v == st(alarm=1), (f"切回正常模式后：闹钟 = {m.fmt(m.pack_alarm(U1))}，沿 {X} 写 STATUS=1；STATUS 读得 {st_str(v)}，"
                              f"应 ALARM=1：走秒在沿 {X} 置位优先于同沿清除；为 0 说明走秒早于沿 {X}（第一秒不完整）"
                              f"或同沿时清除优先（spec 第 4 节：置位优先）")
    METRICS["restart_first_second_cycles"] = P
    await bus.write(m.R_STATUS, 1)
    await expect(bus, m.R_TIME, m.pack_time(U1), "结束时 TIME")
