# 64-bit bit-manipulation unit

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-679b48`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Popcount, leading and trailing zeros, lowest set bit, bit and byte reversal.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 30,230 of 30,230 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 369.9 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +6.283 ns |
| Mutation | no run completed |
| RTL | 1 file, 119 lines |
| Time | 4 h 58 min effective (7 h 58 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: no run completed.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.184 ns | +0.039 ns | +0.313 ns | +0.276 ns |
| Slow, 0 °C | +0.105 ns | +0.021 ns | +0.437 ns | +0.272 ns |
| Fast, 100 °C | +0.205 ns | +0.012 ns | +0.817 ns | +0.171 ns |
| Fast, 0 °C | +0.218 ns | +0.010 ns | +1.081 ns | +0.147 ns |

This design's own paths: setup +6.283 ns, hold +0.024 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | simulate.operands_checked:FUNC >= 20130 (fixed) | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SIZE | yes | board.vector_groups_passed >= 30130 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_IMAGE | yes | board.image_runs == True | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 3 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
