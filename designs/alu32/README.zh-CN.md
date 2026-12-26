# RV32I ALU

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-828741`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

同一份 RTL，既上板也走 sky130hd。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 100,000 / 100,000 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 573.9 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +4.643 ns |
| ASIC | sky130hd，tt 角，时钟 3.3 ns：fmax 329.6 MHz · 22,034 µm² · 2,488 个单元 · 6.77 mW；交付布线有 max slew 违例 14 处、max cap 违例 1 处 |
| 变异测试 | 138 个变异体，跑了 40 个，抓到 32 个；交付时 8 个没抓到（之后又跑了 2 次）。报告没有对它们下结论。 |
| RTL | 2 个文件，211 行 |
| 用时 | 有效 10 小时 19 分（墙钟 17 小时 13 分） |

## 没有达到的

- ASIC_SS（非核心）没有测到。检查：asic_flow.fmax_mhz > 0（固定），条件 clocks {"clk": 20}; corner "ss"，在 sky130hd 上
- 变异测试：交付时 8 个变异体没抓到。报告没有对它们下结论。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.107 ns | +0.037 ns | +0.435 ns | +0.268 ns |
| 慢速，0 °C | +0.075 ns | +0.010 ns | +0.540 ns | +0.258 ns |
| 快速，100 °C | +0.145 ns | +0.014 ns | +1.001 ns | +0.160 ns |
| 快速，0 °C | +0.156 ns | +0.011 ns | +1.213 ns | +0.137 ns |

本设计自身路径：建立 +4.643 ns，保持 +0.063 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | simulate.vectors:FUNC >= 1000000（固定） | 已证明 |
| EDGE | 是 | 由对应测试证明 | 已证明 |
| REGMAP | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| FPGA_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| FPGA_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0，在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_COUNT | 是 | compute.board_ops >= 100000（固定） | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0，在 longspeak-a10 上 | 已证明 |
| ASIC_SETUP | 是 | asic_flow.worst_setup_slack_ns >= 0（固定），条件 clocks {"clk": 10}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_FMAX | 是 | asic_flow.fmax_mhz >= 200（可降至 100），条件 clocks {"clk": 10}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_HOLD | 是 | asic_flow.worst_hold_slack_ns >= 0（固定），条件 clocks {"clk": 10}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_DRC | 是 | asic_flow.drc_violations == 0，条件 clocks {"clk": 10}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_AREA | 是 | asic_flow.area_um2 > 0（固定），条件 clocks {"clk": 10}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_POWER | 是 | asic_flow.power_total_w > 0（固定），条件 clocks {"clk": 10}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_SS |  | asic_flow.fmax_mhz > 0（固定），条件 clocks {"clk": 20}; corner "ss"，在 sky130hd 上 | 未测到 |

<details><summary>合同要求原文</summary>

- **FUNC**：仿真中按寄存器总线写入 OP_A、OP_B、OPCODE 后读 RESULT，10 种操作（ADD、SUB、SLL、SRL、SRA、SLT、SLTU、XOR、OR、AND）的结果和三个比较位（相等、有符号小于、无符号小于）至少在 100 万次随机运算上与 Python 参考模型逐位相同；测试会报告实际比对了多少次运算。
- **EDGE**：仿真中边界向量全部与 Python 参考模型逐位相同：0、1、-1、最大正数 0x7FFFFFFF、最小负数 0x80000000 在 10 种操作下两两组合；移位量 0、1、31，以及 OP_B 高位非零、只取低 5 位的情况（如 32、0xFFFFFFE0）；有符号比较和无符号比较结果不同的操作数对。
- **REGMAP**：仿真中寄存器映射如约定：复位后 OP_A、OP_B、OPCODE 读 0，RESULT 读 0x0000000100000000（0 与 0 的结果，相等位为 1），ID 读 0x414C553332000001；写入的高位被忽略、读出为 0；RESULT 和 ID 写入无效；未定义地址读 0、写入无效；未定义操作码结果为 0、比较位照常；每次读只返回一拍 reg_rvalid，且在 1023 个周期内返回。
- **LINT**：RTL 通过 lint，没有错误。
- **FPGA_SETUP**：在 LongsPeak softreg shell 里全编译，100 MHz 的 clk 下四个角的建立时间余量都不为负（shell 自身的路径也算）。
- **FPGA_HOLD**：同一次全编译四个角的保持时间余量都不为负。
- **BOARD**：在 LongsPeak 板上运行交付的镜像，跑随机运算加全部边界运算，读回的 RESULT 都与 Python 参考模型逐位相同，ID 读到约定的常数；每个向量组都通过，而且对什么都不做的板子都会失败。
- **BOARD_COUNT**：上板的向量文件至少包含 10 万次运算（随机加边界）。向量由 Verifier 的 compute 程序用 Python 参考模型生成，程序把放进文件的运算数报成 board_ops。
- **REPLAY**：上板前，把同一份板上向量在仿真里按板子的寄存器总线重放，全部向量组都通过。
- **ASIC_SETUP**：sky130hd 上综合加布局布线（详细布线），tt 角下 clk 至少 100 MHz 时，建立时间余量不为负，端口路径也算。
- **ASIC_FMAX**：sky130hd 详细布线后，tt 角下寄存器路径的 Fmax 目标 200 MHz，最低接受 100 MHz。
- **ASIC_HOLD**：sky130hd 详细布线后，tt 角下保持时间余量不为负。
- **ASIC_DRC**：sky130hd 详细布线后没有设计规则违例。
- **ASIC_AREA**：报告交付点详细布线后的面积，包括单元面积、核心面积、芯片面积和单元数。
- **ASIC_POWER**：报告交付点详细布线后的功耗：布线流程给出向量无关估计的功耗；另用一段随机向量对布线后的门级网表做仿真，给出工作负载下的功耗，一并报告。
- **ASIC_SS**：同一份 RTL 在 ss 角（100°C、1.6 V）下布局布线一次，报告 Fmax、余量、面积和功耗，以及这次运行的时钟周期；不作门槛。

</details>

## 文件

- `rtl/`：2 个本单编写的文件。
- `tests/`：8 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：2 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- 1 个文件的注释里引用了引擎内部的作业编号，发布时换成了 `[engine job]`，代码没有改动。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
