# Multiply-accumulate bank

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261224-e3d092`, ended 2026-12-25.** Every number below comes from the order's report; nothing is estimated.

Eight 64-bit multiply-accumulate channels behind host registers.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 10 of 10 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 976.7 ALM · 0 M20K · 3 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.905 ns |
| Re-seed | seed 1 setup -0.011 ns on a shell path; seed 2 delivered |
| Mutation | 127 mutants, 115 caught; 12 not caught at delivery. The report explains one of them, mutant 20: it exposed an untested case (reset while a read is in flight) that no contract requirement covers. It does not judge the other 11. |
| RTL | 1 file, 170 lines |
| Time | 5 h 17 min effective (5 h 50 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 12 mutants not caught at delivery. The report explains one of them, mutant 20: it exposed an untested case (reset while a read is in flight) that no contract requirement covers. It does not judge the other 11.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.087 ns | +0.036 ns | +0.184 ns | +0.235 ns |
| Slow, 0 °C | +0.073 ns | +0.014 ns | +0.354 ns | +0.233 ns |
| Fast, 100 °C | +0.108 ns | +0.013 ns | +0.721 ns | +0.151 ns |
| Fast, 0 °C | +0.128 ns | +0.010 ns | +0.941 ns | +0.130 ns |

This design's own paths: setup +5.905 ns, hold +0.026 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| ADD | yes | proven by its own test | proven |
| MAC | yes | proven by its own test | proven |
| CLEAR | yes | proven by its own test | proven |
| COUNT | yes | proven by its own test | proven |
| REGMAP | yes | proven by its own test | proven |
| B2B | yes | proven by its own test | proven |
| LINT | yes | lint.errors == 0 | proven |
| TIMING_SCREEN |  | fast_sta.worst_setup_slack_ns >= 0 (fixed) at clocks {"clk": 10} | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_ROLE | yes | full_build.role_worst_setup_slack_ns >= 0 (fixed) | proven |
| BOARD_REPLAY | yes | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 | proven |
| BOARD_IMAGE | yes | board.image_runs == True | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 3 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
