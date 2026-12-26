"""rtc_cal 测试共用的寄存器级操作和检查（只经寄存器总线）。"""
from __future__ import annotations

import random

import rtc_model as m
from rtc_bus import Bus, BusError

MASK64 = 0xFFFF_FFFF_FFFF_FFFF


def st(alarm=0, err=0, busy=0, mode=0) -> int:
    return (alarm and m.ST_ALARM) | (err and m.ST_ERR) | (busy and m.ST_BUSY) | (mode and m.ST_MODE)


def st_str(v: int) -> str:
    return (f"{v:#x}(ALARM={v & 1} ERR={(v >> 1) & 1} BUSY={(v >> 2) & 1} MODE={(v >> 3) & 1}"
            + (f" 其余位={v >> 4:#x}" if v >> 4 else "") + ")")


NAMES = {0: "ID", 1: "TIME", 2: "SET_TIME", 3: "ALARM", 4: "CTRL", 5: "ADV_N", 6: "STATUS", 7: "ADV_CYCLES"}


def show(addr: int, v: int) -> str:
    if addr in (m.R_TIME, m.R_ALARM):
        return m.fmt(v)
    if addr == m.R_STATUS:
        return st_str(v)
    return f"{v:#x}"


async def expect(bus: Bus, addr: int, want: int, ctx: str, at=None):
    """不等待的读（延迟必须 1 拍），值必须等于 want。"""
    e = bus.slot() if at is None else at
    got = await bus.read(addr, at)
    if got != want:
        raise AssertionError(f"{ctx}: 沿 {e} 读 {NAMES.get(addr, hex(addr))} 得 {show(addr, got)}，"
                             f"应为 {show(addr, want)}")
    return got


def rand_fields(rng: random.Random):
    return m.from_sec(rng.randrange(m.C))


def garbage_wd(rng: random.Random, fields) -> int:
    """SET_TIME/ALARM 写值：字段 + 随机的星期位与 [63:59]（spec：写时忽略）。"""
    return m.pack(fields, rng.randrange(8), rng.randrange(32))


# 一些固定的边界日期时间
def month_ends():
    out = []
    for y in (2000, 2001, 2023, 2024, 2096, 2099):
        for mo in range(1, 13):
            out.append((y, mo, m.days_in_month(y, mo), 23, 59, 59))
    return out
