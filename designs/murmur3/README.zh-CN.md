# MurmurHash3 哈希

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261226-980632`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

MurmurHash3_x86_32，输入 0 到 4,096 字节，种子由主机设定。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 5,386 / 5,386 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 416.0 ALM · 2 M20K · 12 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +6.242 ns |
| 变异测试 | 181 个变异体，抓到 166 个；交付时 15 个没抓到（之后又跑了 2 次）。报告没有对它们下结论。 |
| RTL | 2 个文件，228 行 |
| 用时 | 有效 1 小时 42 分（墙钟 1 小时 46 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 15 个变异体没抓到。报告没有对它们下结论。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.184 ns | +0.037 ns | +0.361 ns | +0.285 ns |
| 慢速，0 °C | +0.105 ns | +0.017 ns | +0.526 ns | +0.277 ns |
| 快速，100 °C | +0.220 ns | +0.014 ns | +0.950 ns | +0.165 ns |
| 快速，0 °C | +0.219 ns | +0.009 ns | +1.191 ns | +0.146 ns |

本设计自身路径：建立 +6.242 ns，保持 +0.021 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | 由对应测试证明 | 已证明 |
| KAT | 是 | 由对应测试证明 | 已证明 |
| ERR |  | 由对应测试证明 | 已证明 |
| REPLAY | 是 | board_replay.vector_groups_not_passed == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SCALE | 是 | board.vector_groups_passed >= 5129（固定）；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：在仿真中经寄存器总线写入任意 32 位种子和长度 0 到 4096 的任意字节段（字节按小端装入 64 位数据字），启动后读回的 32 位哈希与按原作者 C 代码（MurmurHash3_x86_32）写的 Python 参考模型逐位相同，且结果只取决于种子和前“长度”个字节，缓冲区里更早写入的其余字节不影响结果。
- **KAT**：在仿真中按 SMHasher 的 VerificationTest 过程在单元上算：键 {0,1,…,i-1} 用种子 256-i 求哈希（i = 0..255），把 256 个哈希按小端拼成 1,024 字节再用种子 0 求哈希，结果等于原作者公布的校验值 0xB0F57EE3。
- **ERR**：长度大于 4096 的启动、单元忙时的启动都不会让单元挂死或改坏已有结果：前者被拒绝并在状态寄存器置错误位，后者被忽略，此后合法的一段仍算出正确哈希（仿真中验证）。
- **REPLAY**：板测向量文件在 board_replay 的寄存器总线模型上（默认间隔和写后紧跟访问两种节奏）全部组通过。
- **TIMING_SETUP**：在 shell 的 100 MHz 时钟下全编译，四个签核角的建立余量都不为负。
- **TIMING_HOLD**：在 shell 的 100 MHz 时钟下全编译，四个签核角的保持余量都不为负。
- **TIMING_RECOVERY**：全编译的恢复时间余量（recovery）不为负。
- **TIMING_REMOVAL**：全编译的移除时间余量（removal）不为负。
- **BOARD**：在 LongsPeak 板上用交付的全编译镜像跑板测向量，每一组读回的哈希都与 Python 参考模型逐位相同，3 遍结果一致。
- **BOARD_SCALE**：同一次板测通过的组不少于 5,129 组：约 5,000 段随机长度（0 到 4096 均匀）、随机内容、随机种子，加上长度 0 到 64 和 4033 到 4096 每个长度各一段。
- **LINT**：RTL 的 lint 没有错误。

</details>

## 文件

- `rtl/`：2 个本单编写的文件。
- `tests/`：6 个测试和参考模型文件。
- `bench/`：2 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- 1 个文件的注释里引用了引擎内部的作业编号，发布时换成了 `[engine job]`，代码没有改动。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
