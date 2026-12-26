"""ASIC_ENERGY：u_core 的随机运算负载（spec §7），在 RTL 上和交付 asic_flow 的门级网表上都能跑。

时钟 4 ns（250 MHz），每拍一组新随机输入：op 在 0..5 里均匀随机，shamt 0..31 均匀随机，a、b 32 位均匀随机；
6,000 次运算，每次都按 spec §6 的时序核对结果（沿 k 采样的输入，结果在沿 k+1 之后出现在 result 上）。
只用端口（门级网表的端口名与 RTL 相同），不读内部信号。开头只有 2 拍填充，结尾 1 拍。
METRICS["ops"] = 这个测试核对过的运算次数（asic_power 用它给出 energy_per_ops_j）。
"""

import random

import cocotb

from core_bench import run_stream

TOP = "shifter32_core"
METRICS = {}
ENERGY_SEED = 0x5EED_E4E6
N_OPS = 6000


@cocotb.test()
async def test_asic_energy(dut):
    rng = random.Random(ENERGY_SEED)
    vecs = [(rng.getrandbits(32), rng.getrandbits(32), rng.randrange(32), rng.randrange(6)) for _ in range(N_OPS)]
    checked = await run_stream(dut, vecs, 4, "ns")
    METRICS["ops"] = checked
    dut._log.info(f"{checked} operations checked at a 4 ns clock")
    assert checked == N_OPS, f"test bench error: checked {checked} of {N_OPS}"
