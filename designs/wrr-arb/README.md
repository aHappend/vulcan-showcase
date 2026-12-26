# Weighted round-robin arbiter

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-3b74ef`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Eight ports with 4-bit weights; grants replayed and checked beat by beat.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 304 of 304 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 282.5 ALM · 4 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.959 ns |
| Mutation | 140 mutants, 110 caught; 30 not caught at delivery. Each was reviewed. The ones that change a port change only reg_rdata while reg_rvalid is 0, which the spec leaves open. |
| RTL | 2 files, 216 lines |
| Time | 1 h 41 min effective (1 h 44 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 30 mutants not caught at delivery. Each was reviewed. The ones that change a port change only reg_rdata while reg_rvalid is 0, which the spec leaves open.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.145 ns | +0.041 ns | +0.304 ns | +0.282 ns |
| Slow, 0 °C | +0.105 ns | +0.004 ns | +0.455 ns | +0.276 ns |
| Fast, 100 °C | +0.161 ns | +0.010 ns | +0.831 ns | +0.164 ns |
| Fast, 0 °C | +0.168 ns | +0.008 ns | +1.101 ns | +0.144 ns |

This design's own paths: setup +5.959 ns, hold +0.015 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | simulate.beats_checked:FUNC >= 1000000 (fixed) | proven |
| CORNER | yes | proven by its own test | proven |
| ONEHOT | yes | proven by its own test | proven |
| RATE | yes | simulate.overhead_cycles:RATE <= 16 (fixed) | proven |
| REGS | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING | yes | full_build.violations_count == 0 | proven |
| TIMING_ROLE |  | full_build.role_worst_setup_slack_ns >= 0 (fixed) | proven |
| REPLAY | yes | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_ALLREQ | yes | board.board:BOARD_ALLREQ == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SINGLE | yes | board.board:BOARD_SINGLE == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_ZERO | yes | board.board:BOARD_ZERO == 'pass'; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SIZE | yes | board.vector_groups_passed >= 270 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |

## Files

- `rtl/`: 2 files written for this order.
- `tests/`: 8 test and reference-model files.
- `bench/`: 1 file.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
