# RV32IM 执行单元

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-58a312`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

寄存器堆加 RV32I 运算和 M 扩展，主机逐条给指令字。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 50,000 / 50,000 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 2,007.7 ALM · 0 M20K · 4 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +1.830 ns |
| 变异测试 | 62 个变异体，抓到 59 个；交付时 3 个没抓到。报告没有对它们下结论。 |
| RTL | 1 个文件，152 行；另有 1 个文件（342 行）取自引擎 IP 库 |
| 用时 | 有效 6 小时 50 分（墙钟 12 小时 3 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 3 个变异体没抓到。报告没有对它们下结论。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.119 ns | +0.038 ns | +0.342 ns | +0.276 ns |
| 慢速，0 °C | +0.090 ns | +0.012 ns | +0.639 ns | +0.265 ns |
| 快速，100 °C | +0.153 ns | +0.013 ns | +1.059 ns | +0.168 ns |
| 快速，0 °C | +0.163 ns | +0.010 ns | +1.273 ns | +0.148 ns |

本设计自身路径：建立 +1.830 ns，保持 +0.014 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | simulate.instructions_checked:FUNC >= 100000（固定） | 已证明 |
| DIV_SPEC | 是 | 由对应测试证明 | 已证明 |
| REGS | 是 | 由对应测试证明 | 已证明 |
| ILLEGAL | 是 | 由对应测试证明 | 已证明 |
| STATUS | 是 | 由对应测试证明 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SCALE | 是 | board.vector_groups_passed >= 50000（固定）；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_IMAGE | 是 | board.image_runs == True | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0，条件 spacing_cycles 128；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：主机写入的 27 条合法指令（OP 的 ADD、SUB、SLL、SLT、SLTU、XOR、SRL、SRA、OR、AND，OP-IMM 的 ADDI、SLTI、SLTIU、XORI、ORI、ANDI、SLLI、SRLI、SRAI，以及 MUL、MULH、MULHSU、MULHU、DIV、DIVU、REM、REMU）读源寄存器、算出结果写回 rd，结果按 RISC-V 非特权规范，与 Python 参考模型逐位相同；仿真在顶层上跑至少 100,000 条寄存器之间有依赖的随机指令，外加定向边界用例，每条之后读回 rd，最后读全部 32 个寄存器。
- **DIV_SPEC**：除零和有符号溢出按 RISC-V 规范：除数为 0 时 DIV 得 -1（0xFFFFFFFF），DIVU 得 0xFFFFFFFF，REM、REMU 得被除数；DIV(0x80000000, -1) 得 0x80000000，REM(0x80000000, -1) 得 0。
- **REGS**：主机可以直接写 x1..x31 中任一个寄存器来设初值，也可以读 x0..x31 中任一个；x0 恒读 0：主机写 x0、或 rd=x0 的指令，都不改变它。
- **ILLEGAL**：除上述 27 条合法指令以外的任何 32 位指令字（包括 LUI、AUIPC、load、store、分支、跳转、FENCE、SYSTEM、低两位不是 11 的字、保留的 funct3/funct7、SLLI/SRLI/SRAI 的 imm[11:5] 不合规的编码），状态寄存器都报非法，而且 32 个寄存器全部不变。
- **STATUS**：主机读一个状态寄存器就能知道上一条指令是否已经做完（执行中读到忙，做完读到完成），以及它是否非法；读到完成时，rd 里已经是这条指令的结果。
- **BOARD**：在板子上跑板测向量：随机指令序列（寄存器之间有依赖，约 5% 是非法指令字），每条之后读状态和目的寄存器，最后读全部 32 个寄存器；读到的值与 Python 参考模型逐位相同，每一组都通过，并且每一组在什么都不做的板子上都会失败。
- **BOARD_SCALE**：同一次板测里通过（并且能失败）的向量组不少于 50,000 组，即至少 50,000 条随机指令，每条一组。
- **BOARD_IMAGE**：板测时板子运行的确实是本订单交付的那次全编译生成的镜像。
- **REPLAY**：上板之前，同一份板测向量在仿真里重放（board_replay），每组都通过。
- **TIMING_SETUP**：放进 softreg shell 全编译后，在 shell 的 100 MHz 时钟下，四个角的建立时间余量都不为负。
- **TIMING_HOLD**：全编译后四个角的保持时间余量都不为负。
- **TIMING_RECOVERY**：全编译后四个角的恢复时间（recovery）余量都不为负。
- **TIMING_REMOVAL**：全编译后四个角的移除时间（removal）余量都不为负。
- **LINT**：RTL 通过 lint，没有错误。

</details>

## 文件

- `rtl/`：1 个本单编写的文件，另有 1 个原样取自 Vulcan IP 库（rv_muldiv）。
- `tests/`：6 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：2 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- 1 个文件的注释里引用了引擎内部的作业编号，发布时换成了 `[engine job]`，代码没有改动。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
