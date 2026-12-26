"""Builder 的快速自测（不是证据）：mul16s 在任意 LAT 下的流式正确性。"""
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, ReadOnly, FallingEdge

TOP = "mul16s"
EDGES = [-32768, 32767, 0, 1, -1, -2, 2, 16384, -16384, 12345, -12345]


def ref(a, b):
    return (a * b) & 0xFFFFFFFF


async def run(dut, stim, lat):
    """stim: 每拍 (rst, in_valid, a, b)。在下降沿驱动，上升沿后读取。"""
    hist = []     # 每个上升沿：被接收的 (a,b) 或 None
    errors = 0
    checked = 0
    for t, (r, v, a, b) in enumerate(stim):
        await FallingEdge(dut.clk)
        dut.rst.value = r
        dut.in_valid.value = v
        dut.a.value = a & 0xFFFF
        dut.b.value = b & 0xFFFF
        await RisingEdge(dut.clk)
        await ReadOnly()
        if r:
            hist = [None] * len(hist)   # 复位清掉流水线
            hist.append(None)
        else:
            hist.append((a, b) if v else None)
        # 期望：沿 k 被接收的值在沿 k+lat 后出现
        exp = hist[-1 - lat] if len(hist) > lat else None
        # 复位之后 lat 拍内不能出现复位前的数据：上面 hist 清零已覆盖
        ov = int(dut.out_valid.value)
        if exp is None:
            if ov != 0:
                errors += 1
                dut._log.error(f"t={t}: out_valid=1 unexpected")
        else:
            got = int(dut.p.value) & 0xFFFFFFFF
            if ov != 1 or got != ref(*exp):
                errors += 1
                if errors < 10:
                    dut._log.error(f"t={t}: a={exp[0]} b={exp[1]} ov={ov} p={got:#x} want={ref(*exp):#x}")
            checked += 1
    return errors, checked


@cocotb.test()
async def test_all(dut):
    cocotb.start_soon(Clock(dut.clk, 5, unit="ns").start())
    lat = int(dut.LAT.value)
    dut._log.info(f"LAT={lat}")
    rnd = random.Random(7)
    stim = [(1, 0, 0, 0)] * 3
    stim += [(0, 1, x, y) for x in EDGES for y in EDGES]
    for e in EDGES:
        for _ in range(200):
            r = rnd.randint(-32768, 32767)
            stim.append((0, 1, e, r))
            stim.append((0, 1, r, e))
    for _ in range(20000):
        stim.append((0, 1, rnd.randint(-32768, 32767), rnd.randint(-32768, 32767)))
    for i in range(5000):
        rr = 1 if rnd.random() < 0.01 else 0
        stim.append((rr, rnd.randint(0, 1), rnd.randint(-32768, 32767), rnd.randint(-32768, 32767)))
    # 复位第一次为 0 的沿上 in_valid=1
    stim += [(0, 1, 3, 5)] * 3 + [(1, 1, 7, 7)] * 2 + [(0, 1, -9, 11)] + [(0, 0, 0, 0)] * 8
    errors, checked = await run(dut, stim, lat)
    dut._log.info(f"checked {checked} results, errors {errors}")
    assert checked > 25000
    assert errors == 0
