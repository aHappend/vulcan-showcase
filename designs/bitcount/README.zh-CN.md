# 64 位位运算单元

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-679b48`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

1 的个数、前导与末尾 0、最低位 1、按位与按字节反转。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 30,230 / 30,230 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 369.9 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +6.283 ns |
| 变异测试 | 没有一次跑完 |
| RTL | 1 个文件，119 行 |
| 用时 | 有效 4 小时 58 分（墙钟 7 小时 58 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：没有一次跑完。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.184 ns | +0.039 ns | +0.313 ns | +0.276 ns |
| 慢速，0 °C | +0.105 ns | +0.021 ns | +0.437 ns | +0.272 ns |
| 快速，100 °C | +0.205 ns | +0.012 ns | +0.817 ns | +0.171 ns |
| 快速，0 °C | +0.218 ns | +0.010 ns | +1.081 ns | +0.147 ns |

本设计自身路径：建立 +6.283 ns，保持 +0.024 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | simulate.operands_checked:FUNC >= 20130（固定） | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SIZE | 是 | board.vector_groups_passed >= 30130（固定）；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_IMAGE | 是 | board.image_runs == True | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：主机经寄存器总线写入任一 64 位数后，读回的六个结果（1 的个数、前导 0 个数、末尾 0 个数、只留最低位 1 的值、按位反转值、按字节反转值）在仿真中与 Python 参考模型逐位相同。输入为 0 时前导 0 和末尾 0 都读 64。测试覆盖 0、全 1、64 种只有一位为 1、64 种只有一位为 0，再加至少 20,000 个随机数，共检查至少 20,130 个操作数。FUNC 的每个测试都必须通过，检查的个数由测试记入 METRICS 的 operands_checked。
- **TIMING_SETUP**：在 softreg shell 里全编译后，四个签核角下所有时钟域（role 在 100 MHz 的 clk 上）的最差建立余量不小于 0。
- **TIMING_HOLD**：全编译后四个签核角下的最差保持余量不小于 0。
- **TIMING_RECOVERY**：全编译后四个签核角下的最差恢复余量不小于 0。
- **TIMING_REMOVAL**：全编译后四个签核角下的最差移除余量不小于 0。
- **BOARD**：在 LongsPeak 板上运行本单全编译出的镜像，板测向量的每一组都通过：每个操作数的六个结果都与 Python 参考模型逐位相同。
- **BOARD_SIZE**：板测文件至少有 30,130 个操作数组，全部通过：0、全 1、64 种只有一位为 1、64 种只有一位为 0，再加至少 30,000 个随机数。每个操作数占一组，其他用途的组不计入。
- **BOARD_IMAGE**：板测时，板子报告的 role id 和版本就是这次构建记录的那个镜像。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：3 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
