# RISC-V register file

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-c46f16`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

32 × 32-bit registers, two read ports and one write port, on sky130hd.

## Result

| Item | Value |
|---|---|
| Board | not in scope (this order stops at compile) |
| ASIC | sky130hd, tt corner, 7.5 ns clock: fmax 139.1 MHz · 53,235 µm² · 5,744 cells · 10.27 mW; the delivered route has 596 max slew violations, 31 max capacitance violations |
| Mutation | 33 mutants, 31 caught; 2 not caught at delivery. The report states both were checked to be equivalent; it cites no run. |
| RTL | 1 file, 27 lines |
| Time | 6 h 17 min effective (13 h 26 min wall) |

## Not met

- FMAX (core) delivered at the agreed floor: fmax_ports_mhz = 139.084, target >= 200, floor >= 100
- Mutation testing: 2 mutants not caught at delivery. The report states both were checked to be equivalent; it cites no run.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC_RANDOM | yes | proven by its own test | proven |
| FUNC_X0 | yes | proven by its own test | proven |
| FUNC_BYPASS | yes | proven by its own test | proven |
| FUNC_BACK2BACK | yes | proven by its own test | proven |
| FUNC_RESET | yes | proven by its own test | proven |
| LINT | yes | lint.errors == 0 | proven |
| TIMING_100 | yes | asic_flow.worst_setup_slack_ns >= 0 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| HOLD | yes | asic_flow.worst_hold_slack_ns >= 0 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| DRC | yes | asic_flow.drc_violations == 0 at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| FMAX | yes | asic_flow.fmax_ports_mhz >= 200 (may be lowered to 100) at clocks {"clk": 10}; route "detailed" on sky130hd | at the agreed floor |
| AREA |  | asic_flow.area_um2 <= 80000 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| POWER | yes | asic_flow.power_total_w <= 0.1 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 3 test and reference-model files.
- `bench/`: 1 file.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
