# DDR4 streaming int16 dot product

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-54ab21`, ended 2026-12-25.** Every number below comes from the order's report; nothing is estimated.

Streams two int16 vectors of up to 8 Mi elements from DDR4 and returns their dot product.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, ddr_stream shell |
| Board | image loaded and came up; no vector test counted |
| FPGA | 17,589.8 ALM · 136 M20K · 32 DSP |
| Timing | 4 corners closed at 200 MHz compute clock, 100 MHz shell clock; design paths setup +0.330 ns |
| Mutation | no run completed |
| RTL | 10 files, 1,941 lines |
| Time | 5 h 10 min effective (7 h 23 min wall) |

## Not met

- BOARD (core) not measured. Check: board.vector_groups_not_passed == 0
- BANDWIDTH (core) not measured. Check: board.role_jobs_per_s.large >= 508.63 (may be lowered to 406.9)
- Mutation testing: no run completed.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.105 ns | +0.039 ns | +0.397 ns | +0.268 ns |
| Slow, 0 °C | +0.105 ns | +0.015 ns | +0.583 ns | +0.264 ns |
| Fast, 100 °C | +0.203 ns | +0.012 ns | +0.961 ns | +0.146 ns |
| Fast, 0 °C | +0.214 ns | +0.009 ns | +1.201 ns | +0.122 ns |

This design's own paths: setup +0.330 ns, hold +0.013 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | proven by its own test | proven |
| REJECT | yes | proven by its own test | proven |
| COUNTERS | yes | proven by its own test | proven |
| HOST_ABI | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| CDC | yes | full_build.cdc_ok == True | proven |
| BOARD_RUNS | yes | board.image_runs == True | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 | not measured |
| BANDWIDTH | yes | board.role_jobs_per_s.large >= 508.63 (may be lowered to 406.9) | not measured |

## Files

- `rtl/`: 10 files written for this order.
- `tests/`: 6 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
