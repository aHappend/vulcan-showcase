# PackBits codec

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-f4fc46`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

PackBits run-length encode and decode.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 1,060 of 1,060 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 476.1 ALM · 12 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.338 ns |
| Mutation | not run |
| RTL | 3 files, 475 lines |
| Time | 2 h 9 min effective (2 h 41 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: not run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.148 ns | +0.039 ns | +0.389 ns | +0.294 ns |
| Slow, 0 °C | +0.105 ns | +0.021 ns | +0.619 ns | +0.251 ns |
| Fast, 100 °C | +0.148 ns | +0.013 ns | +0.965 ns | +0.172 ns |
| Fast, 0 °C | +0.162 ns | +0.010 ns | +1.229 ns | +0.149 ns |

This design's own paths: setup +5.338 ns, hold +0.012 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| ENC | yes | proven by its own test | proven |
| DEC | yes | proven by its own test | proven |
| ERR | yes | proven by its own test | proven |
| LIMITS |  | proven by its own test | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SCALE | yes | board_check.vector_groups_can_fail >= 1000 (fixed) on longspeak-a10 | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |

## Files

- `rtl/`: 3 files written for this order.
- `tests/`: 8 test and reference-model files.
- `bench/`: 2 files.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
