# MurmurHash3

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-980632`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

MurmurHash3_x86_32 over 0 to 4,096 bytes with a host-set seed.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 5,386 of 5,386 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 416.0 ALM · 2 M20K · 12 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +6.242 ns |
| Mutation | 181 mutants, 166 caught; 15 not caught at delivery (after 2 later runs). The report does not judge them. |
| RTL | 2 files, 228 lines |
| Time | 1 h 42 min effective (1 h 46 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 15 mutants not caught at delivery. The report does not judge them.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.184 ns | +0.037 ns | +0.361 ns | +0.285 ns |
| Slow, 0 °C | +0.105 ns | +0.017 ns | +0.526 ns | +0.277 ns |
| Fast, 100 °C | +0.220 ns | +0.014 ns | +0.950 ns | +0.165 ns |
| Fast, 0 °C | +0.219 ns | +0.009 ns | +1.191 ns | +0.146 ns |

This design's own paths: setup +6.242 ns, hold +0.021 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | proven by its own test | proven |
| KAT | yes | proven by its own test | proven |
| ERR |  | proven by its own test | proven |
| REPLAY | yes | board_replay.vector_groups_not_passed == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SCALE | yes | board.vector_groups_passed >= 5129 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 2 files written for this order.
- `tests/`: 6 test and reference-model files.
- `bench/`: 2 files.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- In 1 file, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
