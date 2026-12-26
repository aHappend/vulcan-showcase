"""诊断模块（不证明任何需求，测试名不对应需求 id）：与 test_alu32.py 同样的场景，但随机运算只 2 万次，
让 mutate 对存活者做逐端口波形比对（seen_at_ports）时波形小、内存够用。test_alu32.py 的 test_func 有约 400 万拍，
其波形比对曾把 mutant 作业的内存（465 到 936 MiB）用尽（[engine job]、[engine job]）。"""
import cocotb

from alu_scenarios import edge_scenario, func_scenario, regmap_scenario

TOP = "alu32"
METRICS = {}


@cocotb.test()
async def test_probe_func(dut):
    await func_scenario(dut, 20000, {})


@cocotb.test()
async def test_probe_edge(dut):
    await edge_scenario(dut, {})


@cocotb.test()
async def test_probe_regmap(dut):
    await regmap_scenario(dut, {})
