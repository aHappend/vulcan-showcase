# 8-channel PWM and timer bank

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-e8f056`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Eight 32-bit PWM channels that run for an exact cycle count, so every edge can be checked.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 1,040 of 1,040 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 1,511.5 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.686 ns |
| Mutation | 122 mutants, 117 caught; 5 not caught at delivery. 2 change an internal signal that drives no output (equivalent). 2 change rdata while rvalid is 0, which the spec leaves open. 1 is the 2^32 gap the contract names. |
| RTL | 1 file, 128 lines |
| Time | 1 h 55 min effective (2 h 4 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 5 mutants not caught at delivery. 2 change an internal signal that drives no output (equivalent). 2 change rdata while rvalid is 0, which the spec leaves open. 1 is the 2^32 gap the contract names.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.163 ns | +0.037 ns | +0.361 ns | +0.239 ns |
| Slow, 0 °C | +0.105 ns | +0.002 ns | +0.582 ns | +0.235 ns |
| Fast, 100 °C | +0.195 ns | +0.012 ns | +0.889 ns | +0.149 ns |
| Fast, 0 °C | +0.198 ns | +0.010 ns | +1.163 ns | +0.127 ns |

This design's own paths: setup +4.686 ns, hold +0.020 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC_CHANNEL | yes | proven by its own test | proven |
| FUNC_RUN | yes | proven by its own test | proven |
| FUNC_CLEAR | yes | proven by its own test | proven |
| FUNC_BUSY_WRITES | yes | proven by its own test | proven |
| FUNC_REGS | yes | proven by its own test | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SIZE | yes | board_check.vector_groups_can_fail >= 1000 (fixed) | proven |
| BOARD_REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 5 test and reference-model files.
- `bench/`: 1 file.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
