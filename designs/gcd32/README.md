# 32-bit GCD unit

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-0f61bc`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Greatest common divisor of two 32-bit numbers within a cycle bound.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 50,000 of 50,000 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 166.9 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.471 ns |
| ASIC | sky130hd, tt corner, 6.666 ns clock: fmax 175.4 MHz · 12,271 µm² · 1,284 cells · 1.84 mW; the delivered route has 97 max slew violations, 2 max capacitance violations |
| Mutation | 99 mutants, 94 caught; 5 not caught at delivery. The lead read the diffs and judged all five equivalent; no run. |
| RTL | 1 file, 162 lines |
| Time | 2 h 36 min effective (3 h 13 min wall) |

## Not met

- ASIC_SS (not core) not met: worst_setup_slack_ns = -4.679, required >= 0; fmax 88.1 MHz at that corner
- Mutation testing: 5 mutants not caught at delivery. The lead read the diffs and judged all five equivalent; no run.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.152 ns | +0.039 ns | +0.400 ns | +0.254 ns |
| Slow, 0 °C | +0.105 ns | +0.017 ns | +0.538 ns | +0.252 ns |
| Fast, 100 °C | +0.155 ns | +0.012 ns | +0.955 ns | +0.160 ns |
| Fast, 0 °C | +0.173 ns | +0.010 ns | +1.193 ns | +0.142 ns |

This design's own paths: setup +5.471 ns, hold +0.019 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | simulate.random_ops:FUNC >= 100000 (fixed) | proven |
| CYCLES | yes | proven by its own test | proven |
| BOUND | yes | simulate.max_cycles:BOUND <= 70 (fixed) | proven |
| REGS | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 on longspeak-a10 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_COUNT | yes | board_check.vector_groups >= 50000 (fixed) on longspeak-a10 | proven |
| FPGA_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| FPGA_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| FPGA_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| FPGA_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| ASIC_SETUP | yes | asic_flow.worst_setup_slack_ns >= 0 (fixed) at clocks {"clk": 6.666}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_HOLD | yes | asic_flow.worst_hold_slack_ns >= 0 (fixed) at clocks {"clk": 6.666}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_DRC | yes | asic_flow.drc_violations == 0 at clocks {"clk": 6.666}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_AREA | yes | asic_flow.area_um2 > 0 (fixed) at clocks {"clk": 6.666}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_POWER_VL | yes | asic_flow.power_total_w > 0 (fixed) at clocks {"clk": 6.666}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_POWER | yes | asic_power.energy_per_gcd_ops_j > 0 (fixed) on sky130hd | proven |
| ASIC_SS |  | asic_sta.worst_setup_slack_ns >= 0 (fixed) at corner "ss" on sky130hd | not met |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 5 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
