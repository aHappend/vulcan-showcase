# Byte histogram

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-c75ab1`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

256 saturating 32-bit bins, total count and the most frequent bin.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 14 of 14 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 21,352.1 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +3.955 ns |
| Mutation | 78 mutants, 60 run, 55 caught; 5 not caught at delivery (after 1 later run). Three were caught after tests were added; the report does not judge the rest. |
| RTL | 1 file, 239 lines |
| Time | 6 h 15 min effective (10 h 22 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 5 mutants not caught at delivery. Three were caught after tests were added; the report does not judge the rest.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.190 ns | +0.040 ns | +0.274 ns | +0.257 ns |
| Slow, 0 °C | +0.105 ns | +0.022 ns | +0.608 ns | +0.252 ns |
| Fast, 100 °C | +0.165 ns | +0.012 ns | +0.999 ns | +0.160 ns |
| Fast, 0 °C | +0.181 ns | +0.007 ns | +1.238 ns | +0.125 ns |

This design's own paths: setup +3.955 ns, hold +0.024 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | proven by its own test | proven |
| MAX | yes | proven by its own test | proven |
| B2B | yes | proven by its own test | proven |
| CLEAR | yes | proven by its own test | proven |
| SAT | yes | simulate.test:SAT == 'pass' at parameters {"COUNT_W": 8} (32 位的桶要 2^32 个字节（约 5.4 亿次写）才满，仿真跑不完，板测向量也装不下；用户同意在 COUNT_W=8 下证明，桶写 256 个字节就会满。) | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD_IMAGE | yes | board.image_runs == True on longspeak-a10 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 8 test and reference-model files.
- `bench/`: 1 file.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
