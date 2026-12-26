# Machine timer and interrupt controller

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-1f05fa`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

CLINT-layout timer and software interrupt plus a 16-source PLIC.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 6,000 of 6,000 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 613.2 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +6.490 ns |
| Mutation | 265 mutants, 208 caught; 57 not caught at delivery. The report states they were neither caught nor shown to be equivalent. |
| RTL | 3 files, 462 lines; plus 1 file (151 lines) from the engine's IP library |
| Time | 7 h 31 min effective (11 h 57 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 57 mutants not caught at delivery. The report states they were neither caught nor shown to be equivalent.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.142 ns | +0.034 ns | +0.379 ns | +0.277 ns |
| Slow, 0 °C | +0.104 ns | +0.018 ns | +0.485 ns | +0.270 ns |
| Fast, 100 °C | +0.134 ns | +0.013 ns | +0.899 ns | +0.158 ns |
| Fast, 0 °C | +0.149 ns | +0.010 ns | +1.149 ns | +0.144 ns |

This design's own paths: setup +6.490 ns, hold +0.012 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| REGMAP | yes | proven by its own test | proven |
| CLINT | yes | proven by its own test | proven |
| MTIME | yes | proven by its own test | proven |
| MTIP | yes | proven by its own test | proven |
| MSIP | yes | proven by its own test | proven |
| PLIC_REGS | yes | proven by its own test | proven |
| PLIC_CLAIM | yes | proven by its own test | proven |
| MEIP | yes | proven by its own test | proven |
| IRQ_IO | yes | proven by its own test | proven |
| RESET | yes | proven by its own test | proven |
| RANDOM_SIM | yes | simulate.random_ops:RANDOM_SIM >= 50000 (fixed) | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SIZE | yes | board.vector_groups_passed >= 5000 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_IMAGE | yes | board.image_runs == True | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 3 files written for this order, plus 1 copied unchanged from the Vulcan IP library (rv_clint).
- `tests/`: 4 test and reference-model files.
- `bench/`: 2 files.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- In 1 file, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
