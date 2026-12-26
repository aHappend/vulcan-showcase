# Moving-average filter

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-4e85fc`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Moving average over a host-set window.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 1,220 of 1,220 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 502.5 ALM · 4 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.863 ns |
| Mutation | 190 mutants, 184 caught; 6 not caught at delivery. 4 are judged equivalent from the diff with no run. 2 change only the saturation of DROP_COUNT after 2^32 drops, which simulation cannot reach. |
| RTL | 1 file, 216 lines |
| Time | 2 h 8 min effective (2 h 28 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 6 mutants not caught at delivery. 4 are judged equivalent from the diff with no run. 2 change only the saturation of DROP_COUNT after 2^32 drops, which simulation cannot reach.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.131 ns | +0.039 ns | +0.274 ns | +0.218 ns |
| Slow, 0 °C | +0.105 ns | +0.012 ns | +0.579 ns | +0.156 ns |
| Fast, 100 °C | +0.159 ns | +0.013 ns | +1.033 ns | +0.131 ns |
| Fast, 0 °C | +0.169 ns | +0.009 ns | +1.250 ns | +0.101 ns |

This design's own paths: setup +5.863 ns, hold +0.022 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | proven by its own test | proven |
| WINDOW_CHANGE | yes | proven by its own test | proven |
| CLEAR | yes | proven by its own test | proven |
| OVERFLOW | yes | proven by its own test | proven |
| NCFG |  | proven by its own test | proven |
| BACK_TO_BACK | yes | proven by its own test | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SIZE | yes | board.vector_groups_passed >= 1200 (fixed); no run that observed deterministic false counts (its facts held for that run alone) | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 4 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
