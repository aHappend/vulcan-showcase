# SHA-256 hash

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-b9f6a6`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

SHA-256 with FIPS 180-4 padding for messages of any length.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 506 of 506 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 3,393.2 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +3.429 ns |
| ASIC | sky130hd, tt corner, 10.0 ns clock: fmax 102.5 MHz · 169,544 µm² · 15,840 cells · 18.22 mW; the delivered route has 434 max slew violations, 8 max capacitance violations |
| Mutation | 208 mutants, 185 caught; 23 not caught at delivery. The report notes them but does not judge them. |
| RTL | 2 files, 338 lines |
| Time | 10 h 17 min effective (14 h 18 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 23 mutants not caught at delivery. The report notes them but does not judge them.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.228 ns | +0.033 ns | +0.298 ns | +0.270 ns |
| Slow, 0 °C | +0.105 ns | +0.003 ns | +0.527 ns | +0.263 ns |
| Fast, 100 °C | +0.239 ns | +0.013 ns | +0.959 ns | +0.161 ns |
| Fast, 0 °C | +0.230 ns | +0.011 ns | +1.213 ns | +0.139 ns |

This design's own paths: setup +3.429 ns, hold +0.017 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| KAT | yes | proven by its own test | proven |
| LENGTHS | yes | simulate.lengths:LENGTHS >= 257 (fixed) | proven |
| B2B | yes | proven by its own test | proven |
| STATUS | yes | proven by its own test | proven |
| ERRORS |  | proven by its own test | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_COUNT | yes | board.vector_groups_passed >= 504 (fixed) on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| ASIC_FMAX | yes | asic_flow.fmax_mhz >= 50 (may be lowered to 25) at clocks {"clk": 40}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_DRC | yes | asic_flow.drc_violations == 0 at clocks {"clk": 40}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_AREA | yes | asic_flow.area_um2 > 0 (fixed) at clocks {"clk": 40}; corner "tt"; route "detailed" on sky130hd | proven |
| ENERGY | yes | asic_power.energy_per_blocks_j > 0 (fixed) on sky130hd | proven |

## Files

- `rtl/`: 2 files written for this order.
- `tests/`: 2 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
