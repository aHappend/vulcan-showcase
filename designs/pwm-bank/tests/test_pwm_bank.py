"""pwm_bank 的需求测试（合同 FUNC_CHANNEL、FUNC_RUN、FUNC_CLEAR、FUNC_BUSY_WRITES、FUNC_REGS）。

黑盒：只经顶层端口（softreg 寄存器总线）驱动和观察。每次读的期望值来自 tests/pwm_model.py
（按合同和 spec/architecture.md §3–§5 独立写的参考模型），在台架中与设计逐沿同步（tests/pwm_bench.py）。
除模型比对外，各测试还对合同的关键条款做显式断言（数值由测试自己按合同算出）。
"""
import random

import cocotb

from pwm_bench import new_bench, M64
from pwm_model import (PwmModel, selfcheck, advance, M32, NCH, RUN, BUSY, CLEAR, ENABLE, ch_reg,
                       OFF_PERIOD, OFF_DUTY, OFF_COUNT, OFF_HIGH, OFF_WRAPS)

TOP = "pwm_bank"


def P_(i):
    return ch_reg(i, OFF_PERIOD)


def D_(i):
    return ch_reg(i, OFF_DUTY)


def C_(i):
    return ch_reg(i, OFF_COUNT)


def H_(i):
    return ch_reg(i, OFF_HIGH)


def R_(i):
    return ch_reg(i, OFF_WRAPS)


class Cov:
    """测试自己的覆盖统计：每个点名的边界都必须真的出现在一次运行里。"""

    def __init__(self):
        self.hit = set()

    def note_run(self, m, n):
        for i in range(NCH):
            p, d = m.P[i], m.D[i]
            if not (m.enable >> i) & 1:
                self.hit.add("disabled")
                continue
            if d == 0:
                self.hit.add("duty0")
            if p >= 2 and d == p:
                self.hit.add("duty_eq_period")
            if p >= 2 and d > p:
                self.hit.add("duty_gt_period")
            if p == 0:
                self.hit.add("period0")
            if p == 1:
                self.hit.add("period1")
            if m.C[i] > ((p - 1) & M32):
                self.hit.add("count_gt_new_pm1")
        if n == 1:
            self.hit.add("n1")
        if n == 2:
            self.hit.add("n2")
        if n >= 300000:
            self.hit.add("n_ge_300k")

    def require(self, names):
        missing = [x for x in names if x not in self.hit]
        assert not missing, f"test coverage: never ran {missing} (hit {sorted(self.hit)})"


async def do_run(b, n, cov=None, hi=0):
    """写 RUN=N，poll BUSY 到 0，读回 8 通道计数。"""
    if cov is not None:
        b.m.at(b.e)
        cov.note_run(b.m, n & M32)
    w = await b.run(n, hi)
    await b.wait_done()
    await b.check_counts()
    return w


def rand_cfg(rnd):
    P, D = [], []
    for i in range(NCH):
        p = rnd.choice([0, 1, 2, 3, rnd.randint(2, 50), rnd.randint(2, 5000), rnd.randint(1, M32),
                        0xFFFFFFFF, 0x80000000])
        d = rnd.choice([0, p, (p + rnd.randint(1, 100)) & M32, rnd.randint(0, max(p, 1)), 0xFFFFFFFF,
                        (p - 1) & M32, 1])
        P.append(p)
        D.append(d)
    en = rnd.randint(0, 0xFF)
    return P, D, en


# ============================================================================ FUNC_CHANNEL
@cocotb.test()
async def test_func_channel(dut):
    """每个通道每拍按合同推进；8 个通道的 COUNT/HIGH_CYCLES/WRAPS 与参考模型逐值相等。"""
    assert selfcheck(), "reference model self-check failed"
    b = await new_bench(dut)
    cov = Cov()

    # (1) 复位后不写 PERIOD（复位值 0 = 周期 2^32）：计数一路往上，不回 0
    b.ctx = "after reset, PERIOD never written (0), DUTY 0, all enabled, N=50"
    await b.write(ENABLE, 0xFF)
    await do_run(b, 50, cov)
    for i in range(NCH):
        assert b.m.C[i] == 50 and b.m.R[i] == 0 and b.m.H[i] == 0
    await b.write(CLEAR, 0)

    # (2) 点名的边界，逐拍（N=1 连续 24 次，每次读回全部计数）
    P = [10, 10, 10, 0, 1, 7, 2, 13]
    D = [0, 10, 25, 7, 1, 3, 1, 5]
    en = 0xFF & ~(1 << 5)  # 通道 5 未使能
    b.ctx = "corner channels: ch0 DUTY=0, ch1 DUTY=PERIOD, ch2 DUTY>PERIOD, ch3 PERIOD=0, ch4 PERIOD=1, ch5 disabled"
    await b.config(P, D, en)
    for k in range(24):
        b.ctx = f"corner channels, N=1 step {k}"
        await do_run(b, 1, cov)
    # 显式核对几个合同结论（24 拍之后）
    assert b.m.H[0] == 0, "model: DUTY=0 must give HIGH_CYCLES 0"
    assert b.m.H[1] == 24 and b.m.H[2] == 24, "model: DUTY>=PERIOD must keep pwm high"
    assert b.m.R[4] == 24 and b.m.C[4] == 0, "model: PERIOD=1 wraps every cycle"
    assert b.m.C[3] == 24 and b.m.R[3] == 0, "model: PERIOD=0 does not wrap"
    assert (b.m.C[5], b.m.H[5], b.m.R[5]) == (0, 0, 0), "model: disabled channel stays still"
    b.ctx = "corner channels, N=37"
    await do_run(b, 37, cov)
    b.ctx = "corner channels, N=1000"
    await do_run(b, 1000, cov)

    # (3) COUNT 大于新 PERIOD−1：下一拍回 0、WRAPS+1
    b.ctx = "PERIOD lowered below the stopped COUNT"
    b.m.at(b.e)
    before = b.m.copy_counts()
    rnd3 = random.Random(3)
    # 新 PERIOD ≤ 停住的 COUNT（即 COUNT > 新 PERIOD−1）；COUNT=0 的通道取 PERIOD=5
    P2 = [rnd3.randint(2, c) if c >= 2 else (1 if c == 1 else 5) for c in before[0]]
    gt = [i for i in range(NCH) if before[0][i] > P2[i] - 1]
    assert any(P2[i] >= 2 for i in gt), f"setup: counts {before[0]}, new periods {P2}"
    for i in range(NCH):
        await b.write(P_(i), P2[i])
    await b.write(ENABLE, 0xFF)
    await do_run(b, 1, cov)
    b.m.at(b.e)
    for i in gt:
        assert b.m.C[i] == 0 and b.m.R[i] == (before[2][i] + 1) & M32
    await do_run(b, 9, cov)

    # (4) 极端值
    b.ctx = "extreme values"
    await b.write(CLEAR, 0)
    P = [0xFFFFFFFF, 0x80000000, 2, 1, 0, 0x80000001, 3, 0xFFFFFFFE]
    D = [0xFFFFFFFF, 0x7FFFFFFF, 0xFFFFFFFF, 0, 0xFFFFFFFF, 0x80000001, 2, 0x80000000]
    await b.config(P, D, 0xFF)
    await do_run(b, 200000, cov)
    await do_run(b, 3, cov)

    # (5) 随机配置（偏向边界），随机 N，随机 CLEAR
    rnd = random.Random(0xC0FFEE)
    for k in range(40):
        P, D, en = rand_cfg(rnd)
        if k % 5 == 0:
            en |= 0x80
            en &= ~0x01
        b.ctx = f"random round {k}: P={[hex(x) for x in P]} D={[hex(x) for x in D]} en={en:#x}"
        if rnd.random() < 0.3:
            await b.write(CLEAR, rnd.randint(0, M64))
        await b.config(P, D, en)
        n = rnd.choice([1, 2, 3, rnd.randint(1, 100), rnd.randint(100, 5000), rnd.randint(5000, 60000)])
        await do_run(b, n, cov)

    cov.require(["duty0", "duty_eq_period", "duty_gt_period", "period0", "period1", "disabled",
                 "count_gt_new_pm1"])


# ============================================================================ FUNC_RUN
def run_read_expect(w, n, t):
    """R8：沿 t 采样的 RUN 读 = N−(t−W)+1（W+1 ≤ t ≤ W+N），其后 0。"""
    k = t - w
    return n - k + 1 if 1 <= k <= n else 0


def busy_read_expect(w, n, t):
    return 1 if w + 1 <= t <= w + n else 0


async def check_run_and_busy(b, w, n, what):
    v = await b.read(RUN)
    t = b.last_sample
    want = run_read_expect(w, n, t)
    assert v == want, f"{what}: RUN read sampled {t - w} edge(s) after the RUN write: {v:#x}, want {want:#x} (N={n:#x})"
    v = await b.read(BUSY)
    t = b.last_sample
    want = busy_read_expect(w, n, t)
    assert v == want, f"{what}: BUSY read sampled {t - w} edge(s) after the RUN write: {v}, want {want} (N={n:#x})"


@cocotb.test()
async def test_func_run(dut):
    """写 RUN=N：使能通道从同一拍起恰好推进 N 拍后一起停住；BUSY 期间为 1，之后为 0；下次 RUN 接着走。"""
    b = await new_bench(dut)
    P = [5, 1, 0, 3, 100, 7, 2, 0x10000]
    D = [2, 1, 0xFFFFFFFF, 0, 50, 7, 1, 0x8000]
    en = 0xFF & ~(1 << 6)
    await b.config(P, D, en)
    cov = Cov()

    # N=1 与 N=2：RUN 后零间隔逐拍读 RUN/BUSY 和计数
    for n in (1, 2, 1, 2, 5):
        b.ctx = f"N={n}, reads every edge right after the RUN write"
        b.m.at(b.e)
        cov.note_run(b.m, n)
        c0 = list(b.m.C)
        w = await b.run(n)
        # 零间隔：RUN 写之后下一拍采样的读必须读到 BUSY=1（R8，N=1 也一样）
        v = await b.read(BUSY)
        assert b.last_sample == w + 1
        assert v == 1, f"N={n}: BUSY read in the edge right after the RUN write = {v}, want 1"
        for _ in range(n + 2):
            await check_run_and_busy(b, w, n, f"N={n}")
        await b.check_counts()
        b.m.at(b.e)
        for i in range(NCH):
            if (en >> i) & 1:
                want_c = advance(c0[i], 0, 0, P[i], D[i], n)[0]
                assert b.m.C[i] == want_c

    # 运行中的推进：RUN 之后逐拍读同一个通道的 COUNT（S(t−1)），看推进从 W+1 开始、每拍一次
    b.ctx = "COUNT_2 (PERIOD=0) read on every edge during a run of N=12"
    b.m.at(b.e)
    c2 = b.m.C[2]
    w = await b.run(12)
    vals = await b.reads([C_(2)] * 16)
    want = [(c2 + min(max(k - 1, 0), 12)) & M32 for k in range(1, 17)]
    assert vals == want, f"COUNT_2 read on edges W+1..W+16 of a run of 12: {vals}, want {want}"
    await b.wait_done()

    # N ≥ 300,000：在 W+1、W+N、W+N+1 处读 RUN/BUSY，钉住“恰好 N 拍”
    for n, hi in ((300000, 0), (500001, 0xDEADBEEF), (333333, 0xFFFFFFFF)):
        b.ctx = f"long run N={n} (wdata[63:32]={hi:#x})"
        b.m.at(b.e)
        cov.note_run(b.m, n)
        before = b.m.copy_counts()
        w = await b.run(n, hi)
        await check_run_and_busy(b, w, n, f"N={n}")
        mid = w + n // 2
        await b.idle_until(mid)
        await b.check_counts()  # 运行中途的值（每次读 S(t−1)，逐沿推进）
        await b.idle_until(w + n - 1)
        await check_run_and_busy(b, w, n, f"N={n} at its end")   # W+N−1 与 W+N：仍为 1、1
        await check_run_and_busy(b, w, n, f"N={n} past its end")  # W+N+1 起：0
        await b.check_counts()
        b.m.at(b.e)
        for i in range(NCH):
            if (en >> i) & 1:
                exp = advance(before[0][i], before[1][i], before[2][i], P[i], D[i], n)
                assert (b.m.C[i], b.m.H[i], b.m.R[i]) == exp
            else:
                assert (b.m.C[i], b.m.H[i], b.m.R[i]) == (before[0][i], before[1][i], before[2][i])
        # 停住后计数保持
        await b.idle(5000)
        await b.check_counts()

    # 32 位的 N：N=0xFFFFFFFF 和 0x80000000（运行到中途后复位结束）
    for n, hi in ((0xFFFFFFFF, 0), (0x80000000, 0xFFFFFFFF)):
        b.ctx = f"N={n:#x} (32-bit), read mid-run, then reset"
        w = await b.run(n, hi)
        await check_run_and_busy(b, w, n, f"N={n:#x}")
        await b.idle(100000)
        await check_run_and_busy(b, w, n, f"N={n:#x} after 100k edges")
        await b.check_counts()
        await b.reset(3)
        await b.check_all()
        await b.config(P, D, en)

    cov.require(["n1", "n2", "n_ge_300k"])


# ============================================================================ FUNC_CLEAR
@cocotb.test()
async def test_func_clear(dut):
    """CLEAR 把 8 通道的 COUNT/HIGH_CYCLES/WRAPS 清零，PERIOD/DUTY/ENABLE 不变；不清时跨运行累加。"""
    b = await new_bench(dut)
    P = [1, 4, 0, 9, 2, 33, 1000, 5]
    D = [1, 2, 3, 0, 5, 33, 999, 0]
    en = 0xBF
    b.ctx = "setup"
    await b.config(P, D, en)

    # 跨运行累加
    total = 0
    for n in (1000, 1, 4567, 20000, 2):
        b.ctx = f"accumulate without CLEAR, run N={n}"
        await do_run(b, n)
        total += n
        b.m.at(b.e)
        assert b.m.R[0] == total and b.m.H[0] == total  # PERIOD=1、DUTY=1：每拍回 0、每拍为高
        assert b.m.C[2] == total and b.m.H[2] == 3       # PERIOD=0、DUTY=3
    b.m.at(b.e)
    assert all(b.m.H[i] or b.m.R[i] or b.m.C[i] for i in range(NCH) if (en >> i) & 1)

    # CLEAR（各种数据），然后读全部寄存器：计数为 0，配置不变
    for data in (0, 0xFFFFFFFFFFFFFFFF, 0x123456789ABCDEF0, 1):
        b.ctx = f"CLEAR with data {data:#x}"
        await b.write(CLEAR, data)
        await b.check_all()
        b.m.at(b.e)
        assert all(b.m.C[i] == 0 and b.m.H[i] == 0 and b.m.R[i] == 0 for i in range(NCH))
        assert b.m.P == P and b.m.D == D and b.m.enable == en
        b.ctx = f"run after CLEAR({data:#x})"
        await do_run(b, 777 + data % 1000)

    # CLEAR 后零间隔的读和 RUN
    b.ctx = "CLEAR then a COUNT read on the next edge"
    await b.write(CLEAR, 0)
    v = await b.read(C_(2))
    assert v == 0, f"COUNT_2 read on the edge after CLEAR = {v:#x}, want 0"
    await do_run(b, 50)
    b.ctx = "CLEAR then RUN on the next edge (run starts from 0)"
    await b.write(CLEAR, 0)
    await do_run(b, 31)
    b.m.at(b.e)
    assert b.m.C[2] == 31 and b.m.R[0] == 31
    # CLEAR 读出为 0；CLEAR 不影响 RUN/BUSY（空闲时）
    b.ctx = "CLEAR reads 0"
    await b.check_all()
    # 再累加一轮，确认清零后从 0 重新累加
    b.ctx = "accumulate again after CLEAR"
    await do_run(b, 12345)
    await do_run(b, 3)


# ============================================================================ FUNC_BUSY_WRITES
async def all_writes(b, rnd, tag):
    """对 RUN、CLEAR、ENABLE、PERIOD、DUTY 各写一次（运行中应全部被忽略）。"""
    i = rnd.randrange(NCH)
    j = rnd.randrange(NCH)
    seq = [(RUN, rnd.randint(1, 1000)), (CLEAR, rnd.randint(0, M64)), (ENABLE, rnd.randint(0, M32)),
           (P_(i), rnd.randint(0, 20)), (D_(j), rnd.randint(0, M32)), (RUN, 0), (ENABLE, 0)]
    rnd.shuffle(seq)
    for idx, data in seq:
        await b.write(idx, data)


@cocotb.test()
async def test_func_busy_writes(dut):
    """BUSY=1 时对 RUN、CLEAR、ENABLE、PERIOD、DUTY 的写全部被忽略；RUN=0 不启动运行。"""
    b = await new_bench(dut)
    rnd = random.Random(77)
    P = [5, 1, 0, 3, 100, 7, 2, 17]
    D = [2, 1, 9, 0, 50, 8, 1, 17]
    en = 0xEF
    await b.config(P, D, en)

    async def ref_after(n, extra=()):
        """没有运行中写时的参考结果：从当前模型状态出发，只做 RUN=N（再加窗口之后的写 extra）。"""
        b.m.at(b.e)
        r = PwmModel()
        r.P, r.D, r.enable = list(b.m.P), list(b.m.D), b.m.enable
        r.C, r.H, r.R = list(b.m.C), list(b.m.H), list(b.m.R)
        r.write(RUN, n)
        r.run_edges(n)
        for idx, data in extra:
            r.write(idx, data)
        return r

    # (1) 零间隔：RUN 写之后紧接着的写（沿 W+1 起），以及窗口最后一拍 W+N 的写；W+N+1 的写生效
    for n in (40, 200, 1):
        b.ctx = f"writes during a run of N={n}"
        ref = await ref_after(n, extra=[(P_(2), 77)])
        w = await b.run(n)
        if n > 1:
            await all_writes(b, rnd, "zero gap")        # 沿 W+1 … W+7
            await b.idle_until(w + n)
        await b.write(D_(1), 0xABCDE)                   # 沿 W+N：窗口最后一拍，被忽略
        assert b.e == w + n
        await b.write(P_(2), 77)                        # 沿 W+N+1：生效
        await b.check_all()
        b.m.at(b.e)
        got = (b.m.P, b.m.D, b.m.enable, b.m.C, b.m.H, b.m.R)
        want = (ref.P, ref.D, ref.enable, ref.C, ref.H, ref.R)
        assert got == want, f"N={n}: state after writes in the window differs from a run without them"
        await b.write(P_(2), P[2])

    # (2) RUN 在 W+N 被忽略，在 W+N+1 被接受
    b.ctx = "RUN at edge W+N (ignored) then at W+N+1 (accepted)"
    w = await b.run(30)
    await b.idle_until(w + 30)
    await b.write(RUN, 1000)        # 沿 W+30：忽略
    await b.write(RUN, 3)           # 沿 W+31：接受，新的 W'
    w2 = b.e
    v = await b.read(RUN)
    assert v == 3, f"RUN read on the edge after an accepted RUN=3 = {v}, want 3 (RUN=1000 at the last run edge must be ignored)"
    await b.wait_done()
    await b.check_counts()

    # (3) CLEAR 在 W+1 与 W+N 被忽略，在 W+N+1 生效
    b.ctx = "CLEAR during a run"
    w = await b.run(25)
    await b.write(CLEAR, 0)          # W+1
    await b.idle_until(w + 25)
    await b.write(CLEAR, 0)          # W+25：忽略
    await b.check_counts()           # 计数不为 0
    b.m.at(b.e)
    assert any(b.m.C[i] or b.m.H[i] or b.m.R[i] for i in range(NCH))
    await b.write(CLEAR, 0)
    await b.check_counts()

    # (4) RUN=0 不启动；低 32 位为 0 的 RUN 也不启动
    for data in (0, 0x500000000, 0xFFFFFFFF00000000):
        b.ctx = f"RUN write with data {data:#x} (low 32 bits 0)"
        await do_run(b, 9)
        await b.write(RUN, data)
        v = await b.read(BUSY)
        assert v == 0, f"BUSY after RUN={data:#x} = {v}, want 0"
        await b.check_all()
        await b.idle(1000)
        await b.check_counts()

    # (5) 长运行中随机时刻的写
    b.ctx = "random writes during a run of N=300000"
    ref = await ref_after(300000)
    w = await b.run(300000)
    for k in range(12):
        await b.idle_until(w + 10 + 24000 * k + rnd.randint(0, 20000))
        await all_writes(b, rnd, "long")
    await b.idle_until(w + 300000)
    await b.write(RUN, 5)            # 沿 W+N：被忽略
    await b.wait_done()
    await b.check_all()
    b.m.at(b.e)
    assert (b.m.C, b.m.H, b.m.R, b.m.P, b.m.D, b.m.enable) == (ref.C, ref.H, ref.R, ref.P, ref.D, ref.enable), \
        "N=300000: result with writes in the window differs from a run without them"


# ============================================================================ FUNC_REGS
UNMAPPED = [0x004, 0x005, 0x007, 0x0FF, 0x105, 0x106, 0x107, 0x10D, 0x13D, 0x13E, 0x13F, 0x140, 0x141,
            0x148, 0x1FF, 0x200, 0x0F8, 0x10000, 0x10001, 0x10003, 0x10100, 0x10102, 0x20100, 0x30100,
            0x20003, 0x30000, 0x3FFFF, 0x1FF00, 0x1FF05, 0x08100, 0x00500, 0x02100]


@cocotb.test()
async def test_func_regs(dut):
    """寄存器表：复位值 0；读写寄存器写什么读回什么（低 32 位）；只读和未映射的写无效；每次读一个 rvalid 脉冲，L=1。"""
    b = await new_bench(dut)
    rnd = random.Random(4242)

    b.ctx = "reset values"
    await b.check_all()
    await b.reads(UNMAPPED)

    # 读写寄存器：64 位随机数据，读回低 32 位
    b.ctx = "read/write registers"
    for rep in range(3):
        for i in range(NCH):
            await b.write(P_(i), rnd.randint(0, M64))
            await b.write(D_(i), rnd.randint(0, M64))
        await b.write(ENABLE, rnd.randint(0, M64) & ~0xFF)  # 不使能任何通道
        await b.check_all()
    for v in (0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF, 0x0000000100000100, 0xA5A5A500):
        await b.write(ENABLE, v)
        got = await b.read(ENABLE)
        assert got == v & M32, f"ENABLE wrote {v:#x}, read {got:#x}, want {v & M32:#x}"
    # ENABLE=0x1_0000_0100：读回 0x100，且没有通道使能
    b.ctx = "ENABLE=0x1_0000_0100: no channel enabled"
    await b.write(ENABLE, 0x100000100)
    for i in range(NCH):
        await b.write(P_(i), 3)
    await do_run(b, 10)
    b.m.at(b.e)
    assert all(c == 0 for c in b.m.C)

    # 只读寄存器的写被忽略（计数先跑成非零）
    b.ctx = "writes to read-only registers"
    await b.write(ENABLE, 0xFF)
    for i in range(NCH):
        await b.write(P_(i), [1, 7, 0, 3, 9, 2, 100, 5][i])
        await b.write(D_(i), [1, 3, 5, 0, 9, 9, 50, 2][i])
    await do_run(b, 1234)
    for i in range(NCH):
        for off in (OFF_COUNT, OFF_HIGH, OFF_WRAPS):
            await b.write(ch_reg(i, off), rnd.randint(0, M64))
    await b.write(BUSY, 1)
    await b.write(BUSY, 0xFFFFFFFFFFFFFFFF)
    await b.check_all()
    v = await b.read(BUSY)
    assert v == 0, f"BUSY after writing 1 to it = {v:#x}, want 0"

    # 未映射索引：写无效、读 0；18 位全部译码（别名不读也不写真寄存器）
    b.ctx = "unmapped indices"
    for idx in UNMAPPED:
        await b.write(idx, rnd.randint(1, M64) | 1)
    await b.check_all()
    await b.reads(UNMAPPED)
    v = await b.read(BUSY)
    assert v == 0, f"BUSY after writes to unmapped indices (0x10000 aliases RUN in 16 bits) = {v}, want 0"

    # 同一拍读和写同一个寄存器（R3）：读到写之前的值，写生效
    b.ctx = "read and write in the same cycle"
    for i in (0, 3):
        await b.tick(read=P_(i), write=(P_(i), 0x5000 + i))
        await b.drain()
        await b.reads([P_(i)])

    # 背靠背读 + 孤立读；每次读一个脉冲，L=1
    b.ctx = "back-to-back reads"
    idxs = [rnd.choice([RUN, BUSY, CLEAR, ENABLE] + [ch_reg(i, o) for i in range(NCH) for o in range(5)]
                       + UNMAPPED) for _ in range(200)]
    await b.reads(idxs)
    for idx in idxs[:20]:
        await b.read(idx)
        await b.idle(3)

    # 复位（R1）：运行中复位；复位中的读不应答、写不生效；之后全部为 0，PERIOD 复位值等价于 0
    b.ctx = "reset during a run, accesses during reset"
    await b.run(100000)
    await b.idle(500)
    b.rst_low = True
    dut.rst_n.value = 0
    await b.tick()
    await b.tick(read=P_(1))
    await b.tick(write=(P_(1), 3))
    await b.tick(write=(ENABLE, 0xFF))
    await b.tick(read=ENABLE)
    await b.tick(write=(RUN, 10))
    await b.tick()
    b.rst_low = False
    dut.rst_n.value = 1
    b.ctx = "after reset"
    await b.check_all()
    await b.reads(UNMAPPED[:8])
    await b.write(ENABLE, 0xFF)
    await do_run(b, 100)
    b.m.at(b.e)
    assert all(b.m.C[i] == 100 and b.m.R[i] == 0 for i in range(NCH))

    assert b.reads_done > 300
    bad = [lat for lat in b.latencies if lat != 0]
    assert not bad, f"read latency: {len(bad)} read(s) not answered on the edge after their sampling edge (L=1, spec R2): latencies {sorted(set(bad))}"
