"""regfile32 功能测试（合同 FUNC_RANDOM、FUNC_X0、FUNC_BYPASS、FUNC_BACK2BACK、FUNC_RESET）。

顶层 regfile32，只通过端口驱动和观察。参考模型与采样约定见 rf_model.py
（spec/architecture.md 第 3、4 节）：上升沿后驱动，下降沿比较，每拍比较一次，
第一次复位沿之前不比较。
"""

import random

import cocotb

from rf_model import MASK32, Driver

TOP = "regfile32"

SPECIAL = [0x00000000, 0xFFFFFFFF, 0xAAAAAAAA, 0x55555555, 0x80000000, 0x00000001,
           0x7FFFFFFF, 0xFFFFFFFE]


def distinct_values(rng, avoid=()):
    """x1..x31 各一个非 0、非全 1、互不相同的值（index 0 不用）。"""
    vals = [0]
    seen = set(avoid) | {0, MASK32}
    while len(vals) < 32:
        v = rng.getrandbits(32)
        if v not in seen:
            seen.add(v)
            vals.append(v)
    return vals


# ---------------------------------------------------------------- FUNC_RANDOM
@cocotb.test()
async def test_func_random(dut):
    """≥30,000 拍随机读写，穿插复位；地址偏向同址读写、x0 和少数热点寄存器。"""
    rng = random.Random(0x5EED_F00D)
    d = Driver(dut, name="func_random")
    await d.initial_reset()

    N = 40000
    hot = [1, 2, 31, 16]
    stats = dict(byp1=0, byp2=0, byp_both=0, wx0=0, wx0_rx0=0, rx0=0, rst=0,
                 rst_we_same=0, we_cycles=0, raw_prev=0)
    prev_waddr = None
    rst_left = 0

    def pick_addr():
        r = rng.random()
        if r < 0.10:
            return 0
        if r < 0.40:
            return rng.choice(hot)
        return rng.randrange(32)

    for c in range(N):
        # 复位：平均约每 600 拍一次，持续 1..3 拍，复位拍里照样给随机写读
        if rst_left == 0 and rng.random() < 1 / 600:
            rst_left = rng.randint(1, 3)
        rst_n = 0 if rst_left > 0 else 1
        if rst_left > 0:
            rst_left -= 1

        we = 1 if rng.random() < 0.6 else 0
        waddr = pick_addr()
        r = rng.random()
        if r < 0.15:
            wdata = rng.choice(SPECIAL)
        else:
            wdata = rng.getrandbits(32)

        def pick_raddr():
            x = rng.random()
            if x < 0.30:
                return waddr                      # 同址读写
            if x < 0.40 and prev_waddr is not None:
                return prev_waddr                 # 读上一拍写的
            if x < 0.50:
                return 0
            return pick_addr()

        raddr1 = pick_raddr()
        raddr2 = raddr1 if rng.random() < 0.15 else pick_raddr()

        if we and rst_n and waddr != 0:
            stats["we_cycles"] += 1
            if raddr1 == waddr:
                stats["byp1"] += 1
            if raddr2 == waddr:
                stats["byp2"] += 1
            if raddr1 == waddr and raddr2 == waddr:
                stats["byp_both"] += 1
        if we and waddr == 0:
            stats["wx0"] += 1
            if raddr1 == 0 or raddr2 == 0:
                stats["wx0_rx0"] += 1
        if raddr1 == 0 or raddr2 == 0:
            stats["rx0"] += 1
        if not rst_n:
            stats["rst"] += 1
            if we and waddr != 0 and (raddr1 == waddr or raddr2 == waddr):
                stats["rst_we_same"] += 1
        if prev_waddr is not None and (raddr1 == prev_waddr or raddr2 == prev_waddr):
            stats["raw_prev"] += 1

        await d.step(we=we, waddr=waddr, wdata=wdata, raddr1=raddr1, raddr2=raddr2,
                     rst_n=rst_n, tag=f" 随机第 {c} 步")
        prev_waddr = waddr if (we and rst_n) else None

    dut._log.info(f"func_random: {N} 拍，比较 {d.compares} 次（非 0 期望 {d.nonzero_checks}），统计 {stats}")
    # 激励自查：确保边界事件真的出现过足够多次
    assert d.cycle >= 30000, f"只跑了 {d.cycle} 拍，要求 ≥ 30000"
    assert stats["byp1"] >= 1000 and stats["byp2"] >= 1000, f"同址旁路次数不足: {stats}"
    assert stats["byp_both"] >= 300, f"双口同址旁路次数不足: {stats}"
    assert stats["wx0_rx0"] >= 300, f"写 x0 同拍读 x0 次数不足: {stats}"
    assert stats["rst"] >= 50 and stats["rst_we_same"] >= 5, f"复位次数或复位拍同址写读不足: {stats}"
    assert d.nonzero_checks >= 30000, f"非 0 期望的比较只有 {d.nonzero_checks} 次"


# ---------------------------------------------------------------- FUNC_X0
@cocotb.test()
async def test_func_x0(dut):
    """读 x0 恒 0；写 x0（含同拍读 x0）不生效、不旁路，其他寄存器不受影响。"""
    rng = random.Random(0x0000_0000_C0DE)
    d = Driver(dut, name="func_x0")
    await d.initial_reset()

    # 复位后两口读 x0：0
    await d.step(raddr1=0, raddr2=0, want1=0, want2=0, tag=" 复位后读 x0")

    vals = distinct_values(rng)
    await d.fill(vals)
    await d.readback_all(tag=" 写 x0 前读回")

    # 写 x0 同拍两口都读 x0：都 0，不旁路
    for wd in [0xFFFFFFFF, 0xDEADBEEF, 0x00000001, 0x80000000, 0xAAAAAAAA]:
        await d.step(we=1, waddr=0, wdata=wd, raddr1=0, raddr2=0, want1=0, want2=0,
                     tag=f" 写 x0={wd:#x} 两口读 x0")
    # 写 x0，一口读 x0，另一口读其他寄存器（原值，且不是 wdata）
    for k in range(1, 32):
        wd = (~vals[k]) & MASK32
        await d.step(we=1, waddr=0, wdata=wd, raddr1=0, raddr2=k, want1=0, want2=vals[k],
                     tag=f" 写 x0 读口1=x0 读口2=x{k}")
        await d.step(we=1, waddr=0, wdata=wd, raddr1=k, raddr2=0, want1=vals[k], want2=0,
                     tag=f" 写 x0 读口1=x{k} 读口2=x0")
    # 连续写 x0 全 1 若干拍，再在 we=0 下读 x0
    for _ in range(8):
        await d.step(we=1, waddr=0, wdata=0xFFFFFFFF, raddr1=0, raddr2=0, want1=0, want2=0,
                     tag=" 连写 x0 全 1")
    await d.step(raddr1=0, raddr2=0, want1=0, want2=0, tag=" 写 x0 后 we=0 读 x0")
    # 之后读 x0 仍为 0，x1..x31 全部不变（字面检查）
    for i in range(16):
        a, b = 2 * i, 2 * i + 1
        await d.step(raddr1=a, raddr2=b, want1=(0 if a == 0 else vals[a]), want2=vals[b],
                     tag=" 写 x0 后读回")
    # 写 x0 之后，正常写一个寄存器仍有效（且读 x0 时不受这次写影响）
    await d.step(we=1, waddr=7, wdata=0x12345678, raddr1=0, raddr2=7, want1=0, want2=0x12345678,
                 tag=" 写 x7 读 x0 / x7")
    await d.step(raddr1=7, raddr2=0, want1=0x12345678, want2=0, tag=" 读回 x7")
    assert d.nonzero_checks >= 60, f"非 0 比较只有 {d.nonzero_checks} 次"


# ---------------------------------------------------------------- FUNC_BYPASS
@cocotb.test()
async def test_func_bypass(dut):
    """写优先旁路：单口同址（口 1、口 2）、双口同址给 wdata；异址和 we=0 给原值；
    rst_n=0 那拍不旁路；遍历 x1..x31。"""
    rng = random.Random(0xB1BA55)
    d = Driver(dut, name="func_bypass")
    await d.initial_reset()

    vals = distinct_values(rng)
    await d.fill(vals)
    R = list(vals)
    for i in range(1, 32):
        j = (i + 7) % 32              # 另一口的地址（≠ i，可能是 0）
        if j == i:
            j = (i + 1) % 32
        oj = 0 if j == 0 else R[j]
        # 1) we=0、口 1 和口 2 都读 x_i，同时 waddr=i、wdata 是新值：给原值
        n0 = rng.getrandbits(32) | 1
        while n0 == R[i]:
            n0 = rng.getrandbits(32) | 1
        await d.step(we=0, waddr=i, wdata=n0, raddr1=i, raddr2=i, want1=R[i], want2=R[i],
                     tag=f" x{i} we=0 同址给原值")
        # 2) 口 1 同址旁路，口 2 异址给原值
        n1 = rng.getrandbits(32)
        while n1 in (R[i], oj):
            n1 = rng.getrandbits(32)
        await d.step(we=1, waddr=i, wdata=n1, raddr1=i, raddr2=j, want1=n1, want2=oj,
                     tag=f" x{i} 口1 旁路")
        R[i] = n1
        # 3) 口 2 同址旁路，口 1 异址给原值
        n2 = rng.getrandbits(32)
        while n2 in (R[i], oj):
            n2 = rng.getrandbits(32)
        await d.step(we=1, waddr=i, wdata=n2, raddr1=j, raddr2=i, want1=oj, want2=n2,
                     tag=f" x{i} 口2 旁路")
        R[i] = n2
        # 4) 双口同址旁路
        n3 = rng.getrandbits(32)
        while n3 == R[i]:
            n3 = rng.getrandbits(32)
        await d.step(we=1, waddr=i, wdata=n3, raddr1=i, raddr2=i, want1=n3, want2=n3,
                     tag=f" x{i} 双口旁路")
        R[i] = n3
        # 5) 写别的寄存器 k，读 x_i 两口：原值（刚写进的 n3）
        k = 1 + (i % 31)
        if k == i:
            k = 1 + ((i + 1) % 31)
        nk = rng.getrandbits(32)
        while nk == R[i]:
            nk = rng.getrandbits(32)
        await d.step(we=1, waddr=k, wdata=nk, raddr1=i, raddr2=i, want1=R[i], want2=R[i],
                     tag=f" x{i} 异址写 x{k} 读原值")
        R[k] = nk
    # 读回全部
    for i in range(16):
        a, b = 2 * i, 2 * i + 1
        await d.step(raddr1=a, raddr2=b, want1=(0 if a == 0 else R[a]), want2=R[b], tag=" 旁路后读回")

    # 6) rst_n=0 那一拍不旁路：先写 x_i，下一拍 rst_n=0、we=1、waddr=i、两口读 x_i → 原值
    for i in range(1, 32):
        old = rng.getrandbits(32) | 0x10
        new = (~old) & MASK32
        await d.step(we=1, waddr=i, wdata=old, raddr1=i, raddr2=0, want1=old, want2=0,
                     tag=f" x{i} 复位前写")
        await d.step(we=1, waddr=i, wdata=new, raddr1=i, raddr2=i, rst_n=0, want1=old, want2=old,
                     tag=f" x{i} rst_n=0 不旁路")
        await d.step(raddr1=i, raddr2=i, want1=0, want2=0, tag=f" x{i} 复位后为 0")
    assert d.nonzero_checks >= 200, f"非 0 比较只有 {d.nonzero_checks} 次"


# ---------------------------------------------------------------- FUNC_BACK2BACK
@cocotb.test()
async def test_func_back2back(dut):
    """连续每拍写：同一寄存器连写、轮流写不同寄存器、连续 31 拍写满 x1..x31；
    每拍口 1 读本拍写的寄存器、口 2 读上一拍写的寄存器。"""
    rng = random.Random(0xB2B)
    d = Driver(dut, name="func_back2back")
    await d.initial_reset()

    prev = [0]

    async def w(addr, data, tag, r2=None):
        """写 addr，口 1 读 addr（旁路），口 2 读上一拍写的（或给定）寄存器。"""
        ra2 = prev[0] if r2 is None else r2
        await d.step(we=1, waddr=addr, wdata=data, raddr1=addr, raddr2=ra2, tag=tag)
        prev[0] = addr

    # 1) 同一寄存器连写 24 拍（x1、x17、x31），然后写别的寄存器并读它两拍
    for r in (1, 17, 31):
        last = None
        for t in range(24):
            last = rng.getrandbits(32)
            await w(r, last, f" x{r} 连写第 {t} 拍")
        other = 2 if r != 2 else 3
        await d.step(we=1, waddr=other, wdata=(~last) & MASK32, raddr1=r, raddr2=other,
                     want1=last, tag=f" x{r} 连写后读最后值")
        prev[0] = other
        await d.step(raddr1=r, raddr2=r, want1=last, want2=last, tag=f" x{r} 连写后 we=0 读")

    # 2) 两个寄存器轮流写（ping-pong）
    for (a, b) in ((3, 4), (30, 1), (5, 21)):
        for t in range(20):
            await w(a if t % 2 == 0 else b, rng.getrandbits(32), f" 轮流写 x{a}/x{b} 第 {t} 拍")
    # 3) 循环写 x1..x31 三遍，再随机排列
    for rep in range(3):
        for i in range(1, 32):
            await w(i, rng.getrandbits(32), f" 循环写第 {rep} 遍 x{i}")
    # 4) 连续 31 拍写满 x1..x31（升序、降序、随机排列），每次写满后 we=0 读回全部
    orders = [list(range(1, 32)), list(range(31, 0, -1))]
    perm = list(range(1, 32))
    rng.shuffle(perm)
    orders.append(perm)
    for oi, order in enumerate(orders):
        for i in order:
            await w(i, rng.getrandbits(32), f" 写满 {oi} x{i}")
        await d.readback_all(tag=f" 写满 {oi} 后读回")
    # 5) 写满的同时读回：每拍写 x_i，口 2 读一个更早写的寄存器
    for i in range(1, 32):
        await w(i, rng.getrandbits(32), f" 写满并读旧 x{i}", r2=(i + 15) % 32)
    # 6) 长段每拍都写：2000 拍随机地址（含 x0）
    for t in range(2000):
        a = rng.randrange(32)
        ra2 = prev[0] if rng.random() < 0.7 else rng.randrange(32)
        await d.step(we=1, waddr=a, wdata=rng.getrandbits(32), raddr1=a, raddr2=ra2,
                     tag=f" 长段连写第 {t} 拍")
        prev[0] = a
    await d.readback_all(tag=" 长段后读回")
    assert d.nonzero_checks >= 2000, f"非 0 比较只有 {d.nonzero_checks} 次"


# ---------------------------------------------------------------- FUNC_RESET
@cocotb.test()
async def test_func_reset(dut):
    """同步低有效复位：rst_n=0 那拍读出原值（内容未变），复位沿后 x1..x31 全 0；
    复位沿上的写被忽略；复位后正常写读；连续多拍复位。"""
    rng = random.Random(0x4E5E7)
    d = Driver(dut, name="func_reset")
    await d.initial_reset()
    # 复位后 x1..x31 全 0（读 x0 也 0）
    for i in range(16):
        await d.step(raddr1=2 * i, raddr2=2 * i + 1, want1=0, want2=0, tag=" 初次复位后全 0")

    # 16 轮：写满非 0 值 → rst_n=0 那拍（we=1 写某个寄存器）两口读一对寄存器得原值 →
    # 复位沿后读回全 0、被写的寄存器也是 0
    for rnd in range(16):
        vals = distinct_values(rng)
        await d.fill(vals, tag=f" 第 {rnd} 轮写满")
        a = 2 * rnd if rnd > 0 else 31       # 本轮 rst_n=0 拍读的一对：覆盖 x1..x31
        b = 2 * rnd + 1
        wr = rng.randrange(1, 32)            # 复位沿上同时写的寄存器
        wd = (~vals[wr]) & MASK32
        # 复位沿之前一拍：rst_n=1、we=0，读这一对，内容不变
        await d.step(raddr1=a, raddr2=b, want1=vals[a], want2=vals[b], tag=f" 第 {rnd} 轮复位前一拍")
        # rst_n=0 那一拍：读出原值（复位还没发生，也不旁路）
        await d.step(we=1, waddr=wr, wdata=wd, raddr1=a, raddr2=b, rst_n=0,
                     want1=vals[a], want2=vals[b], tag=f" 第 {rnd} 轮 rst_n=0 拍读原值")
        # 复位沿后：先读被写的寄存器（复位沿上的写被忽略 → 0）
        await d.step(raddr1=wr, raddr2=0, want1=0, want2=0, tag=f" 第 {rnd} 轮复位沿写 x{wr} 被忽略")
        for i in range(16):
            await d.step(raddr1=2 * i, raddr2=2 * i + 1, want1=0, want2=0, tag=f" 第 {rnd} 轮复位后全 0")

    # rst_n=0 那拍旁路被禁止：写的寄存器正是读的寄存器
    vals = distinct_values(rng)
    await d.fill(vals, tag=" 同址复位写满")
    await d.step(we=1, waddr=9, wdata=0xCAFEF00D, raddr1=9, raddr2=9, rst_n=0,
                 want1=vals[9], want2=vals[9], tag=" rst_n=0 同址写不旁路")
    await d.step(raddr1=9, raddr2=0, want1=0, want2=0, tag=" 同址复位沿写被忽略")

    # 复位后正常写读：复位后第一拍就写（旁路）、下一拍读到
    await d.reset(1)
    await d.step(we=1, waddr=12, wdata=0x0BADC0DE, raddr1=12, raddr2=13, want1=0x0BADC0DE, want2=0,
                 tag=" 复位后第一拍写")
    await d.step(we=1, waddr=13, wdata=0x600DF00D, raddr1=12, raddr2=13, want1=0x0BADC0DE,
                 want2=0x600DF00D, tag=" 复位后第二拍写")
    await d.step(raddr1=13, raddr2=12, want1=0x600DF00D, want2=0x0BADC0DE, tag=" 复位后读回")

    # 连续多拍复位（3 拍），每拍都写非 0 值：rst_n=0 第 2、3 拍读出 0（已清、不旁路）
    vals = distinct_values(rng)
    await d.fill(vals, tag=" 多拍复位前写满")
    await d.step(we=1, waddr=5, wdata=0xFFFFFFFF, raddr1=5, raddr2=6, rst_n=0,
                 want1=vals[5], want2=vals[6], tag=" 多拍复位第 1 拍")
    await d.step(we=1, waddr=5, wdata=0xFFFFFFFF, raddr1=5, raddr2=6, rst_n=0,
                 want1=0, want2=0, tag=" 多拍复位第 2 拍")
    await d.step(we=1, waddr=6, wdata=0xFFFFFFFF, raddr1=5, raddr2=6, rst_n=0,
                 want1=0, want2=0, tag=" 多拍复位第 3 拍")
    for i in range(16):
        await d.step(raddr1=2 * i, raddr2=2 * i + 1, want1=0, want2=0, tag=" 多拍复位后全 0")
    # 复位后仍能正常写满并读回
    vals = distinct_values(rng)
    await d.fill(vals, tag=" 复位后再写满")
    for i in range(16):
        a, b = 2 * i, 2 * i + 1
        await d.step(raddr1=a, raddr2=b, want1=(0 if a == 0 else vals[a]), want2=vals[b],
                     tag=" 复位后再写满读回")
    assert d.nonzero_checks >= 100, f"非 0 比较只有 {d.nonzero_checks} 次"
