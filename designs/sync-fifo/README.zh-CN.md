# 64×512 同步 FIFO

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-503328`，2026-12-25 结束。** 下面的数字都取自这张订单的报告，没有估算。

64 位宽、512 深，带水位标志和错误锁存位。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 6,482 / 6,482 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 79.3 ALM · 2 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +7.049 ns |
| 变异测试 | 83 个变异体，抓到 81 个；交付时 2 个没抓到。根据 diff 判为等价，没有运行证明。 |
| RTL | 2 个文件，150 行 |
| 用时 | 有效 1 小时 50 分（墙钟 3 小时 2 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 2 个变异体没抓到。根据 diff 判为等价，没有运行证明。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.180 ns | +0.037 ns | +0.339 ns | +0.248 ns |
| 慢速，0 °C | +0.105 ns | +0.019 ns | +0.514 ns | +0.243 ns |
| 快速，100 °C | +0.183 ns | +0.012 ns | +0.926 ns | +0.156 ns |
| 快速，0 °C | +0.196 ns | +0.009 ns | +1.147 ns | +0.137 ns |

本设计自身路径：建立 +7.049 ns，保持 +0.023 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FIFO_ORDER | 是 | 由对应测试证明 | 已证明 |
| UNDERFLOW | 是 | 由对应测试证明 | 已证明 |
| OVERFLOW | 是 | 由对应测试证明 | 已证明 |
| LEVEL | 是 | 由对应测试证明 | 已证明 |
| STATUS_BITS | 是 | 由对应测试证明 | 已证明 |
| CLEAR | 是 | 由对应测试证明 | 已证明 |
| BACK_TO_BACK | 是 | 由对应测试证明 | 已证明 |
| RANDOM | 是 | 由对应测试证明 | 已证明 |
| REGMAP | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| TIMING_SCREEN |  | fast_sta.worst_setup_slack_ns >= 0（固定），条件 clocks {"clk": 10}，在 longspeak-a10 上 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定），在 longspeak-a10 上 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定），在 longspeak-a10 上 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定），在 longspeak-a10 上 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定），在 longspeak-a10 上 | 已证明 |
| BOARD_REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |
| BOARD_IMAGE | 是 | board.image_runs == True，在 longspeak-a10 上 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0，在 longspeak-a10 上 | 已证明 |

<details><summary>合同要求原文</summary>

- **FIFO_ORDER**：Words written to PUSH are returned by reads of POP in the order they were pushed, every one of the 64 bits as written, and the FIFO holds exactly 512 entries.
- **UNDERFLOW**：A read of POP on an empty FIFO returns 0, removes nothing and sets the sticky UNDERFLOW flag, which stays set through later pushes and pops until CLEAR is written.
- **OVERFLOW**：A write of PUSH on a full FIFO is dropped (the 512 words held are unchanged and pop out as before) and sets the sticky OVERFLOW flag, which stays set until CLEAR is written.
- **LEVEL**：LEVEL reads the number of entries held (0 to 512) after every push, pop, dropped push, empty pop and CLEAR.
- **STATUS_BITS**：STATUS's empty (LEVEL = 0), full (LEVEL = 512), almost_empty (LEVEL <= AE) and almost_full (LEVEL >= AF) bits are right at every level, for host-written AE and AF thresholds both random and at the edges (0, 1, 511, 512 and above), and AE and AF read back what was written.
- **CLEAR**：A write to CLEAR, whatever its data, empties the FIFO (LEVEL 0, the next POP underflows) and clears both sticky flags, from any level including full, and leaves AE and AF as they were.
- **BACK_TO_BACK**：Pushes and pops issued one per clock cycle with no idle cycle between them work as when spaced apart, including a push then a pop (and a pop then a push) in consecutive cycles at the full and the empty edges: a pop right after a push into an empty FIFO returns that word, a push right after a pop from a full FIFO is accepted, a push to a full FIFO followed at once by a pop drops the push and pops the head.
- **RANDOM**：Long random sequences of PUSH, POP, LEVEL, STATUS, AE, AF and CLEAR accesses, back to back and with random gaps, read in simulation exactly what a Python model of the FIFO predicts for every read.
- **REGMAP**：After reset the registers read as the register map in the assumptions gives them (LEVEL 0, STATUS empty and almost_empty, flags clear, AE 0, AF 512), every read is answered by exactly one reg_rvalid within 1023 cycles, unmapped indexes read 0, and writes to read-only or unmapped indexes change nothing.
- **LINT**：The RTL lints with no errors.
- **TIMING_SCREEN**：The Quartus screen of the role alone meets setup at the shell's 100 MHz clock.
- **TIMING_SETUP**：The full build of the role inside the softreg shell meets setup in all four sign-off corners at the shell's 100 MHz clock, over every clock domain.
- **TIMING_HOLD**：The full build meets hold in all four sign-off corners over every clock domain.
- **TIMING_RECOVERY**：The full build meets recovery in all four sign-off corners.
- **TIMING_REMOVAL**：The full build meets removal in all four sign-off corners.
- **BOARD_REPLAY**：The board vectors pass in board_replay on the RTL before the board run.
- **BOARD_IMAGE**：The board runs the delivered build's image while the vectors are applied (the role id and version it reports are that build's).
- **BOARD**：On the board, random push/pop sequences with random AE and AF that fill the FIFO to full, overflow it, drain it to empty and underflow it read every popped word, LEVEL, STATUS and flag exactly as the Python model predicts, in every vector group.

</details>

## 文件

- `rtl/`：2 个本单编写的文件。
- `tests/`：4 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- 1 个文件的注释里引用了引擎内部的作业编号，发布时换成了 `[engine job]`，代码没有改动。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
