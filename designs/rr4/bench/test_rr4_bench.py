# Builder 自测：rr4 与第 4 节参考模型逐拍比对（不证明任何需求）
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge, FallingEdge

TOP = "rr4"


class Model:
    def __init__(self):
        self.p = 0

    def grant(self, rst, req):
        if rst or req == 0:
            return 0, None
        for j in range(4):
            k = (self.p + j) % 4
            if (req >> k) & 1:
                return 1 << k, k
        return 0, None

    def step(self, rst, req):
        g, k = self.grant(rst, req)
        if rst:
            self.p = 0
        elif k is not None:
            self.p = (k + 1) % 4


async def run_seq(dut, seq, m, w, first, stats):
    for rst, req in seq:
        dut.rst.value = rst
        dut.req.value = req
        await FallingEdge(dut.clk)
        g = int(dut.grant.value)
        exp, _ = m.grant(rst, req)
        assert g == exp, f"rst={rst} req={req:04b} p={m.p} grant={g:04b} exp={exp:04b}"
        # 性质
        assert g & (g - 1) == 0
        assert g & ~req & 0xF == 0
        if not rst and req:
            assert g != 0
            if first[0]:
                assert g == req & -req
        if rst:
            assert g == 0
        for i in range(4):
            if not rst and (req >> i) & 1 and w[i] == 3:
                assert (g >> i) & 1, f"FAIR i={i}"
                stats["tight"] += 1
        await RisingEdge(dut.clk)
        m.step(rst, req)
        for i in range(4):
            if rst:
                w[i] = 0
            elif (req >> i) & 1 and not (g >> i) & 1:
                w[i] += 1
            else:
                w[i] = 0
        if rst:
            first[0] = True
        elif req:
            first[0] = False


@cocotb.test()
async def test_bench(dut):
    cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())
    m = Model()
    w = [0] * 4
    first = [True]
    stats = {"tight": 0}
    dut.rst.value = 1
    dut.req.value = 0
    await RisingEdge(dut.clk)
    seq = [(1, 0), (1, 0xF)]
    for i in range(4):
        seq += [(0, 1 << i)] * 6
    seq += [(0, 0xF)] * 10 + [(0, 0)] * 3 + [(0, 0xF)] * 5
    seq += [(0, 0x2), (0, 0xF), (0, 0xF), (0, 0xF), (0, 0xF)]  # p=2 后 1 号等满 4 拍
    seq += [(0, 0x6), (0, 0x4), (0, 0x9)]
    seq += [(0, 0xF), (0, 0xF), (1, 0xC), (0, 0xC), (0, 0xF)]
    rnd = random.Random(1)
    for _ in range(5000):
        seq.append((1 if rnd.random() < 0.01 else 0, rnd.randrange(16)))
    await run_seq(dut, seq, m, w, first, stats)
    assert stats["tight"] > 0
    dut._log.info(f"tight-bound hits: {stats['tight']}")
