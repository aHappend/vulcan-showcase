# RISC-V 寄存器堆

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-c46f16`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

32 个 32 位寄存器，两读一写，走 sky130hd 流程。

## 结果

| 项目 | 数值 |
|---|---|
| 上板 | 不在范围内（本单只到 compile） |
| ASIC | sky130hd，tt 角，时钟 7.5 ns：fmax 139.1 MHz · 53,235 µm² · 5,744 个单元 · 10.27 mW；交付布线有 max slew 违例 596 处、max cap 违例 31 处 |
| 变异测试 | 33 个变异体，抓到 31 个；交付时 2 个没抓到。报告写明两个都已核实与原设计等价，没有引用运行。 |
| RTL | 1 个文件，27 行 |
| 用时 | 有效 6 小时 17 分（墙钟 13 小时 26 分） |

## 没有达到的

- FMAX（核心要求）按约定下限交付：fmax_ports_mhz = 139.084，目标 >= 200，下限 >= 100
- 变异测试：交付时 2 个变异体没抓到。报告写明两个都已核实与原设计等价，没有引用运行。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC_RANDOM | 是 | 由对应测试证明 | 已证明 |
| FUNC_X0 | 是 | 由对应测试证明 | 已证明 |
| FUNC_BYPASS | 是 | 由对应测试证明 | 已证明 |
| FUNC_BACK2BACK | 是 | 由对应测试证明 | 已证明 |
| FUNC_RESET | 是 | 由对应测试证明 | 已证明 |
| LINT | 是 | lint.errors == 0 | 已证明 |
| TIMING_100 | 是 | asic_flow.worst_setup_slack_ns >= 0（固定），条件 clocks {"clk": 10}; route "detailed"，在 sky130hd 上 | 已证明 |
| HOLD | 是 | asic_flow.worst_hold_slack_ns >= 0（固定），条件 clocks {"clk": 10}; route "detailed"，在 sky130hd 上 | 已证明 |
| DRC | 是 | asic_flow.drc_violations == 0，条件 clocks {"clk": 10}; route "detailed"，在 sky130hd 上 | 已证明 |
| FMAX | 是 | asic_flow.fmax_ports_mhz >= 200（可降至 100），条件 clocks {"clk": 10}; route "detailed"，在 sky130hd 上 | 按约定下限 |
| AREA |  | asic_flow.area_um2 <= 80000（固定），条件 clocks {"clk": 10}; route "detailed"，在 sky130hd 上 | 已证明 |
| POWER | 是 | asic_flow.power_total_w <= 0.1（固定），条件 clocks {"clk": 10}; route "detailed"，在 sky130hd 上 | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC_RANDOM**：长随机读写序列下（随机 we、waddr、wdata、raddr1、raddr2，其中穿插复位），rdata1 和 rdata2 每一拍都与 Python 参考模型完全相同。
- **FUNC_X0**：x0 恒读 0：两个读口读 x0 都得 0；写 x0（包括同一拍又读 x0）不生效，也不旁路，之后读 x0 仍是 0，其他寄存器不受影响。
- **FUNC_BYPASS**：同一拍 we=1、rst_n=1、waddr 等于某个读口的地址且不为 0 时，该读口当拍给出 wdata（写优先旁路），两个读口同时读这个寄存器时都给 wdata；地址不同的读口和 we=0 时都给寄存器里的原值。
- **FUNC_BACK2BACK**：连续每拍都写（同一寄存器连写、轮流写不同寄存器、写满 x1 到 x31，每拍都读刚写过的寄存器），每拍的读出都与参考模型相同。
- **FUNC_RESET**：rst_n 是同步低有效复位：在时钟上升沿采到 rst_n=0 后，x1 到 x31 全部为 0；在这个沿到来之前，寄存器内容不变；复位沿上的写被忽略。
- **LINT**：RTL 在 lint（slang 加 Verilator -Wall）下没有错误。
- **TIMING_100**：在 sky130hd 的 tt 角下综合并详细布线后，时钟至少 100 MHz（周期不长于 10 ns）时 setup 余量不为负。
- **HOLD**：同一次详细布线中 hold 余量不为负。
- **DRC**：同一次详细布线后没有设计规则违例。
- **FMAX**：交付的那次详细布线在 tt 角下的 Fmax（端口路径也计入，fmax_ports_mhz）目标 200 MHz，最低接受 100 MHz。
- **AREA**：交付报告给出同一次详细布线的面积，包括单元面积 area_um2、core 面积、die 面积和单元数；单元面积不超过 80,000 µm²。
- **POWER**：交付报告给出同一次详细布线的功耗。门控检查是它的无向量总功耗，不超过 0.1 W。另外，这次布线的门级网表在随机读写负载 test_power 下仿真，用 asic_power 给出这个负载的功耗和每拍能量，并列出 annotated_share。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：3 个测试和参考模型文件。
- `bench/`：1 个文件。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
