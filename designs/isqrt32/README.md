# Integer square root

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-79da8a`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

floor(√x) and the remainder for any 32-bit x.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 62,286 of 62,286 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 144.5 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +6.076 ns |
| Mutation | no run completed |
| RTL | 1 file, 114 lines |
| Time | 6 h 50 min effective (9 h 8 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: no run completed.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.180 ns | +0.038 ns | +0.490 ns | +0.267 ns |
| Slow, 0 °C | +0.105 ns | +0.015 ns | +0.682 ns | +0.252 ns |
| Fast, 100 °C | +0.249 ns | +0.014 ns | +1.027 ns | +0.163 ns |
| Fast, 0 °C | +0.235 ns | +0.009 ns | +1.279 ns | +0.139 ns |

This design's own paths: setup +6.076 ns, hold +0.019 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | proven by its own test | proven |
| STATUS | yes | proven by its own test | proven |
| IGNORE | yes | proven by its own test | proven |
| REGS | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SCALE | yes | board.vector_groups_passed >= 62000 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 4 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- In 1 file, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
