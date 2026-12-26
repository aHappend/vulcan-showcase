"""ASIC_POWER 的负载（spec 7.2）：150 MHz（6.666 ns）时钟下经总线连续做随机 GCD，每次核对结果。

只经端口驱动和观察，不读内部信号：它要在交付版图的门级网表上单独运行（waves="saif"）。
每次 GCD = 写 A、写 B、写 CTRL 启动、每拍读 STATUS 直到 done、读 RESULT 并与 math.gcd 核对；不插空闲拍。
"""
import math
import random

import cocotb

from gcd_bench import Bus, POLL_LIMIT
from gcd_ref import REG_A, REG_B, REG_CTRL, REG_STATUS, REG_RESULT, ST_BUSY, ST_DONE

TOP = "gcd32"
METRICS = {}

N_OPS = 500


@cocotb.test()
async def test_asic_power(dut):
    rng = random.Random(0x9A11)
    bus = Bus(dut, period=6666, unit="ps")
    await bus.reset(4)
    done_ops = 0
    for i in range(N_OPS):
        A, B = rng.getrandbits(32), rng.getrandbits(32)
        c = f"[ASIC_POWER 第 {i} 次 A={A:#010x} B={B:#010x}]"
        await bus.write(REG_A, A, ctx=c)
        await bus.write(REG_B, B, ctx=c)
        await bus.write(REG_CTRL, 1, ctx=c)
        e0 = bus.edge
        while True:
            v = await bus.read(REG_STATUS, ctx=c)
            if bus.edge == e0 + 1:
                assert v == ST_BUSY, f"沿 E0+1 读 STATUS = {v:#x}，spec 5.3 要求 busy=1 done=0 {c}"
            if v == ST_DONE:
                break
            assert v == ST_BUSY, f"沿 E0+{bus.edge - e0} 读 STATUS = {v:#x}，只能是 0x1 或 0x2 {c}"
            assert bus.edge - e0 < POLL_LIMIT, f"启动后 {POLL_LIMIT} 拍内没有读到 done {c}"
        g = await bus.read(REG_RESULT, ctx=c)
        want = math.gcd(A, B)
        assert g == want, f"RESULT = {g:#x}，math.gcd = {want:#x} {c}"
        done_ops += 1
    METRICS["gcd_ops"] = done_ops
    dut._log.info(f"ASIC_POWER 负载：{done_ops} 次 GCD 全部核对通过，共 {bus.edge} 拍")
