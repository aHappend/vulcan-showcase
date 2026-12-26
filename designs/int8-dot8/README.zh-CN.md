# 8 路 INT8 点积

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-228895`，2026-12-25 结束。** 下面的数字都取自这张订单的报告，没有估算。

每次写入两组 8 个有符号 INT8，算出点积。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 2,500 / 2,500 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 274.8 ALM · 0 M20K · 8 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +6.443 ns |
| 变异测试 | 48 个变异体，抓到 43 个；交付时 5 个没抓到（之后又跑了 1 次）。判为等价，或只在 spec 未规定的地方不同；没有运行来证明。 |
| RTL | 1 个文件，98 行 |
| 用时 | 有效 8 小时 1 分（墙钟 12 小时 13 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 5 个变异体没抓到。判为等价，或只在 spec 未规定的地方不同；没有运行来证明。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.210 ns | +0.037 ns | +0.348 ns | +0.238 ns |
| 慢速，0 °C | +0.105 ns | +0.008 ns | +0.532 ns | +0.230 ns |
| 快速，100 °C | +0.208 ns | +0.012 ns | +0.924 ns | +0.146 ns |
| 快速，0 °C | +0.211 ns | +0.007 ns | +1.173 ns | +0.131 ns |

本设计自身路径：建立 +6.443 ns，保持 +0.016 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | 由对应测试证明 | 已证明 |
| ACCUM | 是 | 由对应测试证明 | 已证明 |
| PIPE | 是 | 由对应测试证明 | 已证明 |
| DOT_LATEST | 是 | 由对应测试证明 | 已证明 |
| STATUS | 是 | 由对应测试证明 | 已证明 |
| BUS | 是 | 由对应测试证明 | 已证明 |
| LINT | 是 | lint.errors == 0 | 已证明 |
| SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0 | 已证明 |
| BOARD_IMAGE | 是 | board.image_runs == True | 已证明 |
| BOARD_SIZE | 是 | board_check.vector_groups >= 2000（固定） | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC**：Each launch (a write to B) computes DOT = sum over i = 0..7 of A[i]*B[i], where A[i] and B[i] are signed int8 lanes (lane i = bits 8i+7..8i, little-endian), sign-extended to 64 bits. It is correct for random pairs and for -128 and 127 in every lane on both operands (all lanes -128 x -128 gives 131072), checked against a Python reference model.
- **ACCUM**：Each launch adds its DOT into the 64-bit ACC (wrapping modulo 2^64, so negative sums read as two's complement) and increments the 32-bit COUNT. A write to CLEAR zeroes both. Once no launch is in the pipeline, ACC is the sum of the DOTs of the launches written after the last CLEAR and COUNT is their number, checked against the Python reference model.
- **PIPE**：The pipeline accepts a launch on every clock cycle, with no stall and no lost launch. In runs of at least 1,000 cycles, with B written on every cycle and with A and B written alternately on consecutive cycles, ACC, COUNT and the last launch's DOT match the reference model once the pipeline drains.
- **DOT_LATEST**：DOT always shows the result of the most recent launch that has completed. With launches spaced so reads fit between them and later launches still in the pipeline, a read of DOT at any cycle returns the result of the most recent launch completed by that cycle, at the fixed latency spec/ states. It never returns a partial value, nor one held back until the pipeline is empty.
- **STATUS**：STATUS bit 0 reads 1 while any launch is still in the pipeline and 0 once every launch has completed (DOT, ACC and COUNT then final), at the cycles spec/ fixes for the design's latency.
- **BUS**：The register bus follows the softreg shell: every read is answered by exactly one reg_rvalid pulse within 1023 cycles, in order. After reset every register reads 0, A and B read back their last written value, unmapped indices read 0, and writes to read-only or unmapped indices are ignored.
- **LINT**：The RTL lints with no errors in slang and Verilator.
- **SETUP**：The full build in the softreg shell meets setup timing at the shell's 100 MHz clock in all four sign-off corners.
- **HOLD**：The full build meets hold timing in all four sign-off corners.
- **BOARD**：On the board, every vector group of the Verifier's board test passes in every run: every DOT, ACC and COUNT read matches the Python reference model. The groups cover random pairs, every lane at -128 and 127 on both operands, -128 x -128 in all lanes, back-to-back launches and CLEARs.
- **BOARD_IMAGE**：The board runs the delivered build's image when the vectors are applied.
- **BOARD_SIZE**：The board test holds at least 2,000 vector groups, each launching at least once and reading DOT, ACC and COUNT.
- **REPLAY**：The same board vectors pass board_replay on the RTL before the board run.

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：3 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
