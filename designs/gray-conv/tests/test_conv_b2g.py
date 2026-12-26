"""CONV_B2G：64 位二进制转 Gray 码，20,000 个随机值（gray_ref.random_b2g_values()，与板测 B2G_* 组同一批）。

每个随机值都按“沿 t 写 B2G_IN、沿 t+1 读 B2G_OUT”（间隔 0 拍）驱动并与参考模型逐位比较；
另外穿插读回 B2G_IN、连读两次 B2G_OUT、写 G2B_IN 不影响 B2G_OUT。
values_checked = B2G_OUT 读数与参考模型相同的随机值个数（边界值不在其中）。
"""
import cocotb

import gray_ref as ref
from gray_bench import Bench

TOP = "gray_conv"
METRICS = {}


@cocotb.test()
async def test_conv_b2g(dut):
    ref.selfcheck()
    values = ref.random_b2g_values()
    assert len(values) == ref.N_RANDOM == 20000
    b = Bench(dut)
    await b.start()
    await b.reset()
    # 复位后的值（常数设计也会读对，和下面能失败的检查放在同一测试里）
    await b.read(ref.B2G_OUT, expect=0)
    await b.read(ref.B2G_IN, expect=0)
    await b.read(ref.ID, expect=ref.ID_VALUE)

    checked = set()
    zero_gap = set()

    def on_resp(tag, addr, value):
        if tag is not None and tag[0] == "b2g":
            checked.add(tag[1])
            if tag[2]:
                zero_gap.add(tag[1])

    b.on_response = on_resp
    for i, v in enumerate(values):
        kind = i % 4
        await b.write(ref.B2G_IN, v)
        # 每个随机值的第一次 B2G_OUT 读都紧跟写入（间隔 0 拍）
        await b.read(ref.B2G_OUT, tag=("b2g", i, True))
        if kind == 1:
            await b.read(ref.B2G_IN)                      # 读回输入，背靠背读
        elif kind == 2:
            await b.read(ref.B2G_OUT, tag=("b2g", i, False))   # 连读同一结果，读无副作用
        elif kind == 3 and i % 100 == 3:
            await b.write(ref.G2B_IN, values[(i + 1) % len(values)])   # 另一种转换的输入不影响 B2G_OUT
            await b.idle(1 + (i // 100) % 3)
            await b.read(ref.B2G_OUT, tag=("b2g", i, False))
    await b.flush()
    assert len(checked) == len(values), f"只检查到 {len(checked)} 个随机值的 B2G_OUT，应为 {len(values)}"
    assert len(zero_gap) == len(values), f"间隔 0 拍的写后读只覆盖 {len(zero_gap)} 个随机值，应为 {len(values)}"
    METRICS["values_checked"] = len(checked)
    dut._log.info(f"values_checked={len(checked)}（全部按沿 t 写、沿 t+1 读），读应答共 {b.responses} 个")
