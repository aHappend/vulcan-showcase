"""FUNC：经 softreg 总线写 x、读回 RESULT，与 r = math.isqrt(x)、rem = x - r*r 逐位相同。

输入（合同 FUNC）：0、1、4294967295；k = 0..65535 全部的 k*k-1（k>=1）、k*k、k*k+1；
50,000 个随机数（固定种子 20261225：一半 0..2^32-1 均匀；一半先均匀取位宽 w=1..32，
再在 [2^(w-1), 2^w-1] 内均匀取）。

每个值：沿 t0 写 X；空 17 拍；沿 t0+18 起读 STATUS，直到读到 done（busy 时继续读，最多 200 次）；
然后读 RESULT，与参考模型比较整个 64 位字（根在 [15:0]、余数在 [48:32]、其余位 0）。
本测试只判结果；busy/done 的逐沿时序归 test_status。台架对每个读还检查：恰好一个 rvalid、1023 拍内应答。
大规模运行：waves="none"、coverage=false。
"""

import random

import cocotb

from isqrt_bench import A_RESULT, A_STATUS, A_X, L, ref, result_word, start

METRICS = {}

SEED = 20261225
N_RANDOM = 50_000
MAX_POLLS = 200


def func_values():
    vals = [0, 1, 0xFFFFFFFF]
    for k in range(65536):
        if k >= 1:
            vals.append(k * k - 1)
        vals.append(k * k)
        vals.append(k * k + 1)
    rng = random.Random(SEED)
    for i in range(N_RANDOM):
        if i % 2 == 0:
            vals.append(rng.getrandbits(32))
        else:
            w = rng.randint(1, 32)
            vals.append(rng.randint(1 << (w - 1), (1 << w) - 1))
    return vals


@cocotb.test()
async def test_func(dut):
    bus = await start(dut, use_model=False)
    vals = func_values()
    assert len(vals) == 3 + 65535 + 2 * 65536 + N_RANDOM
    checked = 0
    for i, x in enumerate(vals):
        await bus.write(A_X, x)
        t0 = bus.edge
        await bus.idle(L)
        polls = 0
        while True:
            st, es = await bus.read(A_STATUS)
            polls += 1
            if st == 0x2:
                break
            assert st == 0x1, (
                f"值 #{i} x={x:#010x}：沿 {es}（t0+{es - t0}）读 STATUS={st:#x}，"
                f"既不是 busy(0x1) 也不是 done(0x2)")
            assert polls < MAX_POLLS, (
                f"值 #{i} x={x:#010x}：沿 t0={t0} 写入后读了 {polls} 次 STATUS 仍未 done（最后在沿 {es}）")
        got, er = await bus.read(A_RESULT)
        want = result_word(x)
        if got != want:
            r, rem = ref(x)
            raise AssertionError(
                f"值 #{i} x={x} ({x:#010x})：沿 {er}（t0+{er - t0}）读 RESULT={got:#018x}，"
                f"期望 {want:#018x}（根 {r:#x}、余数 {rem:#x}）；读到的根 {got & 0xFFFF:#x}、"
                f"余数 {(got >> 32) & 0x1FFFF:#x}、其余位 {got & ~((0x1FFFF << 32) | 0xFFFF) & ((1 << 64) - 1):#x}")
        checked += 1
    METRICS["values_checked"] = checked
    dut._log.info(f"values_checked={checked}，共 {bus.edge} 拍")
