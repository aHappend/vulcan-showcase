# Manchester codec

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-896c3a`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

IEEE 802.3 Manchester line code with clock recovery and injected errors in loopback.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 501 of 501 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 873.3 ALM · 3 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.785 ns |
| Mutation | 382 mutants, 5 run, 2 caught; 3 not caught at delivery (after 1 later run). The full run was cancelled after 88 of 382 mutants (83 caught), and the report does not count it. Its 5 survivors were rerun and 2 were caught after tests were added. The lead's reading of the RTL judges mutants 10, 47 and 74 equivalent; the verifier did not check this independently. |
| RTL | 3 files, 516 lines |
| Time | 3 h 8 min effective (3 h 33 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 3 mutants not caught at delivery. The full run was cancelled after 88 of 382 mutants (83 caught), and the report does not count it. Its 5 survivors were rerun and 2 were caught after tests were added. The lead's reading of the RTL judges mutants 10, 47 and 74 equivalent; the verifier did not check this independently.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.138 ns | +0.037 ns | +0.370 ns | +0.243 ns |
| Slow, 0 °C | +0.105 ns | +0.011 ns | +0.592 ns | +0.237 ns |
| Fast, 100 °C | +0.185 ns | +0.013 ns | +0.909 ns | +0.138 ns |
| Fast, 0 °C | +0.193 ns | +0.010 ns | +1.156 ns | +0.119 ns |

This design's own paths: setup +5.785 ns, hold +0.012 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | proven by its own test | proven |
| TX_LINE | yes | simulate.test:TX_LINE == 'pass' on unit u_core | proven |
| RX_TOL | yes | simulate.test:RX_TOL == 'pass' on unit u_core | proven |
| INJECT | yes | proven by its own test | proven |
| BUF | yes | proven by its own test | proven |
| BUS | yes | proven by its own test | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | proven |
| TIMING_SETUP | yes | full_build.role_worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.role_worst_hold_slack_ns >= 0 (fixed) | proven |
| CHIP_SETUP |  | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| CHIP_HOLD |  | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 3 files written for this order.
- `tests/`: 11 test and reference-model files.
- `bench/`: 3 files.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
