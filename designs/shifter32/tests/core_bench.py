"""shifter32_core（u_core）的逐拍台架，只用端口 clk、a、b、shamt、op、result（RTL 和门级网表都适用）。

时钟 start_high=False：第 e 个上升沿在 t = (e - 1/2) * period。在下降沿驱动下一个上升沿要采样的输入；
到下一个下降沿时，刚过的沿 e 已把输入装进输入寄存器，并把沿 e-1 装入的输入的结果装进输出寄存器。
spec §6：沿 k 采样的输入，其结果在沿 k+1 被输出寄存器采样、沿 k+1 之后出现在 result 上。
所以沿 e 之后的下降沿上 result == f(沿 e-1 采样的输入)，从第 3 个沿起核对。
"""

from cocotb.clock import Clock
from cocotb.triggers import FallingEdge

from shifter_ref import OPS, shift


def op_name(op):
    return OPS[op] if op < 6 else f"undef{op}"


async def run_stream(dut, vectors, period, unit):
    """vectors：每拍一组 (a, b, shamt, op)。返回核对过的运算数。"""
    for name in ("a", "b", "shamt", "op"):
        getattr(dut, name).value = 0
    Clock(dut.clk, period, unit=unit).start(start_high=False)
    fe = FallingEdge(dut.clk)
    ha, hb, hs, ho, hr = dut.a, dut.b, dut.shamt, dut.op, dut.result
    prev = None  # 沿 e-1 采样的输入
    checked = 0
    e = 0
    # 头尾各一拍填充：第 1 个沿采样的填充不核对（spec §6：从第 3 个沿起核对），最后一组的结果在尾填充那拍出来
    for vec in [(0, 0, 0, 0)] + list(vectors) + [(0, 0, 0, 0)]:
        a, b, s, op = vec
        ha.value = a
        hb.value = b
        hs.value = s
        ho.value = op
        await fe
        e += 1
        if e >= 3:
            # 沿 e 之后：result 是沿 e-1 采样的那组输入的结果
            pa, pb, ps, pop = prev
            want = shift(pop, pa, pb, ps)
            v = hr.value
            if not v.is_resolvable:
                raise AssertionError(
                    f"edge {e}: result is {v} (not 0/1), want 0x{want:08x} for op={pop}({op_name(pop)}) "
                    f"shamt={ps} a=0x{pa:08x} b=0x{pb:08x} sampled at edge {e - 1}"
                )
            got = int(v)
            if got != want:
                raise AssertionError(
                    f"edge {e}: result 0x{got:08x}, want 0x{want:08x} = {op_name(pop)}(a=0x{pa:08x}, "
                    f"b=0x{pb:08x}, shamt={ps}) (op={pop}) whose inputs were sampled at edge {e - 1} "
                    f"(spec §6: one edge between the registers); inputs sampled at edge {e}: "
                    f"op={op} shamt={s} a=0x{a:08x} b=0x{b:08x}"
                )
            checked += 1
        prev = vec
    return checked
