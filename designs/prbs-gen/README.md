# PRBS generator and checker

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-f6150b`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

PRBS7/15/23/31 per ITU-T O.150, 64 bits a clock, with a self-synchronising error counter.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 1,068 of 1,068 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 5,803.5 ALM · 4 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +2.606 ns |
| Mutation | 290 mutants, 276 caught; 14 not caught at delivery (after 1 later run). Judged equivalent, or within behaviour the spec allows; no run. |
| RTL | 2 files, 374 lines |
| Time | 2 h 57 min effective (3 h 2 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 14 mutants not caught at delivery. Judged equivalent, or within behaviour the spec allows; no run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.102 ns | +0.037 ns | +0.380 ns | +0.288 ns |
| Slow, 0 °C | +0.065 ns | +0.018 ns | +0.499 ns | +0.280 ns |
| Fast, 100 °C | +0.123 ns | +0.013 ns | +0.924 ns | +0.166 ns |
| Fast, 0 °C | +0.129 ns | +0.010 ns | +1.188 ns | +0.147 ns |

This design's own paths: setup +2.606 ns, hold +0.018 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| GEN | yes | proven by its own test | proven |
| SEED_ZERO | yes | proven by its own test | proven |
| RATE | yes | proven by its own test | proven |
| INJ | yes | proven by its own test | proven |
| CHK_SYNC | yes | proven by its own test | proven |
| CHK_COUNT | yes | proven by its own test | proven |
| CHK_LOSS | yes | proven by its own test | proven |
| REGS | yes | proven by its own test | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 2 files written for this order.
- `tests/`: 11 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
