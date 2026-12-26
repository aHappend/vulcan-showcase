"""CNT：32 位 Gray 码计数器（spec/architecture.md 第 3 节 CNT_VALUE/CNT_CLEAR/CNT_SET/CNT_STEP）。

一个测试 test_cnt：复位后读 0；从复位值、清零后、几个设置值（含跨最高位、跨回绕点）开始共 2,100 步，
每一步写 CNT_STEP（wdata 随机，含 0、全 1）后读 CNT_VALUE，与参考模型逐位比较，并检查与上一步（或段起点）
的读数恰好差一位；多数步进按“沿 t 写 CNT_STEP、沿 t+1 读 CNT_VALUE”（间隔 0 拍）驱动。
另查：清零、设置读回（高 32 位 wdata 忽略、读出高 32 位为 0）、读 CNT_VALUE/只写寄存器无副作用、
背靠背连续步进、设置/清零后紧跟步进。steps_checked = 通过上述两项检查的单步个数。
"""
import random

import cocotb

import gray_ref as ref
from gray_bench import Bench

TOP = "gray_conv"
METRICS = {}


@cocotb.test()
async def test_cnt(dut):
    ref.selfcheck()
    rng = random.Random(ref.SEED_SIM + 1)
    b = Bench(dut)
    await b.start()
    await b.reset()

    st = {"last": None, "steps": 0, "zero_gap": 0, "wraps": 0}

    def on_resp(tag, addr, value):
        if addr != ref.CNT_VALUE:
            return
        if tag is not None and tag[0] == "step":
            prev = st["last"]
            assert prev is not None, "测试自身错误：步进前没有读过 CNT_VALUE"
            diff = ref.popcount(prev ^ value)
            assert diff == 1, (
                f"步进 #{tag[1]}：CNT_VALUE 从 0x{prev:08x} 变为 0x{value:08x}，相差 {diff} 位，应恰好 1 位")
            assert value >> 32 == 0, f"CNT_VALUE[63:32] = 0x{value >> 32:x}，应为 0"
            st["steps"] += 1
            if tag[2]:
                st["zero_gap"] += 1
            if prev == 0x8000_0000 and value == 0:
                st["wraps"] += 1
        st["last"] = value

    b.on_response = on_resp

    def wdata():
        r = rng.random()
        if r < 0.05:
            return 0
        if r < 0.10:
            return ref.MASK64
        return rng.getrandbits(64)

    n = [0]

    async def steps(count):
        for _ in range(count):
            n[0] += 1
            k = n[0] % 8
            await b.write(ref.CNT_STEP, wdata())
            if k == 1:
                await b.idle(1, junk=(ref.CNT_STEP, rng.getrandbits(64)))  # 无写选通时总线上的 STEP 地址不算
                await b.read(ref.CNT_VALUE, tag=("step", n[0], False))
            elif k == 2:
                await b.read(ref.CNT_VALUE, tag=("step", n[0], True))
                await b.read(ref.CNT_VALUE)                                 # 连读：读无副作用
            elif k == 3:
                await b.read(ref.CNT_STEP)                                  # 读只写寄存器：0，无副作用
                await b.read(ref.CNT_VALUE, tag=("step", n[0], False))
            elif k == 4:
                await b.read(ref.CNT_SET)
                await b.read(ref.CNT_CLEAR)
                await b.read(ref.CNT_VALUE, tag=("step", n[0], False))
            elif k == 5:
                await b.read(ref.CNT_VALUE, tag=("step", n[0], True))
                await b.read(ref.B2G_OUT)
                await b.read(ref.CNT_VALUE)
            else:
                await b.read(ref.CNT_VALUE, tag=("step", n[0], True))

    # 复位后读 0（null 设计的全 0 也读对；下面的步进能失败）
    await b.read(ref.CNT_VALUE, expect=0)
    await b.read(ref.CNT_STEP, expect=0)
    await b.read(ref.CNT_CLEAR, expect=0)
    await b.read(ref.CNT_SET, expect=0)
    # A：从复位值 0 起 400 步
    await steps(400)
    # B：清零（wdata 随机）后 500 步
    await b.write(ref.CNT_CLEAR, rng.getrandbits(64))
    await b.read(ref.CNT_VALUE, expect=0)
    await steps(500)
    # C..F：设置值（按 Gray 码装入，wdata[63:32] 随机），读回与写入相同
    for setv, count in ((rng.getrandbits(32) | 1, 300),
                        (ref.gray(0x7FFF_FFE0, 32), 300),      # 跨二进制 0x7FFFFFFF -> 0x80000000
                        (ref.gray(0xFFFF_FFC0, 32), 200),      # 跨回绕点 0x80000000 -> 0x00000000
                        (rng.getrandbits(32), 300)):
        await b.write(ref.CNT_SET, (rng.getrandbits(32) << 32) | setv)
        await b.read(ref.CNT_VALUE, expect=setv)
        await steps(count)
    # G：再清零（wdata 全 1）后 100 步
    await b.write(ref.CNT_CLEAR, ref.MASK64)
    await b.read(ref.CNT_VALUE, expect=0)
    await steps(100)
    await b.flush()

    # 写 CNT_VALUE（只读）不起作用
    before = b.model.cnt.value()
    await b.write(ref.CNT_VALUE, rng.getrandbits(64))
    await b.read(ref.CNT_VALUE, expect=before)
    # 背靠背：连续 16 拍写 CNT_STEP，下一拍读
    for _ in range(16):
        await b.write(ref.CNT_STEP, rng.getrandbits(64))
    await b.read(ref.CNT_VALUE, expect=ref.gray((ref.bin_of_gray(before, 32) + 16) & ref.MASK32, 32))
    # 清零、步进、步进紧挨着，下一拍读 gray(2) = 3
    await b.write(ref.CNT_CLEAR, 0)
    await b.write(ref.CNT_STEP, 0)
    await b.write(ref.CNT_STEP, ref.MASK64)
    await b.read(ref.CNT_VALUE, expect=0x3)
    # 设置后紧跟一步：写 5（二进制 6）读回 5，步进后 gray(7) = 4
    await b.write(ref.CNT_SET, 0x5)
    await b.read(ref.CNT_VALUE, expect=0x5)
    await b.write(ref.CNT_SET, 0xFFFF_FFFF_0000_0005)
    await b.write(ref.CNT_STEP, 0)
    await b.read(ref.CNT_VALUE, expect=0x4)
    # 设置 0xFFFFFFFF（Gray，二进制 0xAAAAAAAA）读回，高 32 位读出为 0
    await b.write(ref.CNT_SET, ref.MASK64)
    await b.read(ref.CNT_VALUE, expect=0xFFFF_FFFF)
    await b.flush()

    assert st["steps"] == 2100, f"检查过的步进 {st['steps']} 步，应为 2100"
    assert st["wraps"] >= 1, "步进没有跨过回绕点 0x80000000 -> 0x00000000"
    assert st["zero_gap"] >= 1000, f"间隔 0 拍的步进后读只有 {st['zero_gap']} 次"
    METRICS["steps_checked"] = st["steps"]
    dut._log.info(f"steps_checked={st['steps']}，其中间隔 0 拍 {st['zero_gap']} 步，回绕 {st['wraps']} 次")
