# UART with CRC-16 frame checks

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-4cc0ba`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

8N1 UART, 64-byte receive buffer and CRC-16/CCITT-FALSE frame checks, tested in loopback.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 48 of 48 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 418.6 ALM · 2 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +6.556 ns |
| Mutation | not run |
| RTL | 3 files, 487 lines |
| Time | 2 h 10 min effective (2 h 28 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: not run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.058 ns | +0.041 ns | +0.341 ns | +0.266 ns |
| Slow, 0 °C | +0.067 ns | +0.015 ns | +0.482 ns | +0.266 ns |
| Fast, 100 °C | +0.086 ns | +0.013 ns | +0.901 ns | +0.160 ns |
| Fast, 0 °C | +0.117 ns | +0.010 ns | +1.162 ns | +0.141 ns |

This design's own paths: setup +6.556 ns, hold +0.016 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| TX_LINE | yes | simulate.test:TX_LINE == 'pass' on unit u_core | proven |
| DIV_REG | yes | proven by its own test | proven |
| RX_LINE | yes | simulate.test:RX_LINE == 'pass' on unit u_core | proven |
| RX_TOL |  | simulate.test:RX_TOL == 'pass' on unit u_core | proven |
| RX_BUF | yes | proven by its own test | proven |
| FRAME | yes | proven by its own test | proven |
| FERR | yes | proven by its own test | proven |
| LOOPBACK | yes | proven by its own test | proven |
| REF | yes | proven by its own test | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 3 files written for this order.
- `tests/`: 4 test and reference-model files.
- `bench/`: 2 files.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
