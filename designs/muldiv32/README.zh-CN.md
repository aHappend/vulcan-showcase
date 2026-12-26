# RISC-V M 扩展乘除法单元

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-744284`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

全部 8 条乘除取余指令，含除零和有符号溢出。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 30,200 / 30,200 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 572.3 ALM · 0 M20K · 4 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +5.642 ns |
| 变异测试 | 51 个变异体，抓到 51 个；交付时 0 个没抓到 |
| RTL | 1 个文件，101 行；另有 1 个文件（342 行）取自引擎 IP 库 |
| 用时 | 有效 8 小时 18 分（墙钟 13 小时 0 分） |

## 没有达到的

- 合同里的每条要求都已证明。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.117 ns | +0.039 ns | +0.287 ns | +0.253 ns |
| 慢速，0 °C | +0.105 ns | +0.011 ns | +0.604 ns | +0.241 ns |
| 快速，100 °C | +0.201 ns | +0.013 ns | +1.049 ns | +0.158 ns |
| 快速，0 °C | +0.214 ns | +0.011 ns | +1.288 ns | +0.131 ns |

本设计自身路径：建立 +5.642 ns，保持 +0.017 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | simulate.ops_checked:FUNC >= 20000（固定） | 已证明 |
| SPECIAL | 是 | 由对应测试证明 | 已证明 |
| HANDSHAKE | 是 | 由对应测试证明 | 已证明 |
| REGS |  | 由对应测试证明 | 已证明 |
| LATENCY |  | simulate.max_latency_cycles:LATENCY <= 64（固定） | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0，在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SCALE | 是 | board.vector_groups_passed >= 30200（固定），在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0，条件 spacing_cycles 96；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：8 条指令 MUL、MULH、MULHSU、MULHU、DIV、DIVU、REM、REMU 的结果都按 RISC-V 规范（M 扩展一章），与 Verifier 按规范独立写的 Python 参考模型逐位相同；仿真经寄存器总线驱动，至少检查 20,000 次运算，包括扩展边界集两两组合、随机操作数，以及除法每一种被除数有效位长度。
- **SPECIAL**：除以 0 和有符号溢出（-2^31 除以 -1）按规范的表给出结果：DIV 除以 0 得 -1，DIVU 得 0xFFFFFFFF，REM 和 REMU 得被除数；溢出时 DIV 得 -2^31，REM 得 0；每个结果都对照手算的期望值，期望值不来自参考模型。
- **HANDSHAKE**：主机写 OPA、OPB，再写 CMD 启动一次运算；STATUS.BUSY 从接受启动起为 1，直到结果写入 RESULT；STATUS.DONE 在这段时间为 0，结果就绪后为 1，并保持到下一次启动被接受；忙时写 CMD 被忽略并计入 OPS_REFUSED；忙时改写 OPA 或 OPB 不影响正在算的运算。
- **REGS**：寄存器映射按假设一节实现：ID 读出常数，OPA、OPB、CMD 能读回，OPS_DONE 和 OPS_REFUSED 按次数加 1，复位值与映射一致，未定义的索引读 0，只读寄存器和未定义索引的写入不起作用。
- **LATENCY**：每次运算最坏情况在 64 个时钟内完成：从 CMD 写入被采样的那个沿，到 STATUS 寄存器变成 DONE=1 的那个沿；测试要包含最慢的一类除法（DIV、DIVU、REM、REMU 的被除数绝对值有 32 个有效位）。
- **TIMING_SETUP**：在 LongsPeak softreg shell 里以 100 MHz 全编译，四个角的建立时间余量都不为负。
- **TIMING_HOLD**：同一次全编译，四个角的保持时间余量都不为负。
- **TIMING_RECOVERY**：同一次全编译，四个角的 recovery 余量都不为负。
- **TIMING_REMOVAL**：同一次全编译，四个角的 removal 余量都不为负。
- **BOARD**：上板用交付构建的镜像，跑 30,000 组随机操作数（8 条指令平均分配），再加 0、1、-1、最大正数、最小负数两两组合乘以 8 条指令的 200 组；每组的结果都和 Python 参考模型逐位相同，整份文件每组都通过。
- **BOARD_SCALE**：同一次板测通过的向量组至少有 30,200 组，每组一次运算。
- **REPLAY**：上板前，把同一份板测向量在仿真里重放一遍，访问间隔 96 拍，每组都通过。

</details>

## 文件

- `rtl/`：1 个本单编写的文件，另有 1 个原样取自 Vulcan IP 库（rv_muldiv）。
- `tests/`：3 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- 1 个文件的注释里引用了引擎内部的作业编号，发布时换成了 `[engine job]`，代码没有改动。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
