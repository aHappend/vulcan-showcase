# Base64 codec

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-ad13d7`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

RFC 4648 encode and decode, reporting where a bad input fails.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 1,200 of 1,200 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 405.1 ALM · 4 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.322 ns |
| Mutation | 320 mutants, 289 caught; 31 not caught at delivery (after 2 later runs). The report says the test gaps that the full run exposed were filled. It does not judge the ones that remain. |
| RTL | 2 files, 372 lines |
| Time | 2 h 15 min effective (2 h 17 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 31 mutants not caught at delivery. The report says the test gaps that the full run exposed were filled. It does not judge the ones that remain.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.108 ns | +0.038 ns | +0.428 ns | +0.282 ns |
| Slow, 0 °C | +0.105 ns | +0.021 ns | +0.572 ns | +0.266 ns |
| Fast, 100 °C | +0.195 ns | +0.014 ns | +0.990 ns | +0.155 ns |
| Fast, 0 °C | +0.209 ns | +0.008 ns | +1.221 ns | +0.137 ns |

This design's own paths: setup +4.322 ns, hold +0.019 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| ENC | yes | proven by its own test | proven |
| DEC | yes | proven by its own test | proven |
| DEC_ERR | yes | proven by its own test | proven |
| LEN_LIMIT |  | proven by its own test | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SCALE | yes | board_check.vector_groups_can_fail >= 1128 (fixed) | proven |

## Files

- `rtl/`: 2 files written for this order.
- `tests/`: 3 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
