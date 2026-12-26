# Three-phase PWM with dead time

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-fe3eaa`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Centre-aligned complementary pairs whose high and low sides are never on together.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 1,001 of 1,001 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 972.8 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.972 ns |
| Mutation | no run completed |
| RTL | 2 files, 432 lines |
| Time | 6 h 22 min effective (8 h 22 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: no run completed.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.150 ns | +0.039 ns | +0.475 ns | +0.274 ns |
| Slow, 0 °C | +0.105 ns | +0.014 ns | +0.585 ns | +0.258 ns |
| Fast, 100 °C | +0.160 ns | +0.013 ns | +1.008 ns | +0.149 ns |
| Fast, 0 °C | +0.164 ns | +0.010 ns | +1.234 ns | +0.139 ns |

This design's own paths: setup +4.972 ns, hold +0.016 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| NO_OVERLAP | yes | simulate.test:NO_OVERLAP == 'pass' on unit u_pwm | proven |
| PWM_WAVE | yes | simulate.test:PWM_WAVE == 'pass' on unit u_pwm | proven |
| DEAD_TIME | yes | simulate.test:DEAD_TIME == 'pass' on unit u_pwm | proven |
| SHADOW | yes | simulate.test:SHADOW == 'pass' on unit u_pwm | proven |
| ESTOP | yes | simulate.test:ESTOP == 'pass' on unit u_pwm | proven |
| FUNC_STATS | yes | proven by its own test | proven |
| REGS | yes | proven by its own test | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SIZE | yes | board_check.vector_groups >= 800 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 2 files written for this order.
- `tests/`: 4 test and reference-model files.
- `bench/`: 3 files.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
