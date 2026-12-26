# 32 位桶形移位器

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261226-280e16`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

单拍完成逻辑、算术移位与循环移位。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 14,368 / 14,368 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 187.4 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +6.578 ns |
| ASIC | sky130hd，tt 角，时钟 4.0 ns：fmax 279.4 MHz · 6,730 µm² · 590 个单元 · 3.27 mW |
| 变异测试 | 76 个变异体，抓到 72 个；交付时 4 个没抓到。Lead 读 diff 后判为等价，没有运行证明。 |
| RTL | 2 个文件，172 行 |
| 用时 | 有效 2 小时 42 分（墙钟 3 小时 23 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 4 个变异体没抓到。Lead 读 diff 后判为等价，没有运行证明。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.125 ns | +0.038 ns | +0.387 ns | +0.250 ns |
| 慢速，0 °C | +0.105 ns | +0.012 ns | +0.478 ns | +0.242 ns |
| 快速，100 °C | +0.220 ns | +0.012 ns | +0.905 ns | +0.155 ns |
| 快速，0 °C | +0.227 ns | +0.009 ns | +1.151 ns | +0.134 ns |

本设计自身路径：建立 +6.578 ns，保持 +0.055 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | simulate.min_per_combo:FUNC >= 1000（固定） | 已证明 |
| REGMAP |  | 由对应测试证明 | 已证明 |
| CORE | 是 | simulate.test:CORE == 'pass'，在单元 u_core 上 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| FPGA_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| FPGA_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0，在 longspeak-a10 上 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0，在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_RANDOM | 是 | compute.min_random_per_combo >= 64（固定） | 已证明 |
| BOARD_EDGE |  | compute.min_boundary_per_combo >= 6（固定） | 已证明 |
| ASIC_SETUP | 是 | asic_flow.worst_setup_slack_ns >= 0（固定），在单元 u_core 上，条件 clocks {"clk": 4}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_HOLD | 是 | asic_flow.worst_hold_slack_ns >= 0（固定），在单元 u_core 上，条件 clocks {"clk": 4}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_DRC | 是 | asic_flow.drc_violations == 0，在单元 u_core 上，条件 clocks {"clk": 4}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_AREA | 是 | asic_flow.area_um2 > 0（固定），在单元 u_core 上，条件 clocks {"clk": 4}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_POWER | 是 | asic_flow.power_total_w > 0（固定），在单元 u_core 上，条件 clocks {"clk": 4}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_ENERGY | 是 | asic_power.energy_per_ops_j > 0（固定），在单元 u_core 上，在 sky130hd 上 | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：经 softreg 寄存器总线写入 A、B、移位量和操作码后读回的结果，对 6 种操作（逻辑左移 SLL、逻辑右移 SRL、算术右移 SRA、循环左移 ROL、循环右移 ROR、右漏斗移位 FSR）和移位量 0 到 31 的全部 192 个组合都与按本合同定义写的 Python 参考模型逐位相同，仿真对每个组合至少跑 1,000 组数据（随机加边界）；无论读紧跟在写之后几拍，读到的都是此前全部写入生效后的结果。
- **REGMAP**：寄存器映射与 spec/ 一致：操作数、移位量和操作码寄存器可读回，复位后这些寄存器和 RESULT 读 0，未定义地址读 0、写入无效，未定义的操作码结果为 0，移位量只取低 5 位。
- **CORE**：移位核 u_core 一拍出结果：在某个时钟沿被输入寄存器采样的一组输入，其结果在下一个时钟沿被输出寄存器采样并出现在核的输出端口上（寄存器之间一拍，端口到端口两个沿）；每拍都能接受一组新输入，6 种操作和 32 个移位量的结果都与参考模型相同。
- **LINT**：RTL 用 lint 检查时没有错误。
- **FPGA_SETUP**：在 LongsPeak softreg shell 内全编译，shell 时钟 100 MHz 下，四个签核角的建立时间全部收敛。
- **FPGA_HOLD**：同一次全编译中，四个签核角的保持时间全部收敛。
- **REPLAY**：上板前，板测向量在 board_replay 的寄存器总线模型上全部通过（包括“写后紧跟下一次访问”的那一遍）。
- **BOARD**：上板运行时，板测向量的全部组都通过，结果与参考模型逐位相同。
- **BOARD_RANDOM**：板测向量对 192 个组合中的每一个至少有 64 组随机数据。
- **BOARD_EDGE**：板测向量另对 192 个组合中的每一个至少有 6 组边界数据：A 取 0x00000000、0xFFFFFFFF、0x80000000、0x7FFFFFFF、0x00000001、0x55555555；漏斗移位的边界组里 A、B 都从这 6 个值里取，并且包含 A 与 B 不同的配对（至少 A=0xFFFFFFFF、B=0 和 A=0、B=0xFFFFFFFF）。
- **ASIC_SETUP**：移位核 u_core 在 sky130hd 上综合并布局布线（详细布线）后，在 tt 角、250 MHz（4 ns）下建立时间收敛。
- **ASIC_HOLD**：同一次布线后的 u_core 在 tt 角、250 MHz 下保持时间收敛。
- **ASIC_DRC**：u_core 详细布线后没有设计规则违例。
- **ASIC_AREA**：报告交付的那次布线后 u_core 的单元面积（另附单元数、核心面积和利用率），只报数，不设门槛。
- **ASIC_POWER**：报告交付的那次布线后 u_core 在 tt 角、250 MHz 下的无向量功耗估计，只报数。
- **ASIC_ENERGY**：报告 u_core 在随机运算负载下的功耗和每次运算的能耗：负载测试 test_asic_energy 在交付的那次布线所出的门级网表上、按 250 MHz 时钟仿真（每拍一组新输入，几千次以上运算，6 种操作和全部移位量随机，并核对结果），用 asic_power 按这段波形和这个测试的时间窗计算，只报数。

</details>

## 文件

- `rtl/`：2 个本单编写的文件。
- `tests/`：9 个测试和参考模型文件。
- `bench/`：2 个文件。
- 没有收录：2 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
