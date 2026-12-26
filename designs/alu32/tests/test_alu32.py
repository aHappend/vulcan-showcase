"""alu32 的 FUNC、EDGE、REGMAP 测试（顶层 alu32，只经端口；场景在 alu_scenarios.py，见 notes/test-plan.md）。"""
import cocotb

from alu_scenarios import edge_scenario, func_scenario, regmap_scenario

TOP = "alu32"
METRICS = {}
FUNC_OPS = 1000000


@cocotb.test()
async def test_func(dut):
    """FUNC：1,000,000 次随机运算（10 种定义操作），每次写 OP_A、OP_B、OPCODE 后读 RESULT，逐位比对。"""
    await func_scenario(dut, FUNC_OPS, METRICS)


@cocotb.test()
async def test_edge(dut):
    """EDGE：边界运算表 edge_ops() 全部，加任意起点、任意长度的进位链，逐位比对。"""
    await edge_scenario(dut, METRICS)


@cocotb.test()
async def test_regmap(dut):
    """REGMAP：复位值、A-2/A-3、复位沿上的写、高位忽略、只读、18 位全译码、未定义操作码、rvalid 一拍、L 恒定且 1..4、背靠背。"""
    await regmap_scenario(dut, METRICS)
