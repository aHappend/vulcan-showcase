# DDR4 流式 int16 点积

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261226-914420`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

从 DDR4 读入两个最长 8 Mi 元素的 int16 向量，算出点积。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，ddr_stream shell |
| 上板 | 21 / 21 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 16,023.0 ALM · 136 M20K · 32 DSP |
| 时序 | 4 个角全部收敛（计算时钟 200 MHz，shell 时钟 100 MHz）；本设计路径建立余量 +0.226 ns |
| 变异测试 | 43 个变异体，抓到 30 个；交付时 13 个没抓到（之后又跑了 1 次）。报告没有对它们下结论。 |
| RTL | 7 个文件，806 行；另有 4 个文件（832 行）取自引擎 IP 库 |
| 用时 | 有效 3 小时 40 分（墙钟 4 小时 25 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 13 个变异体没抓到。报告没有对它们下结论。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.142 ns | +0.037 ns | +0.411 ns | +0.234 ns |
| 慢速，0 °C | +0.105 ns | +0.005 ns | +0.527 ns | +0.236 ns |
| 快速，100 °C | +0.196 ns | +0.013 ns | +0.939 ns | +0.143 ns |
| 快速，0 °C | +0.202 ns | +0.010 ns | +1.205 ns | +0.125 ns |

本设计自身路径：建立 +0.226 ns，保持 +0.012 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | 由对应测试证明 | 已证明 |
| READS | 是 | 由对应测试证明 | 已证明 |
| JOB_CYCLES | 是 | 由对应测试证明 | 已证明 |
| HOST_ABI | 是 | 由对应测试证明 | 已证明 |
| REJECT |  | 由对应测试证明 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_RUNS | 是 | board.image_runs == True | 已证明 |
| BANDWIDTH | 是 | board.role_jobs_per_s.large >= 508.63（固定） | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| CDC | 是 | full_build.cdc_ok == True；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| CDC_SKEW | 是 | full_build.worst_max_skew_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| CDC_NET_DELAY | 是 | full_build.worst_net_delay_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：主机写好 A、B 的 DDR 地址、N（1 到 8,388,608）和结果块地址并发出 CONTROL.start 后，role 从 DDR 读出两个 int16 向量，把精确的有符号点积 sum(A[i]*B[i])（64 位补码）、sum(A[i])（64 位补码）和实际消耗的元素个数这三个 64 位值写进 DDR 的结果块，mailbox 第 0、1、2 字给出同样三个值，然后置 STATUS.done；仿真里各种长度和放置（含 N = 1、不是 128 字节整拍或 4 KiB 整页倍数的长度、起点在半拍处的向量、-32768 和 32767）都与 Python 参考逐位相同。
- **READS**：仿真里每个作业只读 A[0..N-1] 和 B[0..N-1] 所在的拍，每个向量的每拍只读一次，按 spec/ 定的判据用多拍突发读，只写结果块的 24 个字节；DDR_A_BEATS 和 DDR_B_BEATS 等于各条 DIMM 在这次作业里实际返回的读拍数。
- **JOB_CYCLES**：仿真里 JOB_CYCLES 不少于本作业第一个 DDR 读请求被接受到结果写被接受之间的 comp_clk 周期数，也不多于从 CONTROL.start 那次写到 STATUS 第一次读出 done 之间的 comp_clk 周期数。
- **HOST_ABI**：role 按 host ABI v2 工作：MAGIC 读出 role 的 id，ABI_VERSION 读出 2，STATUS 各位（busy、done、dma_busy、host_reject、ddr_online）按 ABI 的含义变化，CONTROL.clear 清掉 done 和 host_reject，JOB_CYCLES 和读拍数保持到下一次被接受的 start，DMA_* 装载器把主机数据写进 DDR，仿真验证。
- **REJECT**：参数不合法时（N 为 0 或大于 8,388,608，A、B 或结果块地址不是 64 的倍数，向量或结果块超出 4 GiB，忙时再次 start），role 拒绝这次 start：置 STATUS.host_reject，这次 start 不引起任何 DDR 访问或结果写，正在跑的作业照常完成，仿真验证。
- **BOARD**：板上跑 Verifier 的板测向量：随机 int16 向量（含 -32768 和 32767），长度包括很小的、不是 128 字节整拍或 4 KiB 整页倍数的，以及 N = 8,388,608 的大用例；每组的 DDR 结果块读回、mailbox 三个字和读拍数都与 Python 参考完全相同。
- **BOARD_RUNS**：板测时板子运行的是本单编译出的镜像（板子读出的 role id 和版本就是这次编译记录的）。
- **BANDWIDTH**：板上 N = 8,388,608 的大用例，按 JOB_CYCLES（comp_clk，5 ns）和读拍数（每拍 128 字节）算，读带宽至少是两条 DIMM 合计 34.13 GB/s 的一半，即 17.07 GB/s。
- **TIMING_SETUP**：在 shell 的时钟下（comp_clk 200 MHz，shell_clk 100 MHz）完整编译后，四个签核角的建立时间都收敛。
- **TIMING_HOLD**：完整编译后，四个签核角的保持时间都收敛。
- **TIMING_RECOVERY**：完整编译后，四个签核角的恢复时间都收敛。
- **TIMING_REMOVAL**：完整编译后，四个签核角的移除时间都收敛。
- **CDC**：shell_clk 和 comp_clk 之间的每个跨时钟约束在每个签核角都被分析到。
- **CDC_SKEW**：跨时钟总线（如异步 FIFO 的 Gray 指针）的 max-skew 约束在四个签核角都有非负余量。
- **CDC_NET_DELAY**：跨时钟路径的 net-delay 约束在四个签核角都有非负余量。

</details>

## 文件

- `rtl/`：7 个本单编写的文件，另有 4 个原样取自 Vulcan IP 库（async_mailbox, cdc_ram_lib, cdc_sync, host_image_load）。
- `tests/`：8 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
