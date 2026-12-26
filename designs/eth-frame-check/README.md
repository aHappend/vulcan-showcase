# Ethernet frame checker

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-907b29`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

IEEE 802.3 FCS and length checks with per-class frame counters.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 5,000 of 5,000 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 510.5 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +2.962 ns |
| Mutation | 121 mutants, 112 caught; 9 not caught at delivery (after 2 later runs). The report states that mutant 106 is not equivalent, so that case is untested. It does not judge the others. |
| RTL | 1 file, 171 lines |
| Time | 6 h 3 min effective (9 h 9 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 9 mutants not caught at delivery. The report states that mutant 106 is not equivalent, so that case is untested. It does not judge the others.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.156 ns | +0.036 ns | +0.391 ns | +0.278 ns |
| Slow, 0 °C | +0.105 ns | +0.013 ns | +0.495 ns | +0.265 ns |
| Fast, 100 °C | +0.263 ns | +0.012 ns | +0.912 ns | +0.157 ns |
| Fast, 0 °C | +0.256 ns | +0.010 ns | +1.155 ns | +0.129 ns |

This design's own paths: setup +2.962 ns, hold +0.019 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | simulate.frames_checked:FUNC >= 10000 (fixed) | proven |
| BOUNDARY | yes | simulate.frames_checked:BOUNDARY >= 420 (fixed) | proven |
| CLEAR | yes | proven by its own test | proven |
| REGMAP |  | proven by its own test | proven |
| LINT | yes | lint.errors == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_FRAMES | yes | board.vector_groups_passed >= 5000 (fixed) on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 4 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
