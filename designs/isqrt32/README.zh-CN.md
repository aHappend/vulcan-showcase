# 整数开平方

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-79da8a`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

对任意 32 位 x 求 floor(√x) 和余数。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 62,286 / 62,286 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 144.5 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +6.076 ns |
| 变异测试 | 没有一次跑完 |
| RTL | 1 个文件，114 行 |
| 用时 | 有效 6 小时 50 分（墙钟 9 小时 8 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：没有一次跑完。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.180 ns | +0.038 ns | +0.490 ns | +0.267 ns |
| 慢速，0 °C | +0.105 ns | +0.015 ns | +0.682 ns | +0.252 ns |
| 快速，100 °C | +0.249 ns | +0.014 ns | +1.027 ns | +0.163 ns |
| 快速，0 °C | +0.235 ns | +0.009 ns | +1.279 ns | +0.139 ns |

本设计自身路径：建立 +6.076 ns，保持 +0.019 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | 由对应测试证明 | 已证明 |
| STATUS | 是 | 由对应测试证明 | 已证明 |
| IGNORE | 是 | 由对应测试证明 | 已证明 |
| REGS | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SCALE | 是 | board.vector_groups_passed >= 62000（固定）；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：在仿真中经 softreg 寄存器总线写入 x 后读回的根和余数，与 Python 参考模型（r = math.isqrt(x)，余数 x - r*r）逐位相同。覆盖的输入：0、1、4294967295；k 从 0 到 65535 全部取遍时的 k*k-1（k≥1）、k*k、k*k+1；以及至少 50,000 个随机数。
- **STATUS**：主机写入 x 并被接受后，主机能读到一个状态位：在算时显示忙，算完显示完成；读到“完成”的那一次读之后，读出的根和余数就是这个 x 的结果。算完之后再写新的 x，会被接受并开始新的计算。
- **IGNORE**：单元在算的时候，主机写入的新 x 被忽略：不改变正在算的数，不开始新的计算，算完给出的仍是原来那个 x 的根和余数。
- **REGS**：寄存器按 spec/ 的寄存器表工作：每次读在规定的拍数内恰好应答一次 reg_rvalid；复位后的值按表定义；表外地址读为 0，写入无效。
- **LINT**：RTL 的 lint（slang 和 Verilator -Wall）没有错误。
- **TIMING_SETUP**：放进 softreg shell 的全编译，在 shell 的 100 MHz 时钟下、四个签核角里，建立时间余量都不小于 0。
- **TIMING_HOLD**：同一次全编译，四个角的保持时间余量都不小于 0。
- **TIMING_RECOVERY**：同一次全编译，四个角的恢复时间（recovery）余量都不小于 0。
- **TIMING_REMOVAL**：同一次全编译，四个角的撤除时间（removal）余量都不小于 0。
- **BOARD**：用交付的那次全编译生成的镜像上板，Verifier 的板测向量每一组都通过：每组写一个 x，读回的根和余数与 Python 参考模型逐位相同。
- **BOARD_SCALE**：同一次板测至少有 62,000 组通过，每组一个 x：50,000 个随机数；抽样的 4,096 个 k（含 0、1、65535），每个 k 的 k*k-1、k*k、k*k+1；以及 0、1、4294967295。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：4 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- 1 个文件的注释里引用了引擎内部的作业编号，发布时换成了 `[engine job]`，代码没有改动。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
