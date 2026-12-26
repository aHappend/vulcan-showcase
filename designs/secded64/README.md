# (72,64) SECDED codec

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-e70aa4`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Extended Hamming code: correct any single bit, detect any double.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 50,000 of 50,000 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 685.8 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.743 ns |
| Mutation | 100 mutants, 91 caught; 9 not caught at delivery (after 1 later run). The report explains them by the spec: rdata changing while rvalid is 0, reset values seen only in the first cycle after reset, and branches for errors of 3 or more bits, which the contract does not cover. |
| RTL | 1 file, 195 lines |
| Time | 6 h 52 min effective (9 h 41 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 9 mutants not caught at delivery. The report explains them by the spec: rdata changing while rvalid is 0, reset values seen only in the first cycle after reset, and branches for errors of 3 or more bits, which the contract does not cover.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.198 ns | +0.039 ns | +0.321 ns | +0.263 ns |
| Slow, 0 °C | +0.105 ns | +0.003 ns | +0.462 ns | +0.258 ns |
| Fast, 100 °C | +0.208 ns | +0.012 ns | +0.901 ns | +0.156 ns |
| Fast, 0 °C | +0.213 ns | +0.011 ns | +1.165 ns | +0.137 ns |

This design's own paths: setup +5.743 ns, hold +0.017 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| ENC | yes | proven by its own test | proven |
| DEC | yes | proven by its own test | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_COUNT | yes | board.vector_groups_passed >= 50000 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 3 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
