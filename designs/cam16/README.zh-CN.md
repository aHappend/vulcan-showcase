# 16 项带掩码 CAM

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-2edab8`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

按掩码查键，返回最小命中项、对应值和命中数。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 32,000 / 32,000 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 1,783.7 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +4.437 ns |
| 变异测试 | 没有跑 |
| RTL | 1 个文件，160 行 |
| 用时 | 有效 5 小时 10 分（墙钟 9 小时 58 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：没有跑。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.203 ns | +0.036 ns | +0.212 ns | +0.253 ns |
| 慢速，0 °C | +0.105 ns | +0.006 ns | +0.592 ns | +0.245 ns |
| 快速，100 °C | +0.243 ns | +0.012 ns | +0.847 ns | +0.148 ns |
| 快速，0 °C | +0.227 ns | +0.010 ns | +1.224 ns | +0.124 ns |

本设计自身路径：建立 +4.437 ns，保持 +0.020 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | simulate.ops_balanced:FUNC >= 30000（固定） | 已证明 |
| MULTI_HIT | 是 | simulate.multi_hit_lookups:MULTI_HIT >= 2000（固定） | 已证明 |
| ALL_MISS | 是 | simulate.miss_lookups:ALL_MISS >= 2000（固定） | 已证明 |
| EDGE | 是 | 由对应测试证明 | 已证明 |
| BUS | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| FIT | 是 | full_build.fit_ok == True；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |
| BOARD_IMAGE | 是 | board.image_runs == True | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_OPS | 是 | board.vector_groups_passed >= 30000（固定）；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_FILE_OPS | 是 | compute.board_ops >= 30000（固定） | 已证明 |
| BOARD_LOOKUPS | 是 | compute.board_lookups >= 15000（固定） | 已证明 |
| BOARD_MULTI | 是 | compute.board_multi_hit >= 2000（固定） | 已证明 |
| BOARD_MISS | 是 | compute.board_all_miss >= 2000（固定） | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：在仿真中经寄存器总线跑至少 30,000 次随机的写入、失效和查找，其中查找至少 15,000 次（每次写入和失效后按项号读回该项）。每次读回的查找结果（是否命中、最小命中项号、对应值、命中项数）、项内容和三个计数器都与 Python 参考模型一致。测试在 METRICS 中记下 ops、lookups，以及 ops_balanced = min(ops, 2 × lookups)；检查 ops_balanced ≥ 30,000，就是同时检查总操作数 ≥ 30,000 和查找数 ≥ 15,000。
- **MULTI_HIT**：在仿真中随机写表并故意构造至少 2,000 次多项命中的查找（命中数至少 2），每次的结果都与参考模型一致，项号和值取最小的命中项；这类查找的次数记入 METRICS。
- **ALL_MISS**：在仿真中随机写表并故意构造至少 2,000 次全不命中的查找，每次的结果都与参考模型一致；这类查找的次数记入 METRICS。
- **EDGE**：边界用例全部与参考模型一致：复位后的值；掩码全 0（匹配任意键）和全 1；第 0 项和第 15 项；16 项全部命中（命中数 16）；覆盖一个有效项；让无效项失效；查找之后再改表，RESULT 保持不变；CMD 写之后紧接下一拍写 LOOKUP，查找看到的是新表；CMD 的空操作码不改表、不计数；三个计数器每类操作恰好加 1；未定义地址读出 0。
- **BUS**：寄存器总线符合 softreg shell 的协议：每次读在 16 个 clk 周期内恰好回一个 reg_rvalid 脉冲，没有读时不出现 reg_rvalid；紧跟在 LOOKUP 写之后的下一拍发出的 RESULT 读，返回的就是这次查找的结果。
- **LINT**：RTL 经 lint 没有错误。
- **FIT**：在 LongsPeak softreg shell 内的全编译能完成布局布线，并生成可烧写的镜像。
- **TIMING_SETUP**：全编译在 shell 的 100 MHz 时钟下时序收敛：四个角上的最差建立余量不小于 0。
- **TIMING_HOLD**：全编译四个角上的最差保持余量不小于 0。
- **TIMING_RECOVERY**：全编译四个角上的最差 recovery 余量不小于 0。
- **TIMING_REMOVAL**：全编译四个角上的最差 removal 余量不小于 0。
- **REPLAY**：上板之前，用 board_replay 在仿真中跑一遍板测向量，所有向量组都通过。
- **BOARD_IMAGE**：板上运行的确实是本次交付的镜像。
- **BOARD**：上板跑随机的写入、失效和查找（包括故意制造的多项命中和全不命中），每个向量组读回的值都与 Python 参考模型算出的一致。
- **BOARD_OPS**：板测至少有 30,000 个向量组通过；板测文件每组恰好是一次操作（写入、失效或查找），没有别的组，所以这就是至少 30,000 次操作。
- **BOARD_FILE_OPS**：生成板测向量的 compute 程序报告文件中至少有 30,000 次操作，与 BOARD_OPS 相互印证。
- **BOARD_LOOKUPS**：板测文件中至少 15,000 组是查找；这个数由生成板测向量的 compute 程序报告。
- **BOARD_MULTI**：板测文件中至少 2,000 组是多项命中的查找；这个数由生成板测向量的 compute 程序报告。
- **BOARD_MISS**：板测文件中至少 2,000 组是全不命中的查找；这个数由生成板测向量的 compute 程序报告。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：8 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：2 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
