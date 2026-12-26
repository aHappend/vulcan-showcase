# Quadrature encoder interface

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-92d4cf`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

4× quadrature decoding with glitch filtering and a built-in two-phase signal generator.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 334 of 334 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 1,311.8 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.891 ns |
| Mutation | not run |
| RTL | 3 files, 472 lines |
| Time | 2 h 7 min effective (2 h 26 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: not run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.128 ns | +0.037 ns | +0.472 ns | +0.237 ns |
| Slow, 0 °C | +0.091 ns | +0.020 ns | +0.614 ns | +0.233 ns |
| Fast, 100 °C | +0.142 ns | +0.012 ns | +1.024 ns | +0.149 ns |
| Fast, 0 °C | +0.152 ns | +0.009 ns | +1.272 ns | +0.124 ns |

This design's own paths: setup +4.891 ns, hold +0.020 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| DECODE | yes | proven by its own test | proven |
| FILTER | yes | proven by its own test | proven |
| ILLEGAL | yes | proven by its own test | proven |
| INDEX | yes | proven by its own test | proven |
| GEN | yes | proven by its own test | proven |
| SWITCH | yes | proven by its own test | proven |
| VEL | yes | proven by its own test | proven |
| REGS | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING | yes | full_build.violations_count == 0 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SIZE | yes | board_check.vector_groups_can_fail >= 300 (fixed) | proven |
| BOARD_SPEED_SLOW | yes | board.board:BOARD_SPEED_SLOW == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SPEED_MID | yes | board.board:BOARD_SPEED_MID == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SPEED_FAST | yes | board.board:BOARD_SPEED_FAST == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_REVERSE | yes | board.board:BOARD_REVERSE == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_GLITCH_FILTERED | yes | board.board:BOARD_GLITCH_FILTERED == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_GLITCH_PASS | yes | board.board:BOARD_GLITCH_PASS == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_ILLEGAL | yes | board.board:BOARD_ILLEGAL == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_INDEX_CLR | yes | board.board:BOARD_INDEX_CLR == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_INDEX_NOCLR | yes | board.board:BOARD_INDEX_NOCLR == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_WRAP | yes | board.board:BOARD_WRAP == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_MANUAL | yes | board.board:BOARD_MANUAL == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |

## Files

- `rtl/`: 3 files written for this order.
- `tests/`: 11 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- In 1 file, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
