# 16×16 signed multiplier

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-71936e`, ended 2026-12-25.** Every number below comes from the order's report; nothing is estimated.

Pipelined signed multiplier, one result per clock, through sky130hd place and route.

## Result

| Item | Value |
|---|---|
| Board | not in scope (this order stops at compile) |
| ASIC | sky130hd, tt corner, 5.0 ns clock: fmax 501.9 MHz · 16,115 µm² · 1,468 cells · 10.48 mW |
| Mutation | 1,626 mutants, 1,626 caught; 0 not caught at delivery |
| RTL | 1 file, 2,558 lines |
| Time | 4 h 18 min effective (11 h 55 min wall) |

## Not met

- Every contract requirement was proven.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC_EDGE | yes | proven by its own test | proven |
| FUNC_RANDOM | yes | proven by its own test | proven |
| FUNC_STREAM | yes | proven by its own test | proven |
| LATENCY | yes | simulate.latency_cycles:LATENCY <= 4 (fixed) | proven |
| FMAX | yes | asic_flow.fmax_ports_mhz >= 200 (may be lowered to 100) at clocks {"clk": 10}; corner "tt"; route "detailed" on sky130hd | proven |
| HOLD | yes | asic_flow.worst_hold_slack_ns >= 0 (fixed) at clocks {"clk": 10}; corner "tt"; route "detailed" on sky130hd | proven |
| DRC | yes | asic_flow.drc_violations == 0 at clocks {"clk": 10}; corner "tt"; route "detailed" on sky130hd | proven |
| AREA | yes | asic_flow.area_um2 > 0 (fixed) at clocks {"clk": 10}; corner "tt"; route "detailed" on sky130hd | proven |
| POWER | yes | asic_power.energy_per_mults_j > 0 (fixed) on sky130hd | proven |
| POWER_VECTORLESS |  | asic_flow.power_total_w > 0 (fixed) at clocks {"clk": 10}; corner "tt"; route "detailed" on sky130hd | proven |
| FMAX_SS |  | asic_flow.fmax_ports_mhz > 0 (fixed) at clocks {"clk": 10}; corner "ss"; route "global" on sky130hd | proven |
| POWER_SS |  | asic_flow.power_total_w > 0 (fixed) at clocks {"clk": 10}; corner "ss"; route "global" on sky130hd | proven |
| LINT |  | lint.errors == 0 | proven |

## Files

- `rtl/`: 1 file written for this order.
- `tests/`: 3 test and reference-model files.
- `bench/`: 3 files.
- Left out: 3 generated data files or files over 256 KB (such as board vectors).
- In 2 files, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
