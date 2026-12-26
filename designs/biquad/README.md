# Biquad IIR filter

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-205c2e`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Direct-form I biquad with Q2.14 coefficients and a rounded, saturated 16-bit output.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 64 of 64 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 375.3 ALM · 6 M20K · 4 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.515 ns |
| Mutation | 238 mutants, 150 run, 139 caught; 11 not caught at delivery (after 1 later run). The two that changed an output were caught after tests were added; the report does not judge the rest. Only a sample (150 of 238) was run, and the report says so. |
| RTL | 2 files, 203 lines |
| Time | 6 h 25 min effective (9 h 55 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 11 mutants not caught at delivery. The two that changed an output were caught after tests were added; the report does not judge the rest. Only a sample (150 of 238) was run, and the report says so.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.096 ns | +0.037 ns | +0.269 ns | +0.241 ns |
| Slow, 0 °C | +0.101 ns | +0.007 ns | +0.575 ns | +0.237 ns |
| Fast, 100 °C | +0.122 ns | +0.014 ns | +0.889 ns | +0.151 ns |
| Fast, 0 °C | +0.145 ns | +0.010 ns | +1.097 ns | +0.132 ns |

This design's own paths: setup +5.515 ns, hold +0.034 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FILTER | yes | simulate.samples_checked:FILTER >= 65536 (fixed) | proven |
| EDGE | yes | proven by its own test | proven |
| CLEAR | yes | proven by its own test | proven |
| IFACE | yes | proven by its own test | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD | yes | board.vector_groups_passed >= 64 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_ALL | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |

## Files

- `rtl/`: 2 files written for this order.
- `tests/`: 3 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
