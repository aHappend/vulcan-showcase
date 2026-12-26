# 轮询仲裁器

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-76e6a6`，2026-12-25 结束。** 下面的数字都取自这张订单的报告，没有估算。

8 路请求，每步恰好一个授权，按轮询顺序。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 3,200 / 3,200 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 254.7 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +4.743 ns |
| 变异测试 | 67 个变异体，抓到 63 个；交付时 4 个没抓到（之后又跑了 1 次）。报告没有对它们下结论。 |
| RTL | 1 个文件，88 行 |
| 用时 | 有效 1 小时 33 分（墙钟 5 小时 21 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 4 个变异体没抓到。报告没有对它们下结论。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.212 ns | +0.037 ns | +0.375 ns | +0.256 ns |
| 慢速，0 °C | +0.105 ns | +0.021 ns | +0.501 ns | +0.254 ns |
| 快速，100 °C | +0.228 ns | +0.013 ns | +0.927 ns | +0.161 ns |
| 快速，0 °C | +0.235 ns | +0.010 ns | +1.176 ns | +0.143 ns |

本设计自身路径：建立 +4.743 ns，保持 +0.019 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| ARB_RR | 是 | 由对应测试证明 | 已证明 |
| IDLE_STEP | 是 | 由对应测试证明 | 已证明 |
| CLEAR | 是 | 由对应测试证明 | 已证明 |
| REGMAP | 是 | 由对应测试证明 | 已证明 |
| BACK_TO_BACK | 是 | 由对应测试证明 | 已证明 |
| RESET | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定） | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定） | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定） | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定） | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |
| BOARD_SIZE | 是 | board_check.vector_groups >= 3000（固定） | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **ARB_RR**：Each write to STEP with REQ != 0 grants exactly one requester set in REQ: the first one set when searching round-robin from the requester after the last one granted (from requester 0 after CLEAR or reset). GRANT then reads that requester one-hot with valid = 1, LAST reads its index, and that requester's counter goes up by 1; with all 8 requesting, 8 consecutive steps grant each requester exactly once.
- **IDLE_STEP**：A write to STEP while REQ = 0 grants nobody and leaves the pointer, LAST and every counter unchanged. GRANT then reads 0 (valid 0, no grant bit); that GRANT shows the most recent step's outcome, rather than keeping the previous grant, is my reading.
- **CLEAR**：A write to CLEAR makes the next search start at requester 0, zeroes all 8 counters, and sets GRANT to 0 (valid 0) and LAST to 0, leaving REQ unchanged.
- **REGMAP**：The registers follow the map in the assumptions: REQ reads back its bits [7:0], unused bits and indices read 0, writes to read-only or unused indices are ignored, reads have no side effects, and every read is answered by exactly one reg_rvalid pulse within 1023 clk cycles, in the order the reads were issued.
- **BACK_TO_BACK**：Register writes arriving back to back, one every clk cycle (any mix of REQ, STEP and CLEAR), all take effect in the order they were issued, each seeing the effect of the writes before it.
- **RESET**：After rst_n is asserted, the arbiter reads as after a CLEAR, with REQ = 0: GRANT = 0, LAST = 0, every counter 0, and the next search starts at requester 0.
- **LINT**：The RTL lints with no errors.
- **TIMING_SETUP**：The full build in the softreg shell at its 100 MHz clk meets setup in all four sign-off corners, over every clock domain of the image (the shell's own included, so a shell-only miss means another seed).
- **TIMING_HOLD**：The full build in the softreg shell meets hold in all four sign-off corners, over every clock domain of the image.
- **TIMING_RECOVERY**：The full build meets recovery in all four sign-off corners.
- **TIMING_REMOVAL**：The full build meets removal in all four sign-off corners.
- **REPLAY**：The board vectors pass in simulation (board_replay on the RTL) before the board run.
- **BOARD_SIZE**：The board vectors hold at least 3,000 groups, each of exactly one STEP (one random arbitration), so that every arbitration's GRANT and LAST are read and compared.
- **BOARD**：On the board, the image the order delivers passes every vector group of tests/board_vectors.json, every GRANT, LAST, REQ and counter read matching the Python reference model.

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：3 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
