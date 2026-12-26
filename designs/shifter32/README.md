# 32-bit barrel shifter

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-280e16`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Logical and arithmetic shifts and rotates in one cycle.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 14,368 of 14,368 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 187.4 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +6.578 ns |
| ASIC | sky130hd, tt corner, 4.0 ns clock: fmax 279.4 MHz · 6,730 µm² · 590 cells · 3.27 mW |
| Mutation | 76 mutants, 72 caught; 4 not caught at delivery. The lead read the diffs and judged them equivalent; no run. |
| RTL | 2 files, 172 lines |
| Time | 2 h 42 min effective (3 h 23 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 4 mutants not caught at delivery. The lead read the diffs and judged them equivalent; no run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.125 ns | +0.038 ns | +0.387 ns | +0.250 ns |
| Slow, 0 °C | +0.105 ns | +0.012 ns | +0.478 ns | +0.242 ns |
| Fast, 100 °C | +0.220 ns | +0.012 ns | +0.905 ns | +0.155 ns |
| Fast, 0 °C | +0.227 ns | +0.009 ns | +1.151 ns | +0.134 ns |

This design's own paths: setup +6.578 ns, hold +0.055 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | simulate.min_per_combo:FUNC >= 1000 (fixed) | proven |
| REGMAP |  | proven by its own test | proven |
| CORE | yes | simulate.test:CORE == 'pass' on unit u_core | proven |
| LINT |  | lint.errors == 0 | proven |
| FPGA_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| FPGA_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 on longspeak-a10 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_RANDOM | yes | compute.min_random_per_combo >= 64 (fixed) | proven |
| BOARD_EDGE |  | compute.min_boundary_per_combo >= 6 (fixed) | proven |
| ASIC_SETUP | yes | asic_flow.worst_setup_slack_ns >= 0 (fixed) on unit u_core at clocks {"clk": 4}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_HOLD | yes | asic_flow.worst_hold_slack_ns >= 0 (fixed) on unit u_core at clocks {"clk": 4}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_DRC | yes | asic_flow.drc_violations == 0 on unit u_core at clocks {"clk": 4}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_AREA | yes | asic_flow.area_um2 > 0 (fixed) on unit u_core at clocks {"clk": 4}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_POWER | yes | asic_flow.power_total_w > 0 (fixed) on unit u_core at clocks {"clk": 4}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_ENERGY | yes | asic_power.energy_per_ops_j > 0 (fixed) on unit u_core on sky130hd | proven |

## Files

- `rtl/`: 2 files written for this order.
- `tests/`: 9 test and reference-model files.
- `bench/`: 2 files.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
