# 正弦余弦单元

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-eef03a`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

输入 16 位相位，输出 Q1.15 正余弦，误差不超过 2 LSB；65,536 个相位全部上板。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 65,538 / 65,538 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 1,251.6 ALM · 0 M20K · 2 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +5.587 ns |
| 变异测试 | 没有一次跑完 |
| RTL | 2 个文件，213 行；另有 1 个文件（450 行）取自引擎 IP 库 |
| 用时 | 有效 6 小时 34 分（墙钟 8 小时 49 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：没有一次跑完。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.137 ns | +0.039 ns | +0.349 ns | +0.277 ns |
| 慢速，0 °C | +0.097 ns | +0.015 ns | +0.471 ns | +0.265 ns |
| 快速，100 °C | +0.145 ns | +0.012 ns | +0.899 ns | +0.159 ns |
| 快速，0 °C | +0.154 ns | +0.010 ns | +1.154 ns | +0.140 ns |

本设计自身路径：建立 +5.587 ns，保持 +0.020 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| ACCURACY | 是 | 由对应测试证明 | 已证明 |
| EXACT | 是 | 由对应测试证明 | 已证明 |
| PIPE | 是 | simulate.test:PIPE == 'pass'，在单元 u_core 上 | 已证明 |
| STATS | 是 | 由对应测试证明 | 已证明 |
| REPLAY | 是 | board_replay.vector_groups_not_passed == 0 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |

<details><summary>合同要求原文</summary>

- **ACCURACY**：经寄存器接口把全部 65536 个相位都跑一遍：每个相位读回的 sin 和 cos 与 round(32767·sin θ)、round(32767·cos θ) 之差都不超过 2 个最低位（θ = 2π·相位/65536，双精度计算），读回的总是最近一次写入相位的结果；测试把 sin 和 cos 的最大误差和误差分布记为 METRICS。
- **EXACT**：相位 0x0000、0x4000、0x8000、0xC000 输出的 (sin, cos) 分别等于 (0, 32767)、(32767, 0)、(0, -32767)、(-32767, 0)。
- **PIPE**：计算核心 u_core 每个时钟都能接收一个新相位，结果在固定的 L 拍后输出：连续每拍输入不同相位时，每个结果都恰好在 L 拍后出现，值都正确；L 由团队在 spec/ 中确定，没有上限，测试把它记为 latency_cycles。
- **STATS**：role 自带误差统计寄存器：主机写入相位时同时写入它的参考 sin/cos 值，role 算出 \|输出−参考\|，为 sin 和 cos 分别累计最大误差，以及误差为 0、1、2、大于 2 的相位个数和总个数；这些寄存器可由主机清零，复位后为 0；测试故意写入偏离的参考值，检查每一档计数和最大误差都正确。
- **REPLAY**：板测向量在 board_replay 中对 RTL 全部通过：这套向量就是上板用的那一套，内容见 BOARD。
- **BOARD**：在板上把全部 65536 个相位都跑一遍（每个相位写入相位和参考值，再读回 sin/cos）：每个读数的 sin 和 cos 与参考值之差都不超过 2；最后读出的统计寄存器要满足 sin、cos 最大误差都不超过 2，误差大于 2 的个数为 0，总个数为 65536；统计寄存器作为状态寄存器读出，作为板上实测的最大误差和误差分布报告。任何一项不满足都算失败。
- **TIMING_SETUP**：在 softreg shell 的 100 MHz 时钟下全编译，四个角的最差建立余量不小于 0。
- **TIMING_HOLD**：在 softreg shell 的 100 MHz 时钟下全编译，四个角的最差保持余量不小于 0。
- **TIMING_RECOVERY**：全编译中四个角的最差恢复（recovery）余量不小于 0。
- **TIMING_REMOVAL**：全编译中四个角的最差移除（removal）余量不小于 0。

</details>

## 文件

- `rtl/`：2 个本单编写的文件，另有 1 个原样取自 Vulcan IP 库（cordic）。
- `tests/`：3 个测试和参考模型文件。
- `bench/`：3 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
