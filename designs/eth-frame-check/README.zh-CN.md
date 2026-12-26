# 以太网帧检查

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-907b29`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

按 IEEE 802.3 检查 FCS 和帧长，分类计数。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 5,000 / 5,000 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 510.5 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +2.962 ns |
| 变异测试 | 121 个变异体，抓到 112 个；交付时 9 个没抓到（之后又跑了 2 次）。报告写明 106 号不等价，也就是这一处没有测到；其余的没有说明。 |
| RTL | 1 个文件，171 行 |
| 用时 | 有效 6 小时 3 分（墙钟 9 小时 9 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 9 个变异体没抓到。报告写明 106 号不等价，也就是这一处没有测到；其余的没有说明。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.156 ns | +0.036 ns | +0.391 ns | +0.278 ns |
| 慢速，0 °C | +0.105 ns | +0.013 ns | +0.495 ns | +0.265 ns |
| 快速，100 °C | +0.263 ns | +0.012 ns | +0.912 ns | +0.157 ns |
| 快速，0 °C | +0.256 ns | +0.010 ns | +1.155 ns | +0.129 ns |

本设计自身路径：建立 +2.962 ns，保持 +0.019 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | simulate.frames_checked:FUNC >= 10000（固定） | 已证明 |
| BOUNDARY | 是 | simulate.frames_checked:BOUNDARY >= 420（固定） | 已证明 |
| CLEAR | 是 | 由对应测试证明 | 已证明 |
| REGMAP |  | 由对应测试证明 | 已证明 |
| LINT | 是 | lint.errors == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0，在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_FRAMES | 是 | board.vector_groups_passed >= 5000（固定），在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：仿真中输入至少 10,000 个随机帧（长度、VLAN 标签、广播/组播/单播地址都随机，其中一部分 FCS 被改坏、一部分长度越界），每帧结束后读回的四个计数和 LAST 寄存器都与独立的 Python 参考模型逐位相同；测试在 METRICS 里记下比较过的帧数 frames_checked。
- **BOUNDARY**：仿真中覆盖所有边界长度并与参考模型逐位相同：不带标签的帧长度 0 到 80 和 1500 到 1530 字节的每一个值，带 0x8100 标签的帧长度 14 到 80 和 1500 到 1530 字节的每一个值，每个长度各有 FCS 正确和错误两种（合计至少 420 帧），另外覆盖 FCS 每个字节被改坏的情况；测试在 METRICS 里记下比较过的帧数 frames_checked。
- **CLEAR**：主机写 CTRL 的清零位后，四个计数都读出 0，之后从 0 重新开始计数；正在写入的帧不受影响，结束时照常计入；清零与 END 背靠背时按总线写入的先后排序。
- **REGMAP**：寄存器接口按假设中的寄存器表工作：复位后各寄存器读出复位值，ID 读出 0x45544846，未定义地址读 0，写只读寄存器无效，每次读都在 4 个周期内得到恰好一拍的 reg_rvalid，DATA 和 END 可以在相邻周期连续写入。
- **LINT**：RTL 用 slang 和 Verilator 做 lint，没有错误。
- **TIMING_SETUP**：在 softreg shell 的 100 MHz 时钟下全编译，四个签核角的建立时间余量都不为负。
- **TIMING_HOLD**：同一次全编译在四个签核角的保持时间余量都不为负。
- **TIMING_RECOVERY**：同一次全编译在四个签核角的恢复时间余量都不为负。
- **TIMING_REMOVAL**：同一次全编译在四个签核角的移除时间余量都不为负。
- **REPLAY**：板测向量先在仿真里对 RTL 重放（board_replay），所有向量组都通过。
- **BOARD**：在板子上用全编译交付的映像跑板测向量，每帧之后读回的计数和 LAST 寄存器都与 Python 参考模型逐位相同，所有向量组都通过。
- **BOARD_FRAMES**：同一次板测通过的向量组至少 5,000 组，每组恰好是一个随机帧，即板上至少比对了 5,000 个随机帧。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：4 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
