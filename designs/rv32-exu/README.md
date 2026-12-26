# RV32IM execute unit

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-58a312`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Register file plus RV32I ALU and M-extension ops, fed one instruction word at a time.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 50,000 of 50,000 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 2,007.7 ALM · 0 M20K · 4 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +1.830 ns |
| Mutation | 62 mutants, 59 caught; 3 not caught at delivery. The report does not judge them. |
| RTL | 1 file, 152 lines; plus 1 file (342 lines) from the engine's IP library |
| Time | 6 h 50 min effective (12 h 3 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 3 mutants not caught at delivery. The report does not judge them.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.119 ns | +0.038 ns | +0.342 ns | +0.276 ns |
| Slow, 0 °C | +0.090 ns | +0.012 ns | +0.639 ns | +0.265 ns |
| Fast, 100 °C | +0.153 ns | +0.013 ns | +1.059 ns | +0.168 ns |
| Fast, 0 °C | +0.163 ns | +0.010 ns | +1.273 ns | +0.148 ns |

This design's own paths: setup +1.830 ns, hold +0.014 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | simulate.instructions_checked:FUNC >= 100000 (fixed) | proven |
| DIV_SPEC | yes | proven by its own test | proven |
| REGS | yes | proven by its own test | proven |
| ILLEGAL | yes | proven by its own test | proven |
| STATUS | yes | proven by its own test | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SCALE | yes | board.vector_groups_passed >= 50000 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_IMAGE | yes | board.image_runs == True | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 at spacing_cycles 128; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 1 file written for this order, plus 1 copied unchanged from the Vulcan IP library (rv_muldiv).
- `tests/`: 6 test and reference-model files.
- `bench/`: 1 file.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- In 1 file, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
