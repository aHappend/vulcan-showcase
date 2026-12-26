# 二进制与 BCD 互转

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-cd0a8e`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

32 位二进制与 10 位 BCD 互转，非法数位和溢出会报错。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 42,919 / 42,919 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 332.0 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +5.436 ns |
| 变异测试 | 没有一次跑完 |
| RTL | 1 个文件，138 行 |
| 用时 | 有效 6 小时 19 分（墙钟 8 小时 30 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：没有一次跑完。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.068 ns | +0.039 ns | +0.258 ns | +0.285 ns |
| 慢速，0 °C | +0.048 ns | +0.023 ns | +0.420 ns | +0.280 ns |
| 快速，100 °C | +0.100 ns | +0.012 ns | +0.816 ns | +0.168 ns |
| 快速，0 °C | +0.122 ns | +0.009 ns | +1.088 ns | +0.148 ns |

本设计自身路径：建立 +5.436 ns，保持 +0.017 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| BIN2BCD | 是 | simulate.random_cases:BIN2BCD >= 20000（固定） | 已证明 |
| BCD2BIN | 是 | simulate.random_cases:BCD2BIN >= 20000（固定） | 已证明 |
| BCD_ERR | 是 | simulate.random_cases:BCD_ERR >= 2000（固定） | 已证明 |
| DONE | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| BOARD_SIZE | 是 | board_check.vector_groups >= 42000（固定） | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0，条件 spacing_cycles 400；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_IMAGE | 是 | board.image_runs == True | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |

<details><summary>合同要求原文</summary>

- **BIN2BCD**：主机经寄存器写入一个 32 位无符号数并启动二进制转 BCD，算完后读回的 10 位十进制 BCD 与 Python 参考模型逐位相同，错误标志为 0；覆盖 0、9、10、99999、4294967295 等边界，以及至少 2 万个随机数（测试在 METRICS 里记录 random_cases）。
- **BCD2BIN**：主机经寄存器写入一个 10 位 BCD 并启动 BCD 转二进制；所有位都不大于 9 且数值不超过 4294967295 时，读回的 32 位二进制与 Python 参考模型逐位相同，错误标志为 0；覆盖 0、9、10、99999、4294967295 等边界，以及至少 2 万个随机的合法 BCD（测试在 METRICS 里记录 random_cases）。
- **BCD_ERR**：BCD 转二进制时，只要某一位在 0xA 到 0xF 之间，或者所有位合法但数值大于 4294967295（如 4294967296、9999999999），错误标志就为 1，读回的二进制为 0；测试覆盖每一位的每个非法值、上溢边界附近的值，以及至少 2,000 个随机非法输入（METRICS 里记录 random_cases），结果与 Python 参考模型逐位相同。
- **DONE**：主机可以读一个状态位知道转换是否算完：启动后到结果有效前该位为“未完成”，结果有效后为“完成”，并一直保持到下一次启动；读到“完成”时，结果寄存器已经是本次的结果。
- **LINT**：RTL 的 lint 没有错误。
- **TIMING_SETUP**：在 softreg shell 里全编译（role 的时钟是 shell 的 100 MHz clk），四个角下整片的最差建立余量不小于 0。
- **TIMING_HOLD**：同一次全编译中，四个角下的最差保持余量不小于 0。
- **TIMING_RECOVERY**：同一次全编译中，四个角下的最差恢复余量不小于 0。
- **TIMING_REMOVAL**：同一次全编译中，四个角下的最差移除余量不小于 0。
- **BOARD_SIZE**：板测向量文件每组只做一次转换，共至少 42,000 组：两个方向各至少 2 万个随机数，加上所列边界、每一位的每个非法值、上溢附近的值和至少 2,000 个随机非法 BCD。
- **REPLAY**：上板前，用 board_replay 在仿真里对 role 的 RTL 回放同一份板测向量，按接近板上实测的访问间隔（400 拍，约 4 µs），所有向量组都通过。
- **BOARD_IMAGE**：板测时，板子运行的是本订单全编译出来的镜像（板子报告的 role id 和版本与构建记录一致）。
- **BOARD**：在 LongsPeak 板上运行板测向量，所有向量组都通过：每组读回的结果、错误标志和完成位都与 Python 参考模型逐位相同。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：8 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
