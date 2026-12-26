# 定时器与看门狗

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-7dfe38`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

带预分频和两个比较值的定时器，加魔数喂狗的看门狗。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 6,524 / 6,524 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 379.4 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +5.249 ns |
| 变异测试 | 没有一次跑完 |
| RTL | 1 个文件，221 行 |
| 用时 | 有效 5 小时 48 分（墙钟 8 小时 58 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：没有一次跑完。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.199 ns | +0.037 ns | +0.391 ns | +0.252 ns |
| 慢速，0 °C | +0.105 ns | +0.025 ns | +0.539 ns | +0.248 ns |
| 快速，100 °C | +0.189 ns | +0.013 ns | +0.887 ns | +0.163 ns |
| 快速，0 °C | +0.202 ns | +0.010 ns | +1.164 ns | +0.139 ns |

本设计自身路径：建立 +5.249 ns，保持 +0.018 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC_TIMER | 是 | 由对应测试证明 | 已证明 |
| FUNC_WDT | 是 | 由对应测试证明 | 已证明 |
| FUNC_REGS | 是 | 由对应测试证明 | 已证明 |
| FUNC_RANDOM | 是 | simulate.random_ops:FUNC_RANDOM >= 20000（固定） | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0，在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SIZE | 是 | board.vector_groups_passed >= 6000（固定），在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC_TIMER**：定时器有 32 位计数器和 16 位预分频，每 PSC+1 拍产生一个计数点，每个计数点计数加 1；计到比较 0 时置标志 0，计到比较 1 时置标志 1；自动重装模式下，计数在比较 1 上停留一个计数点（PSC=0 时 1 拍，PSC=9 时 10 拍），然后回到 0 继续，周期为 (比较 1 + 1) × (PSC + 1) 拍（例：比较 1 = 250、PSC = 0 时周期 251 拍）；单次模式下停在比较 1 并自动停止运行；主机能读到当前计数值；仿真中逐拍与 Python 参考模型一致。
- **FUNC_WDT**：看门狗使能后从 0 计时；主机在超时前向喂狗寄存器写入 64 位值 0x0000_0000_5AFE_C0DE 时，从 0 重新计时；写入其他任何值或计满超时值时，复位次数加 1、置超时标志并立刻从 0 重新计时，不复位 shell；主机能读到当前计数值和复位次数；仿真中逐拍与参考模型一致，包括正好在超时前一拍和超时那一拍喂狗的边界。
- **FUNC_REGS**：寄存器接口符合 softreg 总线：spec/ 寄存器表里每个寄存器的复位值、读写行为和标志的写 1 清零都正确，未定义的索引读出 0；测试用的延时读窗口中，每次读都正好挂住 spec/ 规定的固定拍数 W 再应答，W 加上固定读延迟严格小于 1023 拍并留有余量。
- **FUNC_RANDOM**：仿真中经寄存器总线跑至少 2 万次随机操作，包括随机的配置、等待、喂狗、写错魔数和清标志；每次读回的值都要与逐拍 Python 参考模型完全一致；测试把做过、比对过的随机操作数记为 random_ops。
- **BOARD**：在 LongsPeak 板上跑随机的配置、等待和喂狗序列的寄存器向量，每组都通过：结果与主机节奏无关的值（标志、写错魔数和确定不会超时情况下的复位次数、各寄存器的确定值）与参考模型完全一致；一直在走的计数值，以及发生过真正超时的序列中的复位次数，按参考模型给出的范围检查。
- **BOARD_SIZE**：板测向量至少有 2,000 个随机序列，每个序列至少 3 组，每组的 id 写明所属序列和序号（形如 s0001_g1），所有组都属于某个序列；共至少 6,000 组，每组都能失败并且都通过；向量文件写明跑 3 遍。
- **REPLAY**：上板之前，同一份板测向量在 board_replay 中全部通过。
- **TIMING_SETUP**：在 shell 的 100 MHz 时钟下，全编译四个签核角的建立时间余量都不小于 0。
- **TIMING_HOLD**：全编译四个签核角的保持时间余量都不小于 0。
- **TIMING_RECOVERY**：全编译四个签核角的 recovery 余量都不小于 0。
- **TIMING_REMOVAL**：全编译四个签核角的 removal 余量都不小于 0。
- **LINT**：RTL 经 lint 检查没有错误。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：4 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
