# 加权轮询仲裁器

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261226-3b74ef`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

8 路、4 位权重，授权序列逐拍回放并核对。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 304 / 304 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 282.5 ALM · 4 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +5.959 ns |
| 变异测试 | 140 个变异体，抓到 110 个；交付时 30 个没抓到。逐个看过：在端口上看得到差异的，都只改 reg_rvalid 为 0 时的 reg_rdata，这是 spec 不规定的。 |
| RTL | 2 个文件，216 行 |
| 用时 | 有效 1 小时 41 分（墙钟 1 小时 44 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 30 个变异体没抓到。逐个看过：在端口上看得到差异的，都只改 reg_rvalid 为 0 时的 reg_rdata，这是 spec 不规定的。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.145 ns | +0.041 ns | +0.304 ns | +0.282 ns |
| 慢速，0 °C | +0.105 ns | +0.004 ns | +0.455 ns | +0.276 ns |
| 快速，100 °C | +0.161 ns | +0.010 ns | +0.831 ns | +0.164 ns |
| 快速，0 °C | +0.168 ns | +0.008 ns | +1.101 ns | +0.144 ns |

本设计自身路径：建立 +5.959 ns，保持 +0.015 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | simulate.beats_checked:FUNC >= 1000000（固定） | 已证明 |
| CORNER | 是 | 由对应测试证明 | 已证明 |
| ONEHOT | 是 | 由对应测试证明 | 已证明 |
| RATE | 是 | simulate.overhead_cycles:RATE <= 16（固定） | 已证明 |
| REGS | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| TIMING | 是 | full_build.violations_count == 0；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_ROLE |  | full_build.role_worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| REPLAY | 是 | board_replay.vector_groups_not_passed == 0 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_ALLREQ | 是 | board.board:BOARD_ALLREQ == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SINGLE | 是 | board.board:BOARD_SINGLE == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_ZERO | 是 | board.board:BOARD_ZERO == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SIZE | 是 | board.vector_groups_passed >= 270（固定）；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：随机权重、随机请求（请求密度有高有低）、LEN=4096 的多段序列，读回的每拍授权与 Python 参考模型（按“仲裁规则”一条）逐拍完全相同，仿真累计比对至少 1,000,000 拍。
- **CORNER**：定向情况的授权与参考模型逐拍相同：全请求、单路请求（每一路各一次）、权重全 0（有请求也没有授权）、权重全 1、权重全 15、权重 0 和非 0 混合、持有者中途停请求和整拍无请求、LEN=1、LEN=1024 和 LEN=4096；其中必须包含用户确认的例子：w0=3、w1=3、其余为 0，请求 {0,1}、{1}、{0,1}、{0,1}、{0,1}，授权依次是 0、1、1、1、0。
- **ONEHOT**：在 FUNC 和 CORNER 的每一拍上，授权向量最多一位为 1；授权的那一路必须在这一拍有请求且权重不为 0；只要有符合条件的请求，就一定有授权。
- **RATE**：启动后每个时钟周期送一拍请求给仲裁器：一次运行从 START 被接受到 STATUS.DONE 置 1，不超过 LEN+16 个 clk 周期（在 LEN=1、1024、4096 上测，取最大的超出量）。
- **REGS**：寄存器接口按假设中的寄存器图工作：ID 和各寄存器的复位值；LEN 为 0 或大于 4096 时拒绝 START（置 ERR，不运行，RUN_COUNT 不变）；BUSY 期间的 START 和对 LEN、WEIGHTS、REQ 的写被忽略；每次被接受的 START 都从初始状态开始，同一组输入跑两遍，授权相同；DONE、RUN_COUNT、LAST_GRANTS 正确；未定义的索引读 0；REQ 窗口写后能读回。
- **LINT**：RTL 用 lint 检查没有错误。
- **TIMING**：放进 softreg shell 全编译，在 100 MHz 的 clk 下四个角都签核通过，没有违例路径（setup、hold、recovery、removal 都算）。
- **TIMING_ROLE**：全编译中进出 role 的路径，最差 setup 余量不小于 0。
- **REPLAY**：上板前，同一份板测向量在 board_replay 上（仿真里的 RTL 加寄存器总线模型）每组都通过。
- **BOARD**：在 LongsPeak 板上，用全编译出的镜像跑板测向量，每组都通过：每组是一段完整运行，读回的授权和 Python 参考模型逐拍相同，3 遍结果一致。
- **BOARD_ALLREQ**：板测向量中 id 为 BOARD_ALLREQ 的组在板上通过：LEN=4096，每拍 8 路全部请求，权重为随机的非 0 值，授权与参考模型逐拍相同。
- **BOARD_SINGLE**：板测向量中 id 为 BOARD_SINGLE 的组在板上通过：LEN=4096，每拍最多一路请求，8 路每一路都轮到过若干段（单独请求一段，连续长度超过和不超过它的权重都有，中间夹有全无请求的拍），授权与参考模型逐拍相同。
- **BOARD_ZERO**：板测向量中 id 为 BOARD_ZERO 的组在板上通过：LEN=4096，权重全 0、请求随机且不全为 0，读回的授权每拍都为 0，LAST_GRANTS 为 0，RUN_COUNT 增加 1，STATUS.DONE 为 1。
- **BOARD_SIZE**：板上通过的组至少 270 个。

</details>

## 文件

- `rtl/`：2 个本单编写的文件。
- `tests/`：8 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：2 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
