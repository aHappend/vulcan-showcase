# RV32I ALU

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-828741`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

One RTL for both the board and sky130hd.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 100,000 of 100,000 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 573.9 ALM · 0 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +4.643 ns |
| ASIC | sky130hd, tt corner, 3.3 ns clock: fmax 329.6 MHz · 22,034 µm² · 2,488 cells · 6.77 mW; the delivered route has 14 max slew violations, 1 max capacitance violation |
| Mutation | 138 mutants, 40 run, 32 caught; 8 not caught at delivery (after 2 later runs). The report does not judge them. |
| RTL | 2 files, 211 lines |
| Time | 10 h 19 min effective (17 h 13 min wall) |

## Not met

- ASIC_SS (not core) not measured. Check: asic_flow.fmax_mhz > 0 (fixed) at clocks {"clk": 20}; corner "ss" on sky130hd
- Mutation testing: 8 mutants not caught at delivery. The report does not judge them.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.107 ns | +0.037 ns | +0.435 ns | +0.268 ns |
| Slow, 0 °C | +0.075 ns | +0.010 ns | +0.540 ns | +0.258 ns |
| Fast, 100 °C | +0.145 ns | +0.014 ns | +1.001 ns | +0.160 ns |
| Fast, 0 °C | +0.156 ns | +0.011 ns | +1.213 ns | +0.137 ns |

This design's own paths: setup +4.643 ns, hold +0.063 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | simulate.vectors:FUNC >= 1000000 (fixed) | proven |
| EDGE | yes | proven by its own test | proven |
| REGMAP | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| FPGA_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| FPGA_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_COUNT | yes | compute.board_ops >= 100000 (fixed) | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 on longspeak-a10 | proven |
| ASIC_SETUP | yes | asic_flow.worst_setup_slack_ns >= 0 (fixed) at clocks {"clk": 10}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_FMAX | yes | asic_flow.fmax_mhz >= 200 (may be lowered to 100) at clocks {"clk": 10}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_HOLD | yes | asic_flow.worst_hold_slack_ns >= 0 (fixed) at clocks {"clk": 10}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_DRC | yes | asic_flow.drc_violations == 0 at clocks {"clk": 10}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_AREA | yes | asic_flow.area_um2 > 0 (fixed) at clocks {"clk": 10}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_POWER | yes | asic_flow.power_total_w > 0 (fixed) at clocks {"clk": 10}; corner "tt"; route "detailed" on sky130hd | proven |
| ASIC_SS |  | asic_flow.fmax_mhz > 0 (fixed) at clocks {"clk": 20}; corner "ss" on sky130hd | not measured |

## Files

- `rtl/`: 2 files written for this order.
- `tests/`: 8 test and reference-model files.
- `bench/`: 1 file.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- In 1 file, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
