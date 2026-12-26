# Binary/BCD converter

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-cd0a8e`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

32-bit binary to 10-digit BCD and back, flagging invalid digits and overflow.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 42,919 of 42,919 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 332.0 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.436 ns |
| Mutation | no run completed |
| RTL | 1 file, 138 lines |
| Time | 6 h 19 min effective (8 h 30 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: no run completed.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.068 ns | +0.039 ns | +0.258 ns | +0.285 ns |
| Slow, 0 °C | +0.048 ns | +0.023 ns | +0.420 ns | +0.280 ns |
| Fast, 100 °C | +0.100 ns | +0.012 ns | +0.816 ns | +0.168 ns |
| Fast, 0 °C | +0.122 ns | +0.009 ns | +1.088 ns | +0.148 ns |

This design's own paths: setup +5.436 ns, hold +0.017 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| BIN2BCD | yes | simulate.random_cases:BIN2BCD >= 20000 (fixed) | proven |
| BCD2BIN | yes | simulate.random_cases:BCD2BIN >= 20000 (fixed) | proven |
| BCD_ERR | yes | simulate.random_cases:BCD_ERR >= 2000 (fixed) | proven |
| DONE | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| BOARD_SIZE | yes | board_check.vector_groups >= 42000 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 at spacing_cycles 400; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_IMAGE | yes | board.image_runs == True | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 8 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
