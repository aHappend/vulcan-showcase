# RV32C instruction expander

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-ebb40e`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Expands every compressed instruction; all 65,536 encodings checked on the board.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 65,536 of 65,536 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 144.3 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +6.428 ns |
| Mutation | 238 mutants, 120 run, 94 caught; 26 not caught at delivery. The report does not judge them. Only a sample (120 of 238) was run. |
| RTL | 1 file, 54 lines; plus 1 file (193 lines) from the engine's IP library |
| Time | 9 h 27 min effective (13 h 53 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 26 mutants not caught at delivery. The report does not judge them. Only a sample (120 of 238) was run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.194 ns | +0.036 ns | +0.319 ns | +0.281 ns |
| Slow, 0 °C | +0.105 ns | +0.007 ns | +0.493 ns | +0.274 ns |
| Fast, 100 °C | +0.267 ns | +0.011 ns | +0.859 ns | +0.166 ns |
| Fast, 0 °C | +0.258 ns | +0.011 ns | +1.136 ns | +0.143 ns |

This design's own paths: setup +6.428 ns, hold +0.072 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | proven by its own test | proven |
| REGMAP | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING_SCREEN |  | fast_sta.worst_setup_slack_ns >= 0 (fixed) at clocks {"clk": 10} | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD_SIZE | yes | board_check.vector_groups >= 65536 (fixed) | proven |
| BOARD_FUNC | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_IMAGE | yes | board.image_runs == True | proven |

## Files

- `rtl/`: 1 file written for this order, plus 1 copied unchanged from the Vulcan IP library (rvc_expand).
- `tests/`: 3 test and reference-model files.
- `bench/`: 2 files.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
