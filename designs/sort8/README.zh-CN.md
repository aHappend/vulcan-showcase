# 8 数排序网络

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-4c2d56`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

8 个 16 位数稳定排序，支持有无符号，并给出原位置。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 32,000 / 32,000 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 1,033.4 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +6.313 ns |
| 变异测试 | 没有跑 |
| RTL | 1 个文件，142 行；另有 1 个文件（202 行）取自引擎 IP 库 |
| 用时 | 有效 6 小时 7 分（墙钟 9 小时 8 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：没有跑。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.185 ns | +0.036 ns | +0.372 ns | +0.283 ns |
| 慢速，0 °C | +0.105 ns | +0.020 ns | +0.525 ns | +0.274 ns |
| 快速，100 °C | +0.238 ns | +0.012 ns | +0.902 ns | +0.170 ns |
| 快速，0 °C | +0.219 ns | +0.010 ns | +1.159 ns | +0.140 ns |

本设计自身路径：建立 +6.313 ns，保持 +0.023 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | simulate.sorts_checked:FUNC >= 10000（固定） | 已证明 |
| STABLE | 是 | 由对应测试证明 | 已证明 |
| BUS | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_COUNT | 是 | board.vector_groups_passed >= 30000（固定）；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_IMAGE | 是 | board.image_runs == True | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：主机经寄存器写入 8 个 16 位数，并选择有符号或无符号、升序或降序，读回的 8 个排序结果和每个结果的原位置（0 到 7）与 Python 参考模型逐位相同。仿真覆盖四种模式，每种模式都有随机数据和定向类别：全相同、已排好序、逆序、大量重复值、极值 0x0000/0x7FFF/0x8000/0xFFFF。测试把实际比对的排序组数记作 sorts_checked，至少 10,000 组。
- **STABLE**：值相同的数按原来的先后顺序输出，原位置小的在前，四种模式都这样；仿真用定向的重复值数据检查位置输出。
- **BUS**：寄存器总线符合 softreg shell 的协议：每次读都在 1023 个 clk 周期内用恰好一个周期的 reg_rvalid 应答。复位后，ID 寄存器读出固定的 role id，状态寄存器显示空闲；启动排序后，状态寄存器显示完成。
- **LINT**：RTL 的 lint 没有错误。
- **TIMING_SETUP**：role 放进 softreg shell 全编译后，在 shell 的 100 MHz clk 下，四个签核角、所有时钟域的建立余量都不小于 0。
- **TIMING_HOLD**：全编译后四个签核角下的保持余量都不小于 0。
- **TIMING_RECOVERY**：全编译后四个签核角下的 recovery 余量都不小于 0。
- **TIMING_REMOVAL**：全编译后四个签核角下的 removal 余量都不小于 0。
- **BOARD**：在 LongsPeak 板上，用交付的镜像跑板测向量，每个向量组都通过：每组的 8 个结果和 8 个原位置都与 Python 参考模型逐位相同。向量包含四种模式的随机数据，还有全相同、已排好序、逆序、大量重复值和极值这几类。
- **BOARD_COUNT**：板上通过的向量组至少 30,000 组。tests/ 里只放一个板测向量文件，其中每组只做一次排序，没有别的用途的组，所以组数就是排序组数。
- **BOARD_IMAGE**：板测时板子上运行的就是本单全编译出的镜像：板子报告的 role id 和版本与这次构建的记录一致。
- **REPLAY**：上板前在仿真里重放同一份板测向量（board_replay），每个向量组都通过。

</details>

## 文件

- `rtl/`：1 个本单编写的文件，另有 1 个原样取自 Vulcan IP 库（sort_network）。
- `tests/`：5 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
