# Real-time clock and calendar

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-c1efd1`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Date and time for 2000–2099 with leap years, an alarm and a fast-forward test mode.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 5,105 of 5,105 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 678.5 ALM · 0 M20K · 6 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.198 ns |
| Mutation | not run |
| RTL | 1 file, 470 lines |
| Time | 4 h 31 min effective (9 h 14 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: not run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.171 ns | +0.039 ns | +0.337 ns | +0.262 ns |
| Slow, 0 °C | +0.105 ns | +0.020 ns | +0.566 ns | +0.257 ns |
| Fast, 100 °C | +0.165 ns | +0.012 ns | +0.928 ns | +0.163 ns |
| Fast, 0 °C | +0.185 ns | +0.011 ns | +1.118 ns | +0.146 ns |

This design's own paths: setup +4.198 ns, hold +0.012 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| SET_READ | yes | proven by its own test | proven |
| ADVANCE | yes | proven by its own test | proven |
| ALARM | yes | proven by its own test | proven |
| NORMAL | yes | proven by its own test | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SIZE | yes | board_check.vector_groups_can_fail >= 5000 (fixed) | proven |
| BOARD_IMAGE | yes | board.image_runs == True | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 7 test and reference-model files.
- `bench/`: 1 file.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- In 1 file, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
