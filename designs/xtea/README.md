# XTEA cipher

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-91d514`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

32-round XTEA, 128-bit key, encrypt and decrypt.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 40,020 of 40,020 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 366.8 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.379 ns |
| Mutation | not run |
| RTL | 1 file, 115 lines |
| Time | 5 h 20 min effective (7 h 54 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: not run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.134 ns | +0.037 ns | +0.459 ns | +0.288 ns |
| Slow, 0 °C | +0.100 ns | +0.031 ns | +0.593 ns | +0.277 ns |
| Fast, 100 °C | +0.166 ns | +0.012 ns | +0.981 ns | +0.165 ns |
| Fast, 0 °C | +0.176 ns | +0.010 ns | +1.227 ns | +0.148 ns |

This design's own paths: setup +4.379 ns, hold +0.012 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| KAT | yes | proven by its own test | proven |
| FUNC | yes | simulate.ops_checked:FUNC >= 20000 (fixed) | proven |
| STATUS | yes | proven by its own test | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SCALE | yes | board.vector_groups_passed >= 40020 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 4 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
