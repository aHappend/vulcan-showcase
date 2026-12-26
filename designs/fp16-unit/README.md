# Half-precision float unit

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-647ec2`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

IEEE 754 binary16 add, subtract and multiply, on the board and on sky130hd.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 102,717 of 102,717 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 365.7 ALM · 0 M20K · 1 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +5.842 ns |
| ASIC | sky130hd, tt corner, 10.0 ns clock: fmax 148.0 MHz · 25,294 µm² · 2,493 cells · 2.89 mW; the delivered route has 54 max slew violations, 2 max capacitance violations |
| Mutation | 337 mutants, 283 caught; 54 not caught at delivery (after 2 later runs). The report does not judge them. |
| RTL | 2 files, 413 lines |
| Time | 3 h 45 min effective (4 h 2 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 54 mutants not caught at delivery. The report does not judge them.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.191 ns | +0.038 ns | +0.206 ns | +0.258 ns |
| Slow, 0 °C | +0.105 ns | +0.017 ns | +0.553 ns | +0.246 ns |
| Fast, 100 °C | +0.236 ns | +0.013 ns | +0.988 ns | +0.164 ns |
| Fast, 0 °C | +0.221 ns | +0.010 ns | +1.230 ns | +0.143 ns |

This design's own paths: setup +5.842 ns, hold +0.017 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| EDGE | yes | simulate.ops:EDGE >= 2700 (fixed) | proven |
| RAND_ADD | yes | simulate.ops:RAND_ADD >= 1000000 (fixed) | proven |
| RAND_SUB | yes | simulate.ops:RAND_SUB >= 1000000 (fixed) | proven |
| RAND_MUL | yes | simulate.ops:RAND_MUL >= 1000000 (fixed) | proven |
| REGS | yes | proven by its own test | proven |
| LINT |  | lint.errors == 0 | proven |
| FPGA_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| FPGA_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 on longspeak-a10 | proven |
| BOARD_COUNT | yes | board_check.vector_groups_can_fail >= 102700 (fixed) on longspeak-a10 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| ASIC_SETUP | yes | asic_flow.worst_setup_slack_ns >= 0 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| ASIC_HOLD | yes | asic_flow.worst_hold_slack_ns >= 0 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| ASIC_DRC | yes | asic_flow.drc_violations == 0 at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| ASIC_FMAX |  | asic_flow.fmax_mhz >= 100 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| ASIC_AREA | yes | asic_flow.area_um2 > 0 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| ASIC_POWER | yes | asic_flow.power_total_w > 0 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| POWER | yes | asic_power.energy_per_ops_j > 0 (fixed) on sky130hd | proven |

## Files

- `rtl/`: 2 files written for this order.
- `tests/`: 11 test and reference-model files.
- `bench/`: 1 file.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- In 1 file, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
