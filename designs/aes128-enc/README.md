# AES-128 encryption

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-1df6b0`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

AES-128 ECB encryption, checked against FIPS-197 and thousands of random blocks.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 5,002 of 5,002 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 1,954.5 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +3.137 ns |
| ASIC | sky130hd, tt corner, 10.0 ns clock: fmax 135.7 MHz · 104,948 µm² · 7,470 cells · 6.41 mW; the delivered route has 479 max slew violations, 7 max capacitance violations |
| Mutation | 193 mutants, 188 caught; 5 not caught at delivery. The report does not judge them. |
| RTL | 3 files, 343 lines |
| Time | 10 h 41 min effective (15 h 52 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 5 mutants not caught at delivery. The report does not judge them.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.193 ns | +0.040 ns | +0.454 ns | +0.220 ns |
| Slow, 0 °C | +0.105 ns | +0.024 ns | +0.584 ns | +0.232 ns |
| Fast, 100 °C | +0.184 ns | +0.014 ns | +0.984 ns | +0.147 ns |
| Fast, 0 °C | +0.198 ns | +0.010 ns | +1.220 ns | +0.129 ns |

This design's own paths: setup +3.137 ns, hold +0.017 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| KAT | yes | proven by its own test | proven |
| RANDOM | yes | simulate.blocks:RANDOM >= 10000 (fixed) | proven |
| KEY_REUSE | yes | proven by its own test | proven |
| START_STATUS | yes | proven by its own test | proven |
| KEY_WO | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_SIZE | yes | board_check.vector_groups >= 5002 (fixed) on longspeak-a10 | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 on longspeak-a10 | proven |
| ASIC_FMAX | yes | asic_flow.fmax_mhz >= 50 (fixed) at clocks {"clk": 20}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_AREA | yes | asic_flow.area_um2 <= 1000000 (fixed) at clocks {"clk": 20}; corner "tt"; route "detailed" on sky130hd | proven |
| ENERGY | yes | asic_power.energy_per_blocks_j <= 1e-08 (fixed) on sky130hd | proven |

## Files

- `rtl/`: 3 files written for this order.
- `tests/`: 5 test and reference-model files.
- `bench/`: 3 files.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
