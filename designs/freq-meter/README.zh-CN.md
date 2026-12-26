# 频率计

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-f3e842`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

对内置测试信号精确计数上升沿，并测高电平宽度。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 563 / 563 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 682.2 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +4.808 ns |
| 变异测试 | 没有跑 |
| RTL | 4 个文件，290 行 |
| 用时 | 有效 6 小时 30 分（墙钟 10 小时 17 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：没有跑。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.147 ns | +0.039 ns | +0.390 ns | +0.268 ns |
| 慢速，0 °C | +0.105 ns | +0.017 ns | +0.556 ns | +0.256 ns |
| 快速，100 °C | +0.162 ns | +0.013 ns | +0.972 ns | +0.169 ns |
| 快速，0 °C | +0.173 ns | +0.007 ns | +1.239 ns | +0.146 ns |

本设计自身路径：建立 +4.808 ns，保持 +0.014 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | 由对应测试证明 | 已证明 |
| ERR | 是 | 由对应测试证明 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0，在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_IMAGE | 是 | board.image_runs == True，在 longspeak-a10 上 | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：仿真中经寄存器总线写入合法的 N（2 到 2^20）、H 和 H2（各 1 到 N−1）、P（0 到 N−1）、G（1 到 2^24）并启动后，读回的上升沿计数、最长和最短完整高电平宽度、“无完整脉冲”标志都和 Python 参考模型的精确值一致。覆盖随机配置；各参数的端点（N=2、N=2^20、H 或 H2 为 1 或 N−1、H=H2、H<H2、H>H2、P=0、P=N−1、G=1、G=2^24，G 小于、等于、大于 N）；闸门边界对齐：闸门第一拍落在 kN 或 kN+1，最后一拍落在本周期最后一拍高电平或下降沿那一拍，以及 H 或 H2 为 N−1、下降沿紧接下一个上升沿的情形。同一测试还检查复位后结果寄存器读 0、状态为空闲，测量进行中写启动或配置寄存器不影响本次测量，以及测量进行中读结果寄存器的值；这些行为按 spec/ 写定的规则检查。
- **ERR**：仿真中，配置超出范围时启动被拒绝。超范围指：N<2 或 N>2^20，H 或 H2 为 0 或不小于 N，P≥N，G=0 或 G>2^24，按写入的完整 64 位判断。被拒绝时不做测量，状态寄存器的错误位置 1，上一次的计数、宽度和标志保持不变；之后用合法配置启动可以正常测量，错误位被清除。
- **BOARD**：上板运行 tests/board_vectors.json，3 遍全部通过。向量包括至少 300 组随机的 N、H、H2、P、G，各参数的端点组、闸门边界对齐组和几组非法配置。每组读回的计数、宽度和标志都要和 Python 参考模型的精确值一致。
- **BOARD_IMAGE**：板测时，板子上运行的确实是本单交付的构建镜像：读回的 role id 和 version 与这次构建记录的一致。
- **REPLAY**：上板前，用同一份板测向量在仿真里重放（board_replay），所有组都通过。
- **TIMING_SETUP**：在 softreg shell 中全编译，四个签核角、所有时钟域的最差建立余量都不小于 0。
- **TIMING_HOLD**：全编译后，四个签核角的最差保持余量都不小于 0。
- **TIMING_RECOVERY**：全编译后，四个签核角的最差 recovery 余量都不小于 0。
- **TIMING_REMOVAL**：全编译后，四个签核角的最差 removal 余量都不小于 0。
- **LINT**：RTL 的 lint 检查没有错误。

</details>

## 文件

- `rtl/`：4 个本单编写的文件。
- `tests/`：3 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- 1 个文件的注释里引用了引擎内部的作业编号，发布时换成了 `[engine job]`，代码没有改动。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
