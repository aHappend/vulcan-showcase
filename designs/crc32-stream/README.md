# CRC-32 stream unit

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-5e7fc8`, ended 2026-12-25.** Every number below comes from the order's report; nothing is estimated.

IEEE 802.3 CRC-32 over 64-bit words, with a partial last word.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 100 of 100 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 352.8 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +1.798 ns |
| Mutation | 75 mutants, 71 caught; 4 not caught at delivery (after 1 later run). The report does not judge them. |
| RTL | 1 file, 109 lines |
| Time | 1 h 34 min effective (2 h 10 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 4 mutants not caught at delivery. The report does not judge them.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.085 ns | +0.035 ns | +0.308 ns | +0.245 ns |
| Slow, 0 °C | +0.068 ns | +0.011 ns | +0.542 ns | +0.229 ns |
| Fast, 100 °C | +0.106 ns | +0.013 ns | +0.930 ns | +0.128 ns |
| Fast, 0 °C | +0.122 ns | +0.009 ns | +1.174 ns | +0.099 ns |

This design's own paths: setup +1.798 ns, hold +0.029 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC_FRAMES | yes | proven by its own test | proven |
| MID_FRAME | yes | proven by its own test | proven |
| B2B | yes | proven by its own test | proven |
| LAST_BYTES | yes | proven by its own test | proven |
| REGS | yes | proven by its own test | proven |
| RESET | yes | proven by its own test | proven |
| LINT | yes | lint.errors == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10 | proven |
| BOARD_SIZE | yes | board_check.vector_groups >= 100 (fixed) | proven |
| BOARD_REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 3 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
