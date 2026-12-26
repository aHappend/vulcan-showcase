# SPI host controller

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-17c2b5`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

All four SPI modes, 8/16/32-bit frames, four chip selects, tested in loopback and against a slave model.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 10,000 of 10,000 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 549.6 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.954 ns |
| Mutation | no run completed |
| RTL | 5 files, 424 lines |
| Time | 6 h 8 min effective (8 h 17 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: no run completed.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.099 ns | +0.035 ns | +0.420 ns | +0.238 ns |
| Slow, 0 °C | +0.105 ns | +0.016 ns | +0.532 ns | +0.229 ns |
| Fast, 100 °C | +0.252 ns | +0.012 ns | +0.944 ns | +0.140 ns |
| Fast, 0 °C | +0.235 ns | +0.011 ns | +1.196 ns | +0.109 ns |

This design's own paths: setup +4.954 ns, hold +0.019 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| PINS | yes | simulate.test:PINS == 'pass' on unit u_spi | proven |
| LOOPBACK | yes | proven by its own test | proven |
| ECHO | yes | proven by its own test | proven |
| MEASURE | yes | proven by its own test | proven |
| STATUS | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_IMAGE | yes | board.image_runs == True | proven |

## Files

- `rtl/`: 5 files written for this order.
- `tests/`: 10 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
