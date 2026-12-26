# INT8 dot product, 8 lanes

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-228895`, ended 2026-12-25.** Every number below comes from the order's report; nothing is estimated.

Signed INT8 dot product of two 8-element vectors per register write.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 2,500 of 2,500 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 274.8 ALM · 0 M20K · 8 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +6.443 ns |
| Mutation | 48 mutants, 43 caught; 5 not caught at delivery (after 1 later run). Judged equivalent, or different only where the spec leaves behaviour open; no run shows it. |
| RTL | 1 file, 98 lines |
| Time | 8 h 1 min effective (12 h 13 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 5 mutants not caught at delivery. Judged equivalent, or different only where the spec leaves behaviour open; no run shows it.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.210 ns | +0.037 ns | +0.348 ns | +0.238 ns |
| Slow, 0 °C | +0.105 ns | +0.008 ns | +0.532 ns | +0.230 ns |
| Fast, 100 °C | +0.208 ns | +0.012 ns | +0.924 ns | +0.146 ns |
| Fast, 0 °C | +0.211 ns | +0.007 ns | +1.173 ns | +0.131 ns |

This design's own paths: setup +6.443 ns, hold +0.016 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | proven by its own test | proven |
| ACCUM | yes | proven by its own test | proven |
| PIPE | yes | proven by its own test | proven |
| DOT_LATEST | yes | proven by its own test | proven |
| STATUS | yes | proven by its own test | proven |
| BUS | yes | proven by its own test | proven |
| LINT | yes | lint.errors == 0 | proven |
| SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 | proven |
| BOARD_IMAGE | yes | board.image_runs == True | proven |
| BOARD_SIZE | yes | board_check.vector_groups >= 2000 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 3 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
