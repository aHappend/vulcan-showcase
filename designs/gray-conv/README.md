# Gray-code converter and counter

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-37253d`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

64-bit binary/Gray conversion and a 32-bit Gray counter.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 42,401 of 42,401 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 195.9 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.656 ns |
| Mutation | 18 mutants, 17 caught; 1 not caught at delivery. Mutant 13 widens a replication that the assignment truncates again; judged equivalent from the diff. |
| RTL | 1 file, 87 lines |
| Time | 4 h 8 min effective (6 h 3 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 1 mutants not caught at delivery. Mutant 13 widens a replication that the assignment truncates again; judged equivalent from the diff.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.094 ns | +0.038 ns | +0.426 ns | +0.253 ns |
| Slow, 0 °C | +0.064 ns | +0.014 ns | +0.578 ns | +0.247 ns |
| Fast, 100 °C | +0.130 ns | +0.012 ns | +0.970 ns | +0.159 ns |
| Fast, 0 °C | +0.142 ns | +0.010 ns | +1.214 ns | +0.137 ns |

This design's own paths: setup +5.656 ns, hold +0.058 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| CONV_B2G | yes | simulate.values_checked:CONV_B2G >= 20000 (fixed) | proven |
| CONV_G2B | yes | simulate.values_checked:CONV_G2B >= 20000 (fixed) | proven |
| CONV_EDGE | yes | proven by its own test | proven |
| CNT | yes | simulate.steps_checked:CNT >= 2000 (fixed) | proven |
| CNT_WRAP | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SCALE | yes | board.vector_groups_passed >= 40000 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 7 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
