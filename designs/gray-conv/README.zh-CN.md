# Gray 码转换与计数

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-37253d`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

64 位二进制与 Gray 码互转，加一个 32 位 Gray 码计数器。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 42,401 / 42,401 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 195.9 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +5.656 ns |
| 变异测试 | 18 个变异体，抓到 17 个；交付时 1 个没抓到。13 号把复制宽度改大，赋值时又被截掉；根据 diff 判为等价。 |
| RTL | 1 个文件，87 行 |
| 用时 | 有效 4 小时 8 分（墙钟 6 小时 3 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 1 个变异体没抓到。13 号把复制宽度改大，赋值时又被截掉；根据 diff 判为等价。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.094 ns | +0.038 ns | +0.426 ns | +0.253 ns |
| 慢速，0 °C | +0.064 ns | +0.014 ns | +0.578 ns | +0.247 ns |
| 快速，100 °C | +0.130 ns | +0.012 ns | +0.970 ns | +0.159 ns |
| 快速，0 °C | +0.142 ns | +0.010 ns | +1.214 ns | +0.137 ns |

本设计自身路径：建立 +5.656 ns，保持 +0.058 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| CONV_B2G | 是 | simulate.values_checked:CONV_B2G >= 20000（固定） | 已证明 |
| CONV_G2B | 是 | simulate.values_checked:CONV_G2B >= 20000（固定） | 已证明 |
| CONV_EDGE | 是 | 由对应测试证明 | 已证明 |
| CNT | 是 | simulate.steps_checked:CNT >= 2000（固定） | 已证明 |
| CNT_WRAP | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SCALE | 是 | board.vector_groups_passed >= 40000（固定）；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |

<details><summary>合同要求原文</summary>

- **CONV_B2G**：64 位二进制转 Gray 码：主机写入任意 64 位二进制值后，读出的 Gray 码与 Python 参考模型（g = b ^ (b >> 1)）逐位相同。仿真里用与板测同一批的随机值验证，比对过的随机值不少于 20,000 个（边界值不算在内）。
- **CONV_G2B**：64 位 Gray 码转二进制：主机写入任意 64 位 Gray 码后，读出的二进制值与 Python 参考模型逐位相同。仿真里用与板测同一批的随机值验证，比对过的随机值不少于 20,000 个（边界值不算在内）。
- **CONV_EDGE**：两种转换在边界输入上都与参考模型逐位相同。边界输入包括全 0、全 1（二进制转 Gray 得 0x8000000000000000，Gray 转二进制得 0xAAAAAAAAAAAAAAAA），以及 64 个只有单个位为 1 的值。
- **CNT**：32 位 Gray 码计数器： - 复位后读出 0，主机可以清零。 - 写入任意 32 位值，就把它当作 Gray 码装入，读回与写入相同。 - 每写一次步进寄存器就加一，写什么数据都一样。 - 读出的是 Gray 码，与参考模型逐位相同；相邻两次步进的读数恰好差一位。 - 读计数值没有副作用。 仿真里检查过的步进不少于 2,000 步。
- **CNT_WRAP**：计数器在 Gray 码 0x80000000（二进制 0xFFFFFFFF）再步进一次时回绕到 0x00000000，这一步也只差一位，之后接着正常计数。
- **LINT**：RTL 用 lint 检查没有错误。
- **TIMING_SETUP**：在 softreg shell 的 100 MHz 时钟下，全编译四个角的建立余量都不为负。
- **TIMING_HOLD**：全编译四个角的保持余量都不为负。
- **TIMING_RECOVERY**：全编译四个角的 recovery 余量都不为负。
- **TIMING_REMOVAL**：全编译四个角的 removal 余量都不为负。
- **REPLAY**：上板前，在仿真里用 board_replay 跑一遍板测向量，每一组都要通过。
- **BOARD**：在 LongsPeak 板上烧写交付的镜像后跑板测向量，每一组都要与 Python 参考模型逐位相同。向量包括两种转换的随机值和边界值，以及计数器的清零、设置、步进和回绕（至少 2,000 步，至少跨过一次回绕点）。
- **BOARD_SCALE**：板测里每个随机转换单独占一组，随机转换组共 40,000 组（二进制转 Gray、Gray 转二进制各 20,000 组，组 id 带上各自的前缀），边界组和计数器组另外加。同一次板测通过的组数不少于 40,000。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：7 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
