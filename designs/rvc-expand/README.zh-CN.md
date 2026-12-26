# RV32C 压缩指令展开器

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-ebb40e`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

展开全部压缩指令；65,536 个编码全部上板核对。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 65,536 / 65,536 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 144.3 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +6.428 ns |
| 变异测试 | 238 个变异体，跑了 120 个，抓到 94 个；交付时 26 个没抓到。报告没有对它们下结论。只抽样跑了 238 个中的 120 个。 |
| RTL | 1 个文件，54 行；另有 1 个文件（193 行）取自引擎 IP 库 |
| 用时 | 有效 9 小时 27 分（墙钟 13 小时 53 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 26 个变异体没抓到。报告没有对它们下结论。只抽样跑了 238 个中的 120 个。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.194 ns | +0.036 ns | +0.319 ns | +0.281 ns |
| 慢速，0 °C | +0.105 ns | +0.007 ns | +0.493 ns | +0.274 ns |
| 快速，100 °C | +0.267 ns | +0.011 ns | +0.859 ns | +0.166 ns |
| 快速，0 °C | +0.258 ns | +0.011 ns | +1.136 ns | +0.143 ns |

本设计自身路径：建立 +6.428 ns，保持 +0.072 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | 由对应测试证明 | 已证明 |
| REGMAP | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| TIMING_SCREEN |  | fast_sta.worst_setup_slack_ns >= 0（固定），条件 clocks {"clk": 10} | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |
| BOARD_SIZE | 是 | board_check.vector_groups >= 65536（固定） | 已证明 |
| BOARD_FUNC | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_IMAGE | 是 | board.image_runs == True | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：仿真中经寄存器总线把全部 65536 个 16 位编码逐一写入 INSN，每个编码读回的 RESULT（insn32、illegal 与 insn16 回显）都与按规范独立编写的 Python 参考模型逐位相同。
- **REGMAP**：寄存器映射按合同所列工作：ID 读出常数，INSN 只取写入值的 [15:0] 并能读回，RESULT 与 WR_COUNT 只读且写入无效，WR_COUNT 每写一次 INSN 加 1，其余地址读 0、写入无效，复位后各寄存器为所列复位值，每次读都恰有一拍 reg_rvalid 应答。
- **LINT**：rtl/ 的设计在 lint 下没有错误。
- **TIMING_SCREEN**：单独做 Quartus 时序筛查时，role 在 clk 100 MHz 下的建立时间余量不为负。
- **TIMING_SETUP**：在 softreg shell 中全编译后，四个签核角下所有时钟域的最差建立时间余量不为负，role 在 shell 的 100 MHz 时钟下收敛。
- **TIMING_HOLD**：全编译后四个签核角下的最差保持时间余量不为负。
- **TIMING_RECOVERY**：全编译后四个签核角下的最差 recovery 余量不为负。
- **TIMING_REMOVAL**：全编译后四个签核角下的最差 removal 余量不为负。
- **REPLAY**：上板之前，用 board_replay 在仿真中重放板测向量，每一组都通过。
- **BOARD_SIZE**：板测向量文件覆盖全部 65536 个编码，每个编码一组，至少 65536 组。
- **BOARD_FUNC**：在板上把全部 65536 个编码各跑一遍，每个编码读回的 RESULT（insn32、illegal 与回显）都与 Python 参考模型逐位相同，每一组在每一遍都通过。
- **BOARD_IMAGE**：板测时板子确实运行的是本订单全编译出的镜像（板上报告的 role id 与 version 和该次构建记录的一致）。

</details>

## 文件

- `rtl/`：1 个本单编写的文件，另有 1 个原样取自 Vulcan IP 库（rvc_expand）。
- `tests/`：3 个测试和参考模型文件。
- `bench/`：2 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
