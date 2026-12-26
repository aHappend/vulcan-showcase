# Frequency meter

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-f3e842`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Counts edges and pulse widths of a built-in test source, exactly.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 563 of 563 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 682.2 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.808 ns |
| Mutation | not run |
| RTL | 4 files, 290 lines |
| Time | 6 h 30 min effective (10 h 17 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: not run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.147 ns | +0.039 ns | +0.390 ns | +0.268 ns |
| Slow, 0 °C | +0.105 ns | +0.017 ns | +0.556 ns | +0.256 ns |
| Fast, 100 °C | +0.162 ns | +0.013 ns | +0.972 ns | +0.169 ns |
| Fast, 0 °C | +0.173 ns | +0.007 ns | +1.239 ns | +0.146 ns |

This design's own paths: setup +4.808 ns, hold +0.014 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | proven by its own test | proven |
| ERR | yes | proven by its own test | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_IMAGE | yes | board.image_runs == True on longspeak-a10 | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 4 files written for this order.
- `tests/`: 3 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- In 1 file, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
