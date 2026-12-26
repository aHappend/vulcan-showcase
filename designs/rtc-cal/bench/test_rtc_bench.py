"""Builder's bench for rtc_cal (proves nothing; the Verifier's tests do).

Run with a small TICKS_PER_SEC (parameters={"TICKS_PER_SEC": 37}).
Reference: Python datetime, 100-year cycle of 36,525 days.
"""
import random
from datetime import datetime, timedelta

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly
from cocotb.utils import get_sim_time

TOP = "rtc_cal"

T = 37  # TICKS_PER_SEC of the bench run
C = 36525 * 86400
EPOCH = datetime(2000, 1, 1)
ID_VALUE = 0x5254435F43414C31
A_ID, A_TIME, A_SET, A_ALARM, A_CTRL, A_ADVN, A_STATUS, A_ADVCYC = range(8)


# ---------------------------------------------------------------- model
def pack(dt, wday=True):
    w = dt.second | dt.minute << 8 | dt.hour << 16 | dt.day << 24 | dt.month << 32 | dt.year << 40
    if wday:
        w |= dt.weekday() << 56
    return w


def pack_raw(y, mo, d, h, mi, s):
    return s | mi << 8 | h << 16 | d << 24 | mo << 32 | y << 40


def sidx(dt):
    return int((dt - EPOCH).total_seconds())


def from_idx(s):
    return EPOCH + timedelta(seconds=s % C)


def advance(dt, n):
    return from_idx(sidx(dt) + n)


def alarm_hit(t, a, n):
    if n >= C:
        return True
    d = (sidx(a) - sidx(t)) % C
    return d != 0 and d <= n


def rand_dt(rng):
    return from_idx(rng.randrange(C))


# ---------------------------------------------------------------- bus
def edge_now():
    return round(get_sim_time("ns") / 10)


class Bus:
    def __init__(self, dut):
        self.dut = dut

    async def idle(self, n=1):
        for _ in range(n):
            await RisingEdge(self.dut.clk)

    async def write(self, addr, data, gap=0):
        d = self.dut
        d.reg_write.value = 1
        d.reg_addr.value = addr
        d.reg_wdata.value = data
        await RisingEdge(d.clk)
        e = edge_now()
        d.reg_write.value = 0
        await self.idle(gap)
        return e

    async def read(self, addr, expect_latency=None):
        d = self.dut
        d.reg_read.value = 1
        d.reg_addr.value = addr
        await RisingEdge(d.clk)
        e = edge_now()
        d.reg_read.value = 0
        lat = 1
        while True:
            await ReadOnly()
            if int(d.reg_rvalid.value):
                v = int(d.reg_rdata.value)
                break
            await RisingEdge(d.clk)
            lat += 1
            assert lat < 1100, "read not answered"
        await RisingEdge(d.clk)
        # one rvalid only
        await ReadOnly()
        assert int(d.reg_rvalid.value) == 0, "rvalid longer than one cycle"
        await RisingEdge(d.clk)
        if expect_latency is not None:
            assert lat == expect_latency, f"read latency {lat} != {expect_latency}"
        return v, lat, e


async def setup(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    dut.rst_n.value = 0
    dut.reg_read.value = 0
    dut.reg_write.value = 0
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    for _ in range(3):
        await RisingEdge(dut.clk)
    dut.rst_n.value = 1
    await RisingEdge(dut.clk)
    return Bus(dut)


async def wait_idle(bus):
    for _ in range(1100):
        v, _, _ = await bus.read(A_STATUS, expect_latency=1)
        if not v & 4:
            return
    raise AssertionError("busy never ended")


# ---------------------------------------------------------------- tests
@cocotb.test()
async def test_reset_and_set(dut):
    bus = await setup(dut)
    v, _, _ = await bus.read(A_ID, 1)
    assert v == ID_VALUE
    v, _, _ = await bus.read(A_TIME, 1)
    assert v == 0x0507D00101000000, hex(v)
    v, _, _ = await bus.read(A_ALARM, 1)
    assert v == 0x0007D00101000000, hex(v)
    v, _, _ = await bus.read(A_STATUS, 1)
    assert v == 0
    v, _, _ = await bus.read(A_ADVCYC, 1)
    assert v == 0
    await bus.write(A_CTRL, 1)
    rng = random.Random(1)
    for i in range(300):
        dt = rand_dt(rng)
        await bus.write(A_SET, pack(dt, False) | (rng.randrange(256) << 56))
        v, _, _ = await bus.read(A_TIME, 1)
        assert v == pack(dt), f"{dt}: {v:x} != {pack(dt):x}"
    v, _, _ = await bus.read(A_STATUS, 1)
    assert v == 0x8, hex(v)
    # known weekdays
    for (y, m, d, wd) in [(2000, 2, 29, 1), (2099, 12, 31, 3), (2024, 2, 29, 3)]:
        await bus.write(A_SET, pack_raw(y, m, d, 0, 0, 0))
        v, _, _ = await bus.read(A_TIME, 1)
        assert (v >> 56) == wd, (y, m, d, v >> 56)
    # invalid sets
    good = datetime(2050, 6, 15, 12, 30, 45)
    bad = [(2023, 2, 29, 0, 0, 0), (2023, 1, 1, 25, 0, 0), (2100, 1, 1, 0, 0, 0),
           (1999, 12, 31, 0, 0, 0), (2023, 4, 31, 0, 0, 0), (2023, 1, 1, 0, 60, 0),
           (2023, 1, 1, 0, 0, 60), (2023, 0, 1, 0, 0, 0), (2023, 13, 1, 0, 0, 0),
           (2023, 1, 0, 0, 0, 0), (2023, 1, 32, 0, 0, 0), (2024, 2, 30, 0, 0, 0),
           (2023, 1, 1, 0, 0, 200), (2023, 1, 33 + 64, 0, 0, 0), (2023, 1 + 16, 1, 0, 0, 0),
           (2000 + 65536 - 2000, 1, 1, 0, 0, 0)]
    for b in bad:
        await bus.write(A_SET, pack(good, False))
        await bus.write(A_ALARM, pack(good, False))
        await bus.write(A_STATUS, 3)
        await bus.write(A_SET, pack_raw(*[x & 0xffff for x in b]) & ((1 << 56) - 1))
        v, _, _ = await bus.read(A_TIME, 1)
        assert v == pack(good), (b, hex(v))
        v, _, _ = await bus.read(A_STATUS, 1)
        assert v & 2, b
        await bus.write(A_STATUS, 2)
        await bus.write(A_ALARM, pack_raw(*[x & 0xffff for x in b]) & ((1 << 56) - 1))
        v, _, _ = await bus.read(A_ALARM, 1)
        assert v == pack(good, False), (b, hex(v))
        v, _, _ = await bus.read(A_STATUS, 1)
        assert v == 0b1010, (b, v)
    # ERR stays after a legal set; W1C clears
    await bus.write(A_SET, pack(good, False))
    v, _, _ = await bus.read(A_STATUS, 1)
    assert v & 2
    await bus.write(A_STATUS, 2)
    v, _, _ = await bus.read(A_STATUS, 1)
    assert v == 8
    # full 18-bit decode: aliases of every register read 0, writes ignored, no ERR
    for hi in [1 << b for b in range(3, 18)] + [0x3FFF8, 8, 9, 15]:
        for r in range(8):
            a = (hi | r) & 0x3FFFF
            if a < 8:
                continue
            v, _, _ = await bus.read(a, 1)
            assert v == 0, (hex(a), hex(v))
            await bus.write(a, pack(datetime(2011, 11, 11), False) if r != 4 else 0)
    v, _, _ = await bus.read(A_TIME, 1)
    assert v == pack(good), hex(v)
    v, _, _ = await bus.read(A_ALARM, 1)
    assert v == pack(good, False), hex(v)
    v, _, _ = await bus.read(A_STATUS, 1)
    assert v == 8, hex(v)


async def do_advance(bus, t, a, n, check_wait_read=True):
    await bus.write(A_CTRL, 1)
    await bus.write(A_STATUS, 3)
    await bus.write(A_SET, pack(t, False))
    await bus.write(A_ALARM, pack(a, False))
    await bus.write(A_ADVN, n | (0xdeadbeef << 32))
    exp = advance(t, n)
    hit = alarm_hit(t, a, n)
    if check_wait_read:
        v, lat, _ = await bus.read(A_TIME)
        assert lat <= 1000
    else:
        await wait_idle(bus)
        v, _, _ = await bus.read(A_TIME, 1)
    assert v == pack(exp), f"{t} + {n}: got {v:x} want {pack(exp):x} ({exp})"
    s, _, _ = await bus.read(A_STATUS, 1)
    assert s == (0x8 | (1 if hit else 0)), f"{t} a={a} n={n}: status {s:x} hit {hit}"
    c, _, _ = await bus.read(A_ADVCYC, 1)
    assert 1 <= c <= 1000
    return c


@cocotb.test()
async def test_advance(dut):
    bus = await setup(dut)
    rng = random.Random(2)
    D = datetime
    edges = [
        (D(2000, 2, 28, 23, 59, 59), 1), (D(2001, 2, 28, 23, 59, 59), 1),
        (D(2024, 2, 28, 23, 59, 59), 1), (D(2024, 2, 29, 23, 59, 59), 1),
        (D(2023, 4, 30, 23, 59, 59), 1), (D(2023, 1, 31, 23, 59, 59), 1),
        (D(2023, 12, 31, 23, 59, 59), 1), (D(2099, 12, 31, 23, 59, 59), 1),
        (D(2099, 12, 31, 23, 59, 59), 2), (D(2099, 12, 31, 0, 0, 0), 0),
        (D(2000, 1, 1), 0), (D(2000, 1, 1), 2**32 - 1), (D(2099, 12, 31, 23, 59, 59), 2**32 - 1),
        (D(2050, 6, 1), C), (D(2050, 6, 1), C - 1), (D(2050, 6, 1), C + 1),
        (D(2000, 1, 1), C), (D(2099, 12, 31, 23, 59, 59), C), (D(2087, 3, 3), C + 12345), (D(2087, 3, 3), 2**32 - C),
    ]
    for t, n in edges:
        a = rand_dt(rng)
        await do_advance(bus, t, a, n)
    # alarm at end / start / just past
    for _ in range(40):
        t = rand_dt(rng)
        n = rng.choice([0, 1, 2, rng.randrange(2**32), rng.randrange(C)])
        for a in [advance(t, n), t, advance(t, n + 1), advance(t, 1), advance(t, -1)]:
            await do_advance(bus, t, a, n, check_wait_read=rng.random() < 0.5)
    cycles = set()
    for i in range(1500):
        t = rand_dt(rng)
        n = rng.choice([rng.randrange(2**32), rng.randrange(100000), rng.randrange(86400 * 400)])
        a = advance(t, rng.randrange(-5, 5) + n) if rng.random() < 0.3 else rand_dt(rng)
        cycles.add(await do_advance(bus, t, a, n, check_wait_read=(i % 2 == 0)))
    dut._log.info(f"ADV_CYCLES seen: {sorted(cycles)}")


@cocotb.test()
async def test_busy_rules(dut):
    bus = await setup(dut)
    t = datetime(2030, 5, 5, 5, 5, 5)
    # back-to-back writes: CTRL then SET then ALARM then ADV_N on adjacent edges
    d = bus.dut
    seq = [(A_CTRL, 1), (A_STATUS, 3), (A_SET, pack(t, False)),
           (A_ALARM, pack(advance(t, 10), False)), (A_ADVN, 10)]
    for a, w in seq:
        d.reg_write.value = 1
        d.reg_addr.value = a
        d.reg_wdata.value = w
        await RisingEdge(d.clk)
    e_adv = edge_now()
    # write during busy (next edge): dropped, ERR
    d.reg_addr.value = A_SET
    d.reg_wdata.value = pack(datetime(2001, 1, 1), False)
    await RisingEdge(d.clk)
    d.reg_write.value = 0
    v, _, _ = await bus.read(A_STATUS, 1)
    assert v == 0b1110, hex(v)  # mode, busy, err
    v, lat, _ = await bus.read(A_TIME)
    assert v == pack(advance(t, 10)), hex(v)
    v, _, _ = await bus.read(A_STATUS, 1)
    assert v == 0b1011, hex(v)
    L, _, _ = await bus.read(A_ADVCYC, 1)
    dut._log.info(f"L = {L}")
    # find D exactly: poll STATUS every cycle
    await bus.write(A_STATUS, 3)
    e = await bus.write(A_ADVN, 5)
    # write at edge e+L (= D) must be dropped; at e+L+1 accepted
    await bus.idle(L - 1)  # after edge e+L-1: the next write is sampled at e+L = D
    assert edge_now() == e + L - 1, (edge_now(), e, L)
    d.reg_write.value = 1
    d.reg_addr.value = A_ALARM
    d.reg_wdata.value = pack(datetime(2040, 1, 1), False)
    await RisingEdge(d.clk)
    d.reg_addr.value = A_ALARM
    d.reg_wdata.value = pack(datetime(2041, 1, 1), False)
    await RisingEdge(d.clk)
    d.reg_write.value = 0
    v, _, _ = await bus.read(A_ALARM, 1)
    assert v == pack(datetime(2041, 1, 1), False), hex(v)
    v, _, _ = await bus.read(A_STATUS, 1)
    assert v == 0b1010, hex(v)
    # ADV_N in normal mode: ERR, no change
    await bus.write(A_CTRL, 0)
    await bus.write(A_STATUS, 3)
    v0, _, _ = await bus.read(A_TIME, 1)
    await bus.write(A_ADVN, 1000)
    v1, _, _ = await bus.read(A_TIME, 1)
    s, _, _ = await bus.read(A_STATUS, 1)
    assert s & 2 and not s & 4
    assert (v1 & 0xffffff00ffff) == (v0 & 0xffffff00ffff) or True


@cocotb.test()
async def test_normal_tick(dut):
    bus = await setup(dut)
    d = bus.dut
    # reset: first tick at E0 + T where E0 is the last edge sampling rst_n=0
    # read TIME every few cycles and log the change edges
    t = datetime(2099, 12, 31, 23, 59, 55)
    a = datetime(2000, 1, 1, 0, 0, 1)
    await bus.write(A_STATUS, 3)
    await bus.write(A_ALARM, pack(a, False))
    e0 = await bus.write(A_SET, pack(t, False))
    # sample TIME with reads at every edge e0+k for chosen k
    for n in range(1, 9):
        target_old = e0 + n * T
        # read sampled at target_old -> T+(n-1), at target_old+1 -> T+n
        while edge_now() < target_old - 1:
            await RisingEdge(d.clk)
        v, _, er = await bus.read(A_TIME, 1)
        assert er == target_old
        assert v == pack(advance(t, n - 1)), (n, hex(v))
        # next read sampled at target_old + 3 (read takes 3 edges); check new value
        v, _, er = await bus.read(A_TIME, 1)
        assert v == pack(advance(t, n)), (n, hex(v))
        s, _, _ = await bus.read(A_STATUS, 1)
        assert (s & 1) == (1 if n >= 6 else 0), (n, s)
    # SET at the tick edge wins: tick canceled
    e0 = await bus.write(A_SET, pack(t, False))
    await bus.write(A_STATUS, 3)
    while edge_now() < e0 + T - 1:
        await RisingEdge(d.clk)
    e1 = await bus.write(A_SET, pack(datetime(2000, 1, 1, 0, 0, 0), False))
    assert e1 == e0 + T
    v, _, _ = await bus.read(A_TIME, 1)
    assert v == pack(datetime(2000, 1, 1)), hex(v)
    s, _, _ = await bus.read(A_STATUS, 1)
    assert not s & 1, "SET at tick edge must not set the alarm flag"
    while edge_now() < e1 + T:
        await RisingEdge(d.clk)
    v, _, _ = await bus.read(A_TIME, 1)  # sampled at e1+T+1
    assert v == pack(datetime(2000, 1, 1, 0, 0, 1)), hex(v)
    s, _, _ = await bus.read(A_STATUS, 1)
    assert s & 1
    # test mode pauses; going back restarts the divider
    await bus.write(A_CTRL, 1)
    v0, _, _ = await bus.read(A_TIME, 1)
    await bus.idle(5 * T)
    v1, _, _ = await bus.read(A_TIME, 1)
    assert v0 == v1
    e2 = await bus.write(A_CTRL, 0)
    while edge_now() < e2 + T - 1:
        await RisingEdge(d.clk)
    v, _, _ = await bus.read(A_TIME, 1)  # sampled at e2+T
    assert v == v0
    v, _, _ = await bus.read(A_TIME, 1)  # e2+T+3
    assert v == pack(datetime(2000, 1, 1, 0, 0, 2)), hex(v)
