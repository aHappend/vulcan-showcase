# 8 通道 PWM/定时器组

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261226-e8f056`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

8 路 32 位 PWM，可精确运行指定拍数，每个边沿都能核对。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 1,040 / 1,040 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 1,511.5 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +4.686 ns |
| 变异测试 | 122 个变异体，抓到 117 个；交付时 5 个没抓到。2 个改的是不驱动输出的内部信号，等价；2 个是 rvalid 为 0 时的 rdata，spec 不作要求；1 个属于合同写明的 2^32 缺口。 |
| RTL | 1 个文件，128 行 |
| 用时 | 有效 1 小时 55 分（墙钟 2 小时 4 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 5 个变异体没抓到。2 个改的是不驱动输出的内部信号，等价；2 个是 rvalid 为 0 时的 rdata，spec 不作要求；1 个属于合同写明的 2^32 缺口。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.163 ns | +0.037 ns | +0.361 ns | +0.239 ns |
| 慢速，0 °C | +0.105 ns | +0.002 ns | +0.582 ns | +0.235 ns |
| 快速，100 °C | +0.195 ns | +0.012 ns | +0.889 ns | +0.149 ns |
| 快速，0 °C | +0.198 ns | +0.010 ns | +1.163 ns | +0.127 ns |

本设计自身路径：建立 +4.686 ns，保持 +0.020 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC_CHANNEL | 是 | 由对应测试证明 | 已证明 |
| FUNC_RUN | 是 | 由对应测试证明 | 已证明 |
| FUNC_CLEAR | 是 | 由对应测试证明 | 已证明 |
| FUNC_BUSY_WRITES | 是 | 由对应测试证明 | 已证明 |
| FUNC_REGS | 是 | 由对应测试证明 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SIZE | 是 | board_check.vector_groups_can_fail >= 1000（固定） | 已证明 |
| BOARD_REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC_CHANNEL**：每个通道在运行中每拍按约定推进：pwm = 使能且 COUNT < DUTY（32 位无符号），pwm 为 1 时 HIGH_CYCLES 加 1；COUNT ≥ (PERIOD−1 mod 2^32) 时 COUNT 回 0、WRAPS 加 1，否则 COUNT 加 1。PERIOD=0 时周期为 2^32；PERIOD=1 时每拍回 0、每拍 WRAPS+1；COUNT 大于新 PERIOD−1 时下一拍回 0、WRAPS+1。仿真中 8 个通道读回的 COUNT、HIGH_CYCLES、WRAPS 与 Python 参考模型逐值相等，覆盖 DUTY=0、DUTY=PERIOD、DUTY>PERIOD、PERIOD=0、PERIOD=1 和未使能通道。
- **FUNC_RUN**：主机向 RUN 写 N（1 ≤ N < 2^32）后，所有使能的通道从同一拍开始恰好推进 N 拍，然后一起停住，COUNT 保持不变。运行期间 BUSY 读为 1，跑完后读为 0。下一次 RUN 从停住的 COUNT 继续。仿真覆盖 N=1、N=2 和 N ≥ 300,000。
- **FUNC_CLEAR**：写 CLEAR 把 8 个通道的 COUNT、HIGH_CYCLES、WRAPS 全部清零，PERIOD、DUTY、ENABLE 不变；不写 CLEAR 时，HIGH_CYCLES 和 WRAPS 跨运行累加（模 2^32）。
- **FUNC_BUSY_WRITES**：运行中（BUSY=1）对 RUN、CLEAR、ENABLE、PERIOD、DUTY 的写全部被忽略，运行结果与没有这些写时完全相同；写 RUN=0 不启动运行，BUSY 保持 0。
- **FUNC_REGS**：寄存器表按假设中的“寄存器表”实现：复位后所有寄存器读为 0；可读写寄存器写什么读回什么（低 32 位，高 32 位读为 0）；只读寄存器的写被忽略；未映射的索引读为 0，写入无效；每次读恰好有一个 reg_rvalid 脉冲应答，在 1023 拍以内。
- **TIMING_SETUP**：role 放进 softreg shell 做全编译后，在 100 MHz 的 shell 时钟下，四个签核 corner 的建立时间余量都不为负。
- **TIMING_HOLD**：同一次全编译中，四个签核 corner 的保持时间余量都不为负。
- **BOARD**：交付的镜像上板后，Verifier 的板测向量（每组一次随机配置加一次 RUN=N，然后读回 8 个通道的 COUNT、HIGH_CYCLES、WRAPS，期望值由 Python 参考模型算出、精确比较）3 遍全部通过，并且 3 遍读到的结果相同。
- **BOARD_SIZE**：板测向量至少有 1,000 组，每组都能在板上失败。
- **BOARD_REPLAY**：上板前，同一份板测向量用 board_replay 在 RTL 上全部通过。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：5 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：2 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
