# DDR4 流式 int16 点积

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-54ab21`，2026-12-25 结束。** 下面的数字都取自这张订单的报告，没有估算。

从 DDR4 读入两个最长 8 Mi 元素的 int16 向量，算出点积。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，ddr_stream shell |
| 上板 | 镜像已上板并正常启动；没有计入的向量测试 |
| FPGA | 17,589.8 ALM · 136 M20K · 32 DSP |
| 时序 | 4 个角全部收敛（计算时钟 200 MHz，shell 时钟 100 MHz）；本设计路径建立余量 +0.330 ns |
| 变异测试 | 没有一次跑完 |
| RTL | 10 个文件，1,941 行 |
| 用时 | 有效 5 小时 10 分（墙钟 7 小时 23 分） |

## 没有达到的

- BOARD（核心要求）没有测到。检查：board.vector_groups_not_passed == 0
- BANDWIDTH（核心要求）没有测到。检查：board.role_jobs_per_s.large >= 508.63（可降至 406.9）
- 变异测试：没有一次跑完。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.105 ns | +0.039 ns | +0.397 ns | +0.268 ns |
| 慢速，0 °C | +0.105 ns | +0.015 ns | +0.583 ns | +0.264 ns |
| 快速，100 °C | +0.203 ns | +0.012 ns | +0.961 ns | +0.146 ns |
| 快速，0 °C | +0.214 ns | +0.009 ns | +1.201 ns | +0.122 ns |

本设计自身路径：建立 +0.330 ns，保持 +0.013 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | 由对应测试证明 | 已证明 |
| REJECT | 是 | 由对应测试证明 | 已证明 |
| COUNTERS | 是 | 由对应测试证明 | 已证明 |
| HOST_ABI | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定） | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定） | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定） | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定） | 已证明 |
| CDC | 是 | full_build.cdc_ok == True | 已证明 |
| BOARD_RUNS | 是 | board.image_runs == True | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0 | 未测到 |
| BANDWIDTH | 是 | board.role_jobs_per_s.large >= 508.63（可降至 406.9） | 未测到 |

<details><summary>合同要求原文</summary>

- **FUNC**：In simulation of the top with a model of both DIMM ports, a start computes the exact signed sum(A[i]*B[i]) and sum(A[i]) as 64-bit two's-complement values and the number of elements the datapath consumed (N on a correct job), writes them as three little-endian 64-bit words (dot, sum(A), elements consumed) at the result address given in the mailbox, changing no other DDR byte (the rest of the result beat included), then sets STATUS.done; for random int16 vectors including -32768 and 32767 (all -32768 x -32768 too), N = 1, small sizes, lengths that are not a multiple of 64 elements (a 128-byte beat) or of 2048 elements (a 4 KiB page) with nonzero data (extremes included) past each vector's end, vectors crossing page (DIMM) boundaries, A and B whose pages start on the same and on opposite DIMMs, and a vector and a result block above 2 GiB flat with one vector ending exactly at the 4 GiB top, every result equal to a Python reference.
- **REJECT**：In simulation, a start is refused (STATUS.host_reject set, no DDR read or write, no result written, the counters of the last job unchanged) when N is 0 or above 8 Mi (8,388,608), when the A, B or result address is not a multiple of 128 bytes, when a vector or the result block would reach past the 4 GiB flat DDR (one beat past it included), while a host DMA transfer runs, or while a job is busy.
- **COUNTERS**：In simulation, after each job JOB_CYCLES holds the comp_clk cycles from the accepted start to done, no fewer than the comp_clk cycles between the start's register write and STATUS.done reading set at the ports less 16 cycles of crossing latency, and DDR_A_BEATS and DDR_B_BEATS the 128-byte read beats DIMM A and DIMM B returned to the job: together exactly 2 x ceil(N/64) (each vector read once), split between the DIMMs by address bit 12 of each beat; all three held from done until the next accepted start.
- **HOST_ABI**：In simulation, the role implements the host ABI (vulcan-ddr-host-abi/v2) at the board's register indexes: MAGIC reads the role id, ABI_VERSION reads 2, CONTROL start/clear and STATUS busy/done/dma_busy/host_reject/ddr_online behave as the ABI says, the mailbox words written through STAGE_ADDR/STAGE_DATA read back as written, and the DMA_* loader copies host data into DDR at the flat address it is given (DIMM = address bit 12).
- **LINT**：The RTL lints with no errors.
- **TIMING_SETUP**：The full build inside the ddr_stream shell meets setup in all four sign-off corners on every clock (comp_clk 200 MHz, shell_clk 100 MHz and the shell's own).
- **TIMING_HOLD**：The full build meets hold in all four sign-off corners on every clock.
- **TIMING_RECOVERY**：The full build meets recovery in all four sign-off corners.
- **TIMING_REMOVAL**：The full build meets removal in all four sign-off corners.
- **CDC**：Every clock-crossing constraint the shell's SDC applies is analysed with a positive slack in every corner.
- **BOARD_RUNS**：The board runs the delivered build's image (the role id and version it reports are the build's).
- **BOARD**：On the board, every vector group passes: random int16 vectors including -32768 and 32767 at tiny sizes (N = 1 and a few elements), lengths that are not a multiple of 64 elements or of 2048 elements (nonzero data past each end), a group above 2 GiB flat, and one large case of N = 8 Mi (8,388,608) elements with A and B starting on the same DIMM, each group's result beat read back through the shell equal byte for byte to a Python reference (its 24 result bytes, the rest of the beat still the poison uploaded in that group, every run), its DDR_A_BEATS and DDR_B_BEATS equal to the exact beat counts, and JOB_CYCLES recorded per job.
- **BANDWIDTH**：On the large case (N = 8 Mi, A and B starting on the same DIMM, 33,554,432 bytes read: 262,144 beats) the read bandwidth the board's own counts give, beats x 128 bytes over JOB_CYCLES x 5 ns, is at least half of the two DIMMs' combined 34.13 GB/s (17.07 GB/s: 508.63 jobs a second by JOB_CYCLES, at most 1.966 ms a job), accepted down to 40% (13.65 GB/s: 406.90 jobs a second) with the evidence of what limits it.

</details>

## 文件

- `rtl/`：10 个本单编写的文件。
- `tests/`：6 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
