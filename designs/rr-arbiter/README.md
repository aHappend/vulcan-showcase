# Round-robin arbiter

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-76e6a6`, ended 2026-12-25.** Every number below comes from the order's report; nothing is estimated.

Eight requesters, exactly one grant per step, in round-robin order.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 3,200 of 3,200 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 254.7 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.743 ns |
| Mutation | 67 mutants, 63 caught; 4 not caught at delivery (after 1 later run). The report does not judge them. |
| RTL | 1 file, 88 lines |
| Time | 1 h 33 min effective (5 h 21 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 4 mutants not caught at delivery. The report does not judge them.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.212 ns | +0.037 ns | +0.375 ns | +0.256 ns |
| Slow, 0 °C | +0.105 ns | +0.021 ns | +0.501 ns | +0.254 ns |
| Fast, 100 °C | +0.228 ns | +0.013 ns | +0.927 ns | +0.161 ns |
| Fast, 0 °C | +0.235 ns | +0.010 ns | +1.176 ns | +0.143 ns |

This design's own paths: setup +4.743 ns, hold +0.019 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| ARB_RR | yes | proven by its own test | proven |
| IDLE_STEP | yes | proven by its own test | proven |
| CLEAR | yes | proven by its own test | proven |
| REGMAP | yes | proven by its own test | proven |
| BACK_TO_BACK | yes | proven by its own test | proven |
| RESET | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD_SIZE | yes | board_check.vector_groups >= 3000 (fixed) | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 3 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
