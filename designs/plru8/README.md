# 8-way tree pseudo-LRU

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-743f47`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Tree pseudo-LRU victim selection for an 8-way set.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 11,623 of 11,623 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 553.2 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.511 ns |
| Re-seed | seed 1 hold -0.001 ns; seed 2 delivered |
| Mutation | 59 mutants, 56 caught; 3 not caught at delivery (after 1 later run). The reviewer confirmed them equivalent in the board-stage review; no run. |
| RTL | 1 file, 116 lines |
| Time | 2 h 39 min effective (2 h 59 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 3 mutants not caught at delivery. The reviewer confirmed them equivalent in the board-stage review; no run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.191 ns | +0.035 ns | +0.382 ns | +0.251 ns |
| Slow, 0 °C | +0.105 ns | +0.019 ns | +0.514 ns | +0.242 ns |
| Fast, 100 °C | +0.238 ns | +0.011 ns | +0.954 ns | +0.155 ns |
| Fast, 0 °C | +0.236 ns | +0.010 ns | +1.208 ns | +0.130 ns |

This design's own paths: setup +5.511 ns, hold +0.018 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | proven by its own test | proven |
| SEQ8 | yes | proven by its own test | proven |
| ISOL | yes | proven by its own test | proven |
| CLEAR | yes | proven by its own test | proven |
| RESET | yes | proven by its own test | proven |
| BUS | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING_ROLE_SETUP | yes | full_build.role_worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_ROLE_HOLD | yes | full_build.role_worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_CHIP_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_CHIP_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| REPLAY | yes | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 9 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
