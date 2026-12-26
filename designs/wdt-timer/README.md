# Timer and watchdog

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-7dfe38`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Prescaled timer with two compares, and a magic-word watchdog.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 6,524 of 6,524 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 379.4 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.249 ns |
| Mutation | no run completed |
| RTL | 1 file, 221 lines |
| Time | 5 h 48 min effective (8 h 58 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: no run completed.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.199 ns | +0.037 ns | +0.391 ns | +0.252 ns |
| Slow, 0 °C | +0.105 ns | +0.025 ns | +0.539 ns | +0.248 ns |
| Fast, 100 °C | +0.189 ns | +0.013 ns | +0.887 ns | +0.163 ns |
| Fast, 0 °C | +0.202 ns | +0.010 ns | +1.164 ns | +0.139 ns |

This design's own paths: setup +5.249 ns, hold +0.018 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC_TIMER | yes | proven by its own test | proven |
| FUNC_WDT | yes | proven by its own test | proven |
| FUNC_REGS | yes | proven by its own test | proven |
| FUNC_RANDOM | yes | simulate.random_ops:FUNC_RANDOM >= 20000 (fixed) | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SIZE | yes | board.vector_groups_passed >= 6000 (fixed) on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 4 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
