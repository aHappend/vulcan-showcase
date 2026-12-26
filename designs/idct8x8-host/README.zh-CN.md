# 8×8 二维反 DCT

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-598a86`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

JPEG 用反 DCT，精度满足 IEEE 1180-1990。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 60,013 / 60,013 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 4,509.7 ALM · 0 M20K · 46 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +4.252 ns |
| 变异测试 | 没有一次跑完 |
| RTL | 1 个文件，150 行；另有 2 个文件（189 行）取自引擎 IP 库 |
| 用时 | 有效 6 小时 47 分（墙钟 12 小时 4 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：没有一次跑完。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.144 ns | +0.037 ns | +0.298 ns | +0.278 ns |
| 慢速，0 °C | +0.105 ns | +0.013 ns | +0.456 ns | +0.265 ns |
| 快速，100 °C | +0.233 ns | +0.012 ns | +0.877 ns | +0.165 ns |
| 快速，0 °C | +0.234 ns | +0.010 ns | +1.171 ns | +0.139 ns |

本设计自身路径：建立 +4.252 ns，保持 +0.018 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| ACC_1180 | 是 | 由对应测试证明 | 已证明 |
| SPECIAL | 是 | 由对应测试证明 | 已证明 |
| SAT | 是 | 由对应测试证明 | 已证明 |
| STREAM | 是 | 由对应测试证明 | 已证明 |
| FUNC_ANY | 是 | 由对应测试证明 | 已证明 |
| LINT | 是 | lint.errors == 0 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SCALE | 是 | board.vector_groups_passed >= 60013（固定）；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_1180_PEAK | 是 | compute.ieee1180_peak_max <= 1（固定） | 已证明 |
| BOARD_1180_PMSE | 是 | compute.ieee1180_pmse_max <= 0.06（固定） | 已证明 |
| BOARD_1180_OMSE | 是 | compute.ieee1180_omse_max <= 0.02（固定） | 已证明 |
| BOARD_1180_PME | 是 | compute.ieee1180_pme_max <= 0.015（固定） | 已证明 |
| BOARD_1180_OME | 是 | compute.ieee1180_ome_max <= 0.0015（固定） | 已证明 |
| BOARD_SPECIAL_PEAK | 是 | compute.special_peak_max <= 1（固定） | 已证明 |
| BOARD_SPECIAL_ZERO | 是 | compute.special_zero_nonzero == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |

<details><summary>合同要求原文</summary>

- **ACC_1180**：在顶层 idct8x8_host 上经寄存器总线跑 IEEE 1180-1990 的完整流程：(L,H) 为 (256,255)、(5,5)、(300,300) 三个范围，每个范围正、负号各 10,000 块，共 60,000 块；与双精度 IDCT 取整并饱和到 -256..255 的结果比，每个集合都要满足峰值误差 ≤1、每像素均方误差 ≤0.06、整体均方误差 ≤0.02、每像素均值误差绝对值 ≤0.015、整体均值误差绝对值 ≤0.0015，并且全 0 输入得到全 0 输出。
- **SPECIAL**：特殊块：全 0 系数块输出全 0；只有直流系数 (0,0) 非零、或只有最高频系数 (7,7) 非零的块，各取 -2048、-1024、-1、1、1023、2047 这 6 个值，每个输出与双精度 IDCT 取整并饱和后的结果相差不超过 1。
- **SAT**：输出饱和到 -256..255：精确 IDCT 值大于 256 的像素输出正好是 255，小于 -257 的像素输出正好是 -256，任何输出都不超出 -256..255。
- **STREAM**：连续处理很多块：复位后不再复位，一块接一块写系数、读结果（包括总线上每拍一次访问、写完马上读的情况，也包括访问间隔很长的情况），每块的结果都对应它自己的系数，已完成块数计数器每块正好加 1；每次读在 1023 拍内只有一拍 reg_rvalid 作答。
- **FUNC_ANY**：对不是由 1180 生成器产生的系数块（12 位全范围随机、稀疏、各系数取极值的块，以及每个 16 位槽高 4 位为任意值的写入），每个输出与双精度 IDCT 取整并饱和后的结果相差不超过 1。
- **LINT**：RTL 用 lint 检查没有错误。
- **BOARD**：上板测试的每个向量组都通过：主机按寄存器写入每块系数、读回结果，每个结果与 spec/ 中逐位精确的定点模型的输出完全相等，并且已完成块数计数器每组正好加 1。
- **BOARD_SCALE**：上板向量包含 1180 的全部 60,000 块和 SPECIAL 的 13 个特殊块，每块单独一个向量组，同一次板测通过的组数不少于 60,013。
- **BOARD_1180_PEAK**：生成上板向量的 compute 程序，按 1180 的统计方法把上板期望输出和双精度 IDCT 取整结果比，六个集合里最大的峰值误差 ieee1180_peak_max 不超过 1。
- **BOARD_1180_PMSE**：同一个 compute 程序算出的六个集合里最大的每像素均方误差 ieee1180_pmse_max 不超过 0.06。
- **BOARD_1180_OMSE**：同一个 compute 程序算出的六个集合里最大的整体均方误差 ieee1180_omse_max 不超过 0.02。
- **BOARD_1180_PME**：同一个 compute 程序算出的六个集合里最大的每像素均值误差绝对值 ieee1180_pme_max 不超过 0.015。
- **BOARD_1180_OME**：同一个 compute 程序算出的六个集合里最大的整体均值误差绝对值 ieee1180_ome_max 不超过 0.0015。
- **BOARD_SPECIAL_PEAK**：同一个 compute 程序对 13 个特殊块的上板期望输出，算出它们相对双精度 IDCT 取整并饱和后结果的最大峰值误差 special_peak_max，不超过 1。
- **BOARD_SPECIAL_ZERO**：同一个 compute 程序报告全 0 系数块的上板期望输出里非零值的个数 special_zero_nonzero，必须为 0。
- **TIMING_SETUP**：放进 softreg shell 的全编译在 100 MHz 下四个角的建立时间余量都不小于 0。
- **TIMING_HOLD**：全编译四个角的保持时间余量都不小于 0。
- **TIMING_RECOVERY**：全编译四个角的恢复时间余量都不小于 0。
- **TIMING_REMOVAL**：全编译四个角的移除时间余量都不小于 0。

</details>

## 文件

- `rtl/`：1 个本单编写的文件，另有 2 个原样取自 Vulcan IP 库（idct8x8）。
- `tests/`：6 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：2 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
