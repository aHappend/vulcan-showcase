# 8b/10b codec

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261225-80708b`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

IEEE 802.3 clause 36 encoder and decoder with running disparity and error counts.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, softreg shell |
| Board | 1,595 of 1,595 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 343.2 ALM · 1 M20K · 0 DSP |
| Timing | 4 corners closed at 100 MHz; design paths setup +6.059 ns |
| ASIC | sky130hd, tt corner, 10.0 ns clock: fmax 112.5 MHz · 86,043 µm² · 4,983 cells · 13.39 mW; the delivered route has 175 max slew violations, 3 max capacitance violations |
| Mutation | 155 mutants, 150 run, 140 caught; 10 not caught at delivery. The report does not judge them. |
| RTL | 1 file, 142 lines; plus 1 file (96 lines) from the engine's IP library |
| Time | 8 h 47 min effective (11 h 22 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 10 mutants not caught at delivery. The report does not judge them.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.147 ns | +0.038 ns | +0.502 ns | +0.286 ns |
| Slow, 0 °C | +0.105 ns | +0.010 ns | +0.657 ns | +0.281 ns |
| Fast, 100 °C | +0.189 ns | +0.012 ns | +1.081 ns | +0.170 ns |
| Fast, 0 °C | +0.198 ns | +0.009 ns | +1.322 ns | +0.148 ns |

This design's own paths: setup +6.059 ns, hold +0.017 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| ENC_DATA | yes | proven by its own test | proven |
| ENC_K | yes | proven by its own test | proven |
| DEC_ALL | yes | proven by its own test | proven |
| ERR_COUNT | yes | proven by its own test | proven |
| LOOPBACK | yes | simulate.bytes_checked:LOOPBACK >= 100000 (fixed) | proven |
| BYTE_PER_CLK | yes | proven by its own test | proven |
| FPGA_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| FPGA_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) on longspeak-a10 | proven |
| BOARD | yes | board.vector_groups_not_passed == 0 on longspeak-a10; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_STREAM | yes | compute.board_stream_bytes >= 100000 (fixed) | proven |
| BOARD_DECODE | yes | compute.board_decode_cases >= 2048 (fixed) | proven |
| ASIC_SETUP | yes | asic_flow.worst_setup_slack_ns >= 0 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| ASIC_HOLD | yes | asic_flow.worst_hold_slack_ns >= 0 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| ASIC_DRC | yes | asic_flow.drc_violations == 0 at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| ASIC_AREA | yes | asic_flow.area_um2 > 0 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| ASIC_FMAX | yes | asic_flow.fmax_mhz >= 100 (fixed) at clocks {"clk": 10}; route "detailed" on sky130hd | proven |
| ASIC_POWER | yes | asic_power.energy_per_bytes_j > 0 (fixed) on sky130hd | proven |

## Files

- `rtl/`: 1 file written for this order, plus 1 copied unchanged from the Vulcan IP library (codec_8b10b).
- `tests/`: 8 test and reference-model files.
- `bench/`: 2 files.
- Left out: 2 generated data files or files over 256 KB (such as board vectors).
- In 1 file, comments that cited internal engine job numbers now read `[engine job]`; no code was changed.
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
