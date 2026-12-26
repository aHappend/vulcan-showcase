# 半精度浮点单元

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261226-647ec2`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

IEEE 754 半精度浮点加、减、乘，既上板也走 sky130hd。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 102,717 / 102,717 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 365.7 ALM · 0 M20K · 1 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +5.842 ns |
| ASIC | sky130hd，tt 角，时钟 10.0 ns：fmax 148.0 MHz · 25,294 µm² · 2,493 个单元 · 2.89 mW；交付布线有 max slew 违例 54 处、max cap 违例 2 处 |
| 变异测试 | 337 个变异体，抓到 283 个；交付时 54 个没抓到（之后又跑了 2 次）。报告没有对它们下结论。 |
| RTL | 2 个文件，413 行 |
| 用时 | 有效 3 小时 45 分（墙钟 4 小时 2 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 54 个变异体没抓到。报告没有对它们下结论。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.191 ns | +0.038 ns | +0.206 ns | +0.258 ns |
| 慢速，0 °C | +0.105 ns | +0.017 ns | +0.553 ns | +0.246 ns |
| 快速，100 °C | +0.236 ns | +0.013 ns | +0.988 ns | +0.164 ns |
| 快速，0 °C | +0.221 ns | +0.010 ns | +1.230 ns | +0.143 ns |

本设计自身路径：建立 +5.842 ns，保持 +0.017 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| EDGE | 是 | simulate.ops:EDGE >= 2700（固定） | 已证明 |
| RAND_ADD | 是 | simulate.ops:RAND_ADD >= 1000000（固定） | 已证明 |
| RAND_SUB | 是 | simulate.ops:RAND_SUB >= 1000000（固定） | 已证明 |
| RAND_MUL | 是 | simulate.ops:RAND_MUL >= 1000000（固定） | 已证明 |
| REGS | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| FPGA_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| FPGA_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0，在 longspeak-a10 上 | 已证明 |
| BOARD_COUNT | 是 | board_check.vector_groups_can_fail >= 102700（固定），在 longspeak-a10 上 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0，在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| ASIC_SETUP | 是 | asic_flow.worst_setup_slack_ns >= 0（固定），条件 clocks {"clk": 10}; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_HOLD | 是 | asic_flow.worst_hold_slack_ns >= 0（固定），条件 clocks {"clk": 10}; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_DRC | 是 | asic_flow.drc_violations == 0，条件 clocks {"clk": 10}; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_FMAX |  | asic_flow.fmax_mhz >= 100（固定），条件 clocks {"clk": 10}; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_AREA | 是 | asic_flow.area_um2 > 0（固定），条件 clocks {"clk": 10}; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_POWER | 是 | asic_flow.power_total_w > 0（固定），条件 clocks {"clk": 10}; route "detailed"，在 sky130hd 上 | 已证明 |
| POWER | 是 | asic_power.energy_per_ops_j > 0（固定），在 sky130hd 上 | 已证明 |

<details><summary>合同要求原文</summary>

- **EDGE**：合同列出的 30 个边界值的每个有序对 × 加减乘三种运算（2,700 次）加上合同列出的全部定向用例，结果和四个异常标志都与 Python 参考模型逐位相同，经 softreg 寄存器总线在顶层仿真。
- **RAND_ADD**：加法：至少 100 万组随机操作数，结果和标志与 Python 参考模型逐位相同，经寄存器总线在顶层仿真。
- **RAND_SUB**：减法：至少 100 万组随机操作数，结果和标志与 Python 参考模型逐位相同，经寄存器总线在顶层仿真。
- **RAND_MUL**：乘法：至少 100 万组随机操作数，结果和标志与 Python 参考模型逐位相同，经寄存器总线在顶层仿真。
- **REGS**：寄存器接口按 spec/ 的寄存器映射工作：复位值、操作数和操作码可读回、标志只反映最近一次运算（不累积）、未定义操作码按 spec/ 规定处理、连续背靠背的运算互不干扰。
- **LINT**：RTL 用 slang 和 Verilator 检查没有错误。
- **FPGA_SETUP**：在 LongsPeak 板 softreg shell 的 100 MHz 时钟下全编译，四个角的建立时间余量都不为负（包括 shell 自身的路径）。
- **FPGA_HOLD**：全编译后四个角的保持时间余量都不为负。
- **REPLAY**：上板用的同一份向量先在仿真里经板子寄存器总线模型重放，全部组通过。
- **BOARD_COUNT**：上板向量包含至少 10 万组随机运算，加上与 EDGE 相同的全部边界组合（30 个边界值的每个有序对 × 3 种运算）和定向用例，每组一次运算，共至少 102,700 组；每组在什么都不做的板子上都会失败。
- **BOARD**：在 LongsPeak 板上跑这些向量，全部组的结果和标志与 Python 参考模型逐位相同。
- **ASIC_SETUP**：sky130hd 上综合加布局布线（详细布线），在 100 MHz（10 ns）时钟下建立时间余量不为负。
- **ASIC_HOLD**：同一次详细布线结果的保持时间余量不为负。
- **ASIC_DRC**：详细布线后没有设计规则违例。
- **ASIC_FMAX**：报告详细布线后寄存器到寄存器的 Fmax，至少 100 MHz。
- **ASIC_AREA**：报告详细布线后的单元面积（另附芯核面积和管芯面积），只报告，不设上限。
- **ASIC_POWER**：报告详细布线后的无向量功耗（OpenSTA 按默认翻转率估算），只报告，不设上限。
- **POWER**：用随机加减乘的负载测试（test_power，记录运算次数 ops）在交付的详细布线门级网表上仿真，按它的波形算出实际负载功耗和每次运算的能耗（翻转率来自门级波形本身，至少 90% 的引脚由波形标注），只报告，不设上限。

</details>

## 文件

- `rtl/`：2 个本单编写的文件。
- `tests/`：11 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：2 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- 1 个文件的注释里引用了引擎内部的作业编号，发布时换成了 `[engine job]`，代码没有改动。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
