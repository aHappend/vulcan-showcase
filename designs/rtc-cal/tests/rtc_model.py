"""rtc_cal 的 Python 参考模型（Verifier 依合同和 spec/architecture.md 独立编写）。

- 日历：用 datetime 计算闰年、月天数和星期（weekday()：0 星期一 … 6 星期日）。
- 回绕：2000-01-01 00:00:00 起的秒序号 S 取模 C = 36,525 天 * 86,400 = 3,155,760,000，
  2099-12-31 23:59:59 的下一秒是 2000-01-01 00:00:00（星期六，由日期算出）。
- 打包格式 TIMEFMT（spec 第 4 节）：[7:0] 秒 [15:8] 分 [23:16] 时 [31:24] 日 [39:32] 月
  [55:40] 年 [58:56] 星期 [63:59] 0。
- 闹钟（spec 第 7 节、合同 assumptions）：一次推进 N 秒，走过 t+1 … t+N；其中任一刻等于闹钟就置标志。

`python3 tests/rtc_model.py {results}`：运行自检并把检查数写成 compute 的 results.json。
"""
from __future__ import annotations

import datetime as _dt
import json
import sys

EPOCH = _dt.datetime(2000, 1, 1, 0, 0, 0)
DAYS_PER_CYCLE = 36525
C = DAYS_PER_CYCLE * 86400          # 3,155,760,000
N_MAX = 0xFFFFFFFF

# 寄存器索引（spec 第 4 节）
R_ID, R_TIME, R_SET_TIME, R_ALARM, R_CTRL, R_ADV_N, R_STATUS, R_ADV_CYCLES = range(8)
ID_VALUE = 0x5254_435F_4341_4C31
ST_ALARM, ST_ERR, ST_BUSY, ST_MODE = 0x1, 0x2, 0x4, 0x8


# ----------------------------------------------------------------- 字段与合法性
def days_in_month(year: int, month: int) -> int:
    first = _dt.date(year, month, 1)
    nxt = _dt.date(year + (month == 12), month % 12 + 1, 1)
    return (nxt - first).days


def is_leap(year: int) -> bool:
    return days_in_month(year, 2) == 29


def valid(fields) -> bool:
    """fields = (年, 月, 日, 时, 分, 秒)，各按寄存器字段的整数值。"""
    y, mo, d, h, mi, s = fields
    if not (2000 <= y <= 2099 and 1 <= mo <= 12):
        return False
    if not (0 <= h <= 23 and 0 <= mi <= 59 and 0 <= s <= 59):
        return False
    try:
        _dt.datetime(y, mo, d, h, mi, s)
    except ValueError:
        return False
    return True


def weekday(fields) -> int:
    y, mo, d = fields[:3]
    return _dt.date(y, mo, d).weekday()


# ----------------------------------------------------------------- 秒序号
def to_sec(fields) -> int:
    assert valid(fields), f"非法时间 {fields}"
    dt = _dt.datetime(*fields)
    return (dt - EPOCH).days * 86400 + (dt - EPOCH).seconds


def from_sec(S: int):
    S %= C
    dt = EPOCH + _dt.timedelta(seconds=S)
    return (dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second)


def advance(fields, n: int):
    return from_sec(to_sec(fields) + n)


def alarm_hit(start_fields, alarm_fields, n: int) -> bool:
    """t+1 … t+n 中是否有一刻等于闹钟（模 C）。"""
    if n <= 0:
        return False
    if n >= C:
        return True
    d = (to_sec(alarm_fields) - to_sec(start_fields)) % C
    return d != 0 and d <= n


# ----------------------------------------------------------------- 打包
def pack(fields, wd: int = 0, top: int = 0) -> int:
    """按 TIMEFMT 打包；fields 可以是非法值（每个字段按其位宽截断）。"""
    y, mo, d, h, mi, s = fields
    return ((s & 0xFF) | (mi & 0xFF) << 8 | (h & 0xFF) << 16 | (d & 0xFF) << 24
            | (mo & 0xFF) << 32 | (y & 0xFFFF) << 40 | (wd & 0x7) << 56 | (top & 0x1F) << 59)


def pack_time(fields) -> int:
    """TIME 寄存器的期望值：字段 + 由日期算出的星期。"""
    return pack(fields, weekday(fields))


def pack_alarm(fields) -> int:
    """ALARM 寄存器读出的期望值：星期位读 0。"""
    return pack(fields, 0)


def unpack(v: int):
    return ((v >> 40) & 0xFFFF, (v >> 32) & 0xFF, (v >> 24) & 0xFF,
            (v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF), (v >> 56) & 0x7, (v >> 59) & 0x1F


def fmt(v: int) -> str:
    f, wd, top = unpack(v)
    s = "%04d-%02d-%02d %02d:%02d:%02d wd=%d" % (f + (wd,))
    if top:
        s += " top=%#x" % top
    return s + " (%#018x)" % v


RESET_TIME = (2000, 1, 1, 0, 0, 0)
RESET_ALARM = (2000, 1, 1, 0, 0, 0)


# ----------------------------------------------------------------- 自检
def selftest() -> int:
    """用已知日期自检，返回检查数；失败即 AssertionError。"""
    n = 0

    def ok(cond, msg):
        nonlocal n
        n += 1
        assert cond, msg

    ok(C == 3_155_760_000, f"C={C}")
    ok(weekday((2000, 2, 29, 0, 0, 0)) == 1, "2000-02-29 应是星期二(1)")
    ok(weekday((2099, 12, 31, 0, 0, 0)) == 3, "2099-12-31 应是星期四(3)")
    ok(weekday((2000, 1, 1, 0, 0, 0)) == 5, "2000-01-01 应是星期六(5)")
    ok(valid((2024, 2, 29, 0, 0, 0)), "2024-02-29 应合法")
    ok(valid((2000, 2, 29, 0, 0, 0)), "2000-02-29 应合法（2000 是闰年）")
    ok(not valid((2100, 1, 1, 0, 0, 0)), "2100 年应被拒绝")
    ok(not valid((2023, 2, 29, 0, 0, 0)), "2023-02-29 应被拒绝")
    ok(not valid((2024, 1, 1, 25, 0, 0)), "25 点应被拒绝")
    ok(not valid((1999, 12, 31, 23, 59, 59)), "1999 年应被拒绝")
    ok(not valid((2024, 4, 31, 0, 0, 0)), "4 月 31 日应被拒绝")
    ok(not valid((2024, 13, 1, 0, 0, 0)) and not valid((2024, 0, 1, 0, 0, 0)), "月 0/13 应被拒绝")
    ok(not valid((2024, 1, 0, 0, 0, 0)), "日 0 应被拒绝")
    ok(not valid((2024, 1, 1, 0, 60, 0)) and not valid((2024, 1, 1, 0, 0, 60)), "60 分/秒应被拒绝")
    ok(pack_time(RESET_TIME) == 0x0507_D001_0100_0000, "复位 TIME 打包值")
    ok(pack_alarm(RESET_ALARM) == 0x0007_D001_0100_0000, "复位 ALARM 打包值")
    last = (2099, 12, 31, 23, 59, 59)
    ok(to_sec(last) == C - 1, "2099-12-31 23:59:59 的秒序号应为 C-1")
    ok(advance(last, 1) == RESET_TIME, "2099-12-31 23:59:59 + 1 应回到 2000-01-01 00:00:00")
    ok(pack_time(advance(last, 1)) >> 56 == 5, "回绕后星期六")
    ok(advance((2024, 2, 28, 23, 59, 59), 1) == (2024, 2, 29, 0, 0, 0), "2024-02-28 → 02-29")
    ok(advance((2023, 2, 28, 23, 59, 59), 1) == (2023, 3, 1, 0, 0, 0), "2023-02-28 → 03-01")
    ok(advance((2000, 1, 1, 0, 0, 0), C) == RESET_TIME, "推进 C 秒回到原处")
    ok(advance(RESET_TIME, N_MAX) == from_sec(N_MAX - C), "N_MAX 回绕一次")
    # 与逐秒走的定义对照：从 datetime 逐秒加 1、到 2100 年回 2000
    import random
    rng = random.Random(12345)
    for _ in range(300):
        st = from_sec(rng.randrange(C))
        k = rng.randrange(0, 400)
        dt = _dt.datetime(*st)
        for _i in range(k):
            dt += _dt.timedelta(seconds=1)
            if dt.year == 2100:
                dt = EPOCH
        ok(advance(st, k) == (dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second),
           f"逐秒对照 {st}+{k}")
    # 闹钟区间判定与逐秒走的定义对照（含 d=0、停在闹钟上、回绕）
    for _ in range(400):
        st = from_sec(rng.choice([rng.randrange(C), C - 1 - rng.randrange(50)]))
        k = rng.randrange(0, 60)
        al = advance(st, rng.randrange(-5, 65))
        hit = any(advance(st, i) == al for i in range(1, k + 1))
        ok(alarm_hit(st, al, k) == hit, f"闹钟逐秒对照 start={st} alarm={al} N={k}")
    ok(alarm_hit(RESET_TIME, RESET_TIME, C), "N=C 时闹钟等于起点也命中")
    ok(not alarm_hit(RESET_TIME, RESET_TIME, C - 1), "N=C-1 时闹钟等于起点不命中")
    ok(not alarm_hit(RESET_TIME, RESET_TIME, 0), "N=0 不命中")
    return n


if __name__ == "__main__":
    checks = selftest()
    print(f"selftest: {checks} checks passed")
    if len(sys.argv) > 1:
        with open(sys.argv[1], "w") as f:
            json.dump({"metrics": {"selftest_checks": checks},
                       "units": {"selftest_checks": "checks"},
                       "design": {"what": "rtc_model.py self-test: known dates (2000-02-29 Tue, 2099-12-31 Thu, "
                                          "2024-02-29 valid, 2100 rejected), wrap 2099->2000, and the closed-form "
                                          "advance and alarm interval against a second-by-second datetime walk",
                                  "library": "Python datetime"}}, f)
