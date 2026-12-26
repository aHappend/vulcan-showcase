# 16-entry masked CAM

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-2edab8`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Masked key lookup returning the lowest matching entry, its value and the hit count.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 32,000 of 32,000 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 1,783.7 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.437 ns |
| Mutation | not run |
| RTL | 1 file, 160 lines |
| Time | 5 h 10 min effective (9 h 58 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: not run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.203 ns | +0.036 ns | +0.212 ns | +0.253 ns |
| Slow, 0 °C | +0.105 ns | +0.006 ns | +0.592 ns | +0.245 ns |
| Fast, 100 °C | +0.243 ns | +0.012 ns | +0.847 ns | +0.148 ns |
| Fast, 0 °C | +0.227 ns | +0.010 ns | +1.224 ns | +0.124 ns |

This design's own paths: setup +4.437 ns, hold +0.020 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | simulate.ops_balanced:FUNC >= 30000 (fixed) | proven |
| MULTI_HIT | yes | simulate.multi_hit_lookups:MULTI_HIT >= 2000 (fixed) | proven |
| ALL_MISS | yes | simulate.miss_lookups:ALL_MISS >= 2000 (fixed) | proven |
| EDGE | yes | proven by its own test | proven |
| BUS | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| FIT | yes | full_build.fit_ok == True | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD_IMAGE | yes | board.image_runs == True | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_OPS | yes | board.vector_groups_passed >= 30000 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_FILE_OPS | yes | compute.board_ops >= 30000 (fixed) | proven |
| BOARD_LOOKUPS | yes | compute.board_lookups >= 15000 (fixed) | proven |
| BOARD_MULTI | yes | compute.board_multi_hit >= 2000 (fixed) | proven |
| BOARD_MISS | yes | compute.board_all_miss >= 2000 (fixed) | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 8 test and reference-model files.
- `bench/`: 1 file.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
