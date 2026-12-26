# 64×512 synchronous FIFO

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-503328`, ended 2026-12-25.** Every number below comes from the order's report; nothing is estimated.

64-bit, 512-deep FIFO with level flags and sticky error bits.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 6,482 of 6,482 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 79.3 ALM · 2 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +7.049 ns |
| Mutation | 83 mutants, 81 caught; 2 not caught at delivery. Judged equivalent from their diffs; no run. |
| RTL | 2 files, 150 lines |
| Time | 1 h 50 min effective (3 h 2 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 2 mutants not caught at delivery. Judged equivalent from their diffs; no run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.180 ns | +0.037 ns | +0.339 ns | +0.248 ns |
| Slow, 0 °C | +0.105 ns | +0.019 ns | +0.514 ns | +0.243 ns |
| Fast, 100 °C | +0.183 ns | +0.012 ns | +0.926 ns | +0.156 ns |
| Fast, 0 °C | +0.196 ns | +0.009 ns | +1.147 ns | +0.137 ns |

This design's own paths: setup +7.049 ns, hold +0.023 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FIFO_ORDER | yes | proven by its own test | proven |
| UNDERFLOW | yes | proven by its own test | proven |
| OVERFLOW | yes | proven by its own test | proven |
| LEVEL | yes | proven by its own test | proven |
| STATUS_BITS | yes | proven by its own test | proven |
| CLEAR | yes | proven by its own test | proven |
| BACK_TO_BACK | yes | proven by its own test | proven |
| RANDOM | yes | proven by its own test | proven |
| REGMAP | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING_SCREEN |  | fast_sta.worst_setup_slack_ns >= 0 (fixed) at clocks {"clk": 10} on longspeak-a10 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| BOARD_REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD_IMAGE | yes | board.image_runs == True on longspeak-a10 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10 | proven |

## Files

- `rtl/`: 2 files written for this order.
- `tests/`: 4 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- In 1 file, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
