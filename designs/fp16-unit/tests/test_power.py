"""POWER 的负载：spec §9 的固定节奏，5,000 次运算（ADD、SUB、MUL 依次循环，§7 的分布，种子 0x647EC2F0）。
只经顶层端口、不读内部信号，所以在 RTL 和 asic_flow 的门级网表上都能跑。每次运算 10 拍：
拍 0 写 OPERANDS；拍 1 写 CONTROL（其后的沿是 §4 的沿 t）；拍 2–5 不访问；拍 6 读 STATUS（沿 t+5 采样，必须 0x2）；
拍 7 读 RESULT（逐位比对）；拍 8–9 不访问。"""

from collections import Counter

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer

from fp16_ref import cycle_ops, ref_fast, result_word, crosscheck, OPNAME, CATS

TOP = "fp16_unit"
METRICS = {}
N_OPS = 5000
SEED = 0x647EC2F0


def _dec(w):
    return (f"R={w & 0xFFFF:#06x} 标志={(w >> 16) & 0xF:#x} OPC={(w >> 24) & 7} "
            f"A={(w >> 32) & 0xFFFF:#06x} B={(w >> 48) & 0xFFFF:#06x}")


@cocotb.test()
async def test_power(dut):
    stim = cycle_ops(SEED, N_OPS)
    cats = Counter(s[3] for s in stim)
    dut._log.info(f"test_power：种子 {SEED:#x}，{N_OPS} 次，各类别 " + "，".join(f"{c}={cats[c]}" for c in CATS) +
                  "；每次运算 10 拍（2 写 2 读）")
    crosscheck([s[:3] for s in stim], 1, with_numpy=False)   # 整数实现与有理数实现一致
    want = []
    for op, a, b, _ in stim:
        r, f = ref_fast(op, a, b)
        want.append(result_word(op, a, b, r, f))

    Clock(dut.clk, 10, unit="ns").start()
    W, R, A, D, RN = dut.reg_write, dut.reg_read, dut.reg_addr, dut.reg_wdata, dut.rst_n
    V, Q = dut.reg_rvalid, dut.reg_rdata
    RN.value = 0
    W.value = 0
    R.value = 0
    A.value = 0
    D.value = 0
    await FallingEdge(dut.clk)
    await Timer(2, unit="ns")          # 输入在上升沿后 7 ns 改变
    await Timer(50, unit="ns")         # 复位 5 拍（5 个上升沿采样到 rst_n=0）
    RN.value = 1
    t10 = Timer(10, unit="ns")
    t40 = Timer(40, unit="ns")
    t20 = Timer(20, unit="ns")
    ok = 0
    for i, (op, a, b, _) in enumerate(stim):
        # 拍 0
        W.value = 1
        A.value = 1
        D.value = (b << 16) | a
        await t10
        # 拍 1
        A.value = 2
        D.value = op
        await t10
        # 拍 2–5
        W.value = 0
        await t40
        # 拍 6：读 STATUS
        R.value = 1
        A.value = 4
        await t10
        v = int(V.value)
        st = int(Q.value) if v else None
        # 拍 7：读 RESULT
        A.value = 3
        assert v == 1, f"第 {i} 次运算 {OPNAME[op]} A={a:#06x} B={b:#06x}：拍 6 读 STATUS 后一拍 reg_rvalid=0"
        assert st == 2, (f"第 {i} 次运算 {OPNAME[op]} A={a:#06x} B={b:#06x}：沿 t+5 采样的 STATUS 读到 {st:#x}，"
                         f"spec §4/§9 要求 0x2（BUSY=0 DONE=1 ERR=0）")
        await t10
        v = int(V.value)
        got = int(Q.value) if v else None
        # 拍 8–9
        R.value = 0
        assert v == 1, f"第 {i} 次运算 {OPNAME[op]} A={a:#06x} B={b:#06x}：拍 7 读 RESULT 后一拍 reg_rvalid=0"
        assert got == want[i], (f"第 {i} 次运算 {OPNAME[op]} A={a:#06x} B={b:#06x}：RESULT 读到 {got:#018x}"
                                f"（{_dec(got)}），参考模型期望 {want[i]:#018x}（{_dec(want[i])}）")
        ok += 1
        await t20
    METRICS["ops"] = ok
    dut._log.info(f"test_power：{ok} 次运算读到 DONE 且 RESULT 逐位相同，共 {ok * 10} 拍")
