# COBS codec

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-760a46`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Consistent Overhead Byte Stuffing for packets of 1 to 1,024 bytes.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 3,557 of 3,557 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 1,058.3 ALM · 11 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.703 ns |
| Mutation | 258 mutants, 150 run, 134 caught; 16 not caught at delivery. Sorted by diff in the report: 4 are a same-edge bypass for a read and write of one word while busy, 6 only move the time busy clears, and 6 are reset branches or changes that look equivalent. The contract asks for none of these behaviours. |
| RTL | 3 files, 418 lines; plus 2 files (199 lines) from the engine's IP library |
| Time | 6 h 20 min effective (9 h 1 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 16 mutants not caught at delivery. Sorted by diff in the report: 4 are a same-edge bypass for a read and write of one word while busy, 6 only move the time busy clears, and 6 are reset branches or changes that look equivalent. The contract asks for none of these behaviours.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.089 ns | +0.038 ns | +0.344 ns | +0.278 ns |
| Slow, 0 °C | +0.105 ns | +0.013 ns | +0.577 ns | +0.268 ns |
| Fast, 100 °C | +0.179 ns | +0.012 ns | +0.913 ns | +0.160 ns |
| Fast, 0 °C | +0.187 ns | +0.008 ns | +1.212 ns | +0.140 ns |

This design's own paths: setup +4.703 ns, hold +0.019 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| ENC | yes | proven by its own test | proven |
| LOOP | yes | proven by its own test | proven |
| DEC_DIRECT | yes | proven by its own test | proven |
| ERR | yes | proven by its own test | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 3 files written for this order, plus 2 copied unchanged from the Vulcan IP library (cobs_codec).
- `tests/`: 5 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
