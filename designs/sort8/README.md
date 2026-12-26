# 8-input sorting network

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-4c2d56`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Stable sort of eight 16-bit values, signed or unsigned, with original positions.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 32,000 of 32,000 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 1,033.4 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +6.313 ns |
| Mutation | not run |
| RTL | 1 file, 142 lines; plus 1 file (202 lines) from the engine's IP library |
| Time | 6 h 7 min effective (9 h 8 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: not run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.185 ns | +0.036 ns | +0.372 ns | +0.283 ns |
| Slow, 0 °C | +0.105 ns | +0.020 ns | +0.525 ns | +0.274 ns |
| Fast, 100 °C | +0.238 ns | +0.012 ns | +0.902 ns | +0.170 ns |
| Fast, 0 °C | +0.219 ns | +0.010 ns | +1.159 ns | +0.140 ns |

This design's own paths: setup +6.313 ns, hold +0.023 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | simulate.sorts_checked:FUNC >= 10000 (fixed) | proven |
| STABLE | yes | proven by its own test | proven |
| BUS | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_COUNT | yes | board.vector_groups_passed >= 30000 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_IMAGE | yes | board.image_runs == True | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |

## Files

- `rtl/`: 1 file written for this order, plus 1 copied unchanged from the Vulcan IP library (sort_network).
- `tests/`: 5 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
