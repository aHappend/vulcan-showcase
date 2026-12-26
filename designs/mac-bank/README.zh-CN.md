# 乘累加器组

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261224-e3d092`，2026-12-25 结束。** 下面的数字都取自这张订单的报告，没有估算。

8 路 64 位乘累加通道，主机经寄存器直接操作。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 10 / 10 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 976.7 ALM · 0 M20K · 3 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +5.905 ns |
| 布局种子 | seed 1 在shell 路径上建立 -0.011 ns；交付 seed 2 |
| 变异测试 | 127 个变异体，抓到 115 个；交付时 12 个没抓到。报告只说明了 20 号：它暴露了一个没测到的情况（读在途时复位），不属于任何合同要求；其余 11 个没有说明。 |
| RTL | 1 个文件，170 行 |
| 用时 | 有效 5 小时 17 分（墙钟 5 小时 50 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 12 个变异体没抓到。报告只说明了 20 号：它暴露了一个没测到的情况（读在途时复位），不属于任何合同要求；其余 11 个没有说明。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.087 ns | +0.036 ns | +0.184 ns | +0.235 ns |
| 慢速，0 °C | +0.073 ns | +0.014 ns | +0.354 ns | +0.233 ns |
| 快速，100 °C | +0.108 ns | +0.013 ns | +0.721 ns | +0.151 ns |
| 快速，0 °C | +0.128 ns | +0.010 ns | +0.941 ns | +0.130 ns |

本设计自身路径：建立 +5.905 ns，保持 +0.026 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| ADD | 是 | 由对应测试证明 | 已证明 |
| MAC | 是 | 由对应测试证明 | 已证明 |
| CLEAR | 是 | 由对应测试证明 | 已证明 |
| COUNT | 是 | 由对应测试证明 | 已证明 |
| REGMAP | 是 | 由对应测试证明 | 已证明 |
| B2B | 是 | 由对应测试证明 | 已证明 |
| LINT | 是 | lint.errors == 0 | 已证明 |
| TIMING_SCREEN |  | fast_sta.worst_setup_slack_ns >= 0（固定），条件 clocks {"clk": 10} | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定） | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定） | 已证明 |
| TIMING_ROLE | 是 | full_build.role_worst_setup_slack_ns >= 0（固定） | 已证明 |
| BOARD_REPLAY | 是 | board_replay.vector_groups_not_passed == 0 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0 | 已证明 |
| BOARD_IMAGE | 是 | board.image_runs == True | 已证明 |

<details><summary>合同要求原文</summary>

- **ADD**：向 ADD[i]（下标 0x10+i，i=0..7）写 64 位值 v，累加器 i 变为 (ACC[i] + v) mod 2^64，其余通道不变。
- **MAC**：向 MAC[i]（下标 0x18+i）写 {a[63:32], b[31:0]}，a、b 按有符号 32 位补码解释，累加器 i 加上精确的有符号 64 位乘积 a×b（模 2^64 回绕），包括 INT32_MIN×INT32_MIN 等边界值。
- **CLEAR**：向 CLEAR（下标 2）写掩码，wdata[7:0] 中为 1 的通道的 ACC 和 CNT 清零，其余通道不变，高位忽略；GLOBAL_OPS 不受影响。
- **COUNT**：CNT[i]（下标 0x28+i，只读）为自上次清零（或复位）以来对通道 i 的 ADD 与 MAC 写次数，GLOBAL_OPS（下标 1，只读）为复位以来全部 ADD 与 MAC 写次数，CLEAR 不计数也不清 GLOBAL_OPS（计数位宽与回绕见假设，不在本项测量之内）。
- **REGMAP**：寄存器映射按合同地址表：ID（下标 0）读出常数 0x4D414342414E4B01，ACC[i]（下标 0x20+i）读出当前累加值，地址表以外的全部地址及只写地址读出 0，写只读或未定义地址不改变任何状态，复位后所有 ACC、CNT、GLOBAL_OPS 为 0，每次读恰好回一个 reg_rvalid 且在 1023 个时钟内。
- **B2B**：主机每个时钟周期连续写（ADD、MAC、CLEAR 任意混合，包括连续写同一通道）时每一次写都被吸收并按写入顺序生效，不丢失、不合并，之后读回的 ACC、CNT、GLOBAL_OPS 与参考模型一致。
- **LINT**：RTL 经 lint（slang 与 Verilator）无错误。
- **TIMING_SCREEN**：Quartus 时序筛查在 shell 的 100 MHz 时钟（10 ns）下建立时间余量不为负。
- **TIMING_SETUP**：嵌入 softreg shell 的全编译在四个角上建立时间最差余量不为负（签核）。
- **TIMING_HOLD**：嵌入 softreg shell 的全编译在四个角上保持时间最差余量不为负（签核）。
- **TIMING_ROLE**：全编译中进出 mac_bank 自身路径的建立时间余量不为负。
- **BOARD_REPLAY**：板测向量在 board_replay 仿真中全部向量组通过。
- **BOARD**：上板运行随机生成的 ADD/MAC 混合向量（约 2000 次操作，覆盖负数、INT32_MIN×INT32_MIN、模 2^64 回绕和部分掩码的 CLEAR），每组读回全部 8 个 ACC 和 CNT 及 GLOBAL_OPS 的增量，与 Python 参考模型逐一相符，连跑 3 遍全部向量组通过。
- **BOARD_IMAGE**：板上确实运行的是本订单交付的这次构建的镜像。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：3 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
