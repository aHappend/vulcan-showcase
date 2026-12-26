# Sine and cosine unit

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-eef03a`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Q1.15 sine and cosine of a 16-bit phase within 2 LSB; all 65,536 phases run on the board.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 65,538 of 65,538 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 1,251.6 ALM · 0 M20K · 2 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.587 ns |
| Mutation | no run completed |
| RTL | 2 files, 213 lines; plus 1 file (450 lines) from the engine's IP library |
| Time | 6 h 34 min effective (8 h 49 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: no run completed.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.137 ns | +0.039 ns | +0.349 ns | +0.277 ns |
| Slow, 0 °C | +0.097 ns | +0.015 ns | +0.471 ns | +0.265 ns |
| Fast, 100 °C | +0.145 ns | +0.012 ns | +0.899 ns | +0.159 ns |
| Fast, 0 °C | +0.154 ns | +0.010 ns | +1.154 ns | +0.140 ns |

This design's own paths: setup +5.587 ns, hold +0.020 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| ACCURACY | yes | proven by its own test | proven |
| EXACT | yes | proven by its own test | proven |
| PIPE | yes | simulate.test:PIPE == 'pass' on unit u_core | proven |
| STATS | yes | proven by its own test | proven |
| REPLAY | yes | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |

## Files

- `rtl/`: 2 files written for this order, plus 1 copied unchanged from the Vulcan IP library (cordic).
- `tests/`: 3 test and reference-model files.
- `bench/`: 3 files.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
