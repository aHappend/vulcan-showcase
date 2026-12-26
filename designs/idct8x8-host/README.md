# 8×8 inverse DCT

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-598a86`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

JPEG inverse DCT accurate to IEEE 1180-1990.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 60,013 of 60,013 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 4,509.7 ALM · 0 M20K · 46 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.252 ns |
| Mutation | no run completed |
| RTL | 1 file, 150 lines; plus 2 files (189 lines) from the engine's IP library |
| Time | 6 h 47 min effective (12 h 4 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: no run completed.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.144 ns | +0.037 ns | +0.298 ns | +0.278 ns |
| Slow, 0 °C | +0.105 ns | +0.013 ns | +0.456 ns | +0.265 ns |
| Fast, 100 °C | +0.233 ns | +0.012 ns | +0.877 ns | +0.165 ns |
| Fast, 0 °C | +0.234 ns | +0.010 ns | +1.171 ns | +0.139 ns |

This design's own paths: setup +4.252 ns, hold +0.018 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| ACC_1180 | yes | proven by its own test | proven |
| SPECIAL | yes | proven by its own test | proven |
| SAT | yes | proven by its own test | proven |
| STREAM | yes | proven by its own test | proven |
| FUNC_ANY | yes | proven by its own test | proven |
| LINT | yes | lint.errors == 0 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SCALE | yes | board.vector_groups_passed >= 60013 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_1180_PEAK | yes | compute.ieee1180_peak_max <= 1 (fixed) | proven |
| BOARD_1180_PMSE | yes | compute.ieee1180_pmse_max <= 0.06 (fixed) | proven |
| BOARD_1180_OMSE | yes | compute.ieee1180_omse_max <= 0.02 (fixed) | proven |
| BOARD_1180_PME | yes | compute.ieee1180_pme_max <= 0.015 (fixed) | proven |
| BOARD_1180_OME | yes | compute.ieee1180_ome_max <= 0.0015 (fixed) | proven |
| BOARD_SPECIAL_PEAK | yes | compute.special_peak_max <= 1 (fixed) | proven |
| BOARD_SPECIAL_ZERO | yes | compute.special_zero_nonzero == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |

## Files

- `rtl/`: 1 file written for this order, plus 2 copied unchanged from the Vulcan IP library (idct8x8).
- `tests/`: 6 test and reference-model files.
- `bench/`: 1 file.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
