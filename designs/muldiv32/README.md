# RISC-V M-extension unit

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-744284`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

All eight MUL/DIV/REM instructions, including divide by zero and overflow.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 30,200 of 30,200 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 572.3 ALM · 0 M20K · 4 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.642 ns |
| Mutation | 51 mutants, 51 caught; 0 not caught at delivery |
| RTL | 1 file, 101 lines; plus 1 file (342 lines) from the engine's IP library |
| Time | 8 h 18 min effective (13 h 0 min wall) |

## Not met

- Every contract requirement was proven.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.117 ns | +0.039 ns | +0.287 ns | +0.253 ns |
| Slow, 0 °C | +0.105 ns | +0.011 ns | +0.604 ns | +0.241 ns |
| Fast, 100 °C | +0.201 ns | +0.013 ns | +1.049 ns | +0.158 ns |
| Fast, 0 °C | +0.214 ns | +0.011 ns | +1.288 ns | +0.131 ns |

This design's own paths: setup +5.642 ns, hold +0.017 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | simulate.ops_checked:FUNC >= 20000 (fixed) | proven |
| SPECIAL | yes | proven by its own test | proven |
| HANDSHAKE | yes | proven by its own test | proven |
| REGS |  | proven by its own test | proven |
| LATENCY |  | simulate.max_latency_cycles:LATENCY <= 64 (fixed) | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SCALE | yes | board.vector_groups_passed >= 30200 (fixed) on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 at spacing_cycles 96; no run that observed deterministic false counts (its facts held for that run alone) | proven |

## Files

- `rtl/`: 1 file written for this order, plus 1 copied unchanged from the Vulcan IP library (rv_muldiv).
- `tests/`: 3 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- In 1 file, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
