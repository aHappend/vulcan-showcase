# DDR4 streaming int16 dot product

[简体中文](README.zh-CN.md) · [Back to the overview](../../README.md)

> **Vulcan 9 order `20261226-914420`, ended 2026-12-26.** Every number below comes from the order's report; nothing is estimated.

Streams two int16 vectors of up to 8 Mi elements from DDR4 and returns their dot product.

## Result

| Item | Value |
|---|---|
| Device | Intel Arria 10 GX `10AX115N3F40E2SG`, ddr_stream shell |
| Board | 21 of 21 vector groups passed, 3 runs, identical in all 3 runs |
| FPGA | 16,023.0 ALM · 136 M20K · 32 DSP |
| Timing | 4 corners closed at 200 MHz compute clock, 100 MHz shell clock; design paths setup +0.226 ns |
| Mutation | 43 mutants, 30 caught; 13 not caught at delivery (after 1 later run). The report does not judge them. |
| RTL | 7 files, 806 lines; plus 4 files (832 lines) from the engine's IP library |
| Time | 3 h 40 min effective (4 h 25 min wall) |

## Not met

- Every contract requirement was proven.
- Mutation testing: 13 mutants not caught at delivery. The report does not judge them.

## FPGA timing (whole image, 4 corners, 950 mV)

| Corner | Setup | Hold | Recovery | Removal |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.142 ns | +0.037 ns | +0.411 ns | +0.234 ns |
| Slow, 0 °C | +0.105 ns | +0.005 ns | +0.527 ns | +0.236 ns |
| Fast, 100 °C | +0.196 ns | +0.013 ns | +0.939 ns | +0.143 ns |
| Fast, 0 °C | +0.202 ns | +0.010 ns | +1.205 ns | +0.125 ns |

This design's own paths: setup +0.226 ns, hold +0.012 ns. The whole-image worst slack includes the shell.

## Contract requirements

| ID | Core | Check | State |
|---|:---:|---|---|
| FUNC | yes | proven by its own test | proven |
| READS | yes | proven by its own test | proven |
| JOB_CYCLES | yes | proven by its own test | proven |
| HOST_ABI | yes | proven by its own test | proven |
| REJECT |  | proven by its own test | proven |
| BOARD | yes | board.vector_groups_not_passed == 0; no run that observed deterministic false counts (its facts held for that run alone) | proven |
| BOARD_RUNS | yes | board.image_runs == True | proven |
| BANDWIDTH | yes | board.role_jobs_per_s.large >= 508.63 (fixed) | proven |
| TIMING_SETUP | yes | full_build.worst_setup_slack_ns >= 0 (fixed) | proven |
| TIMING_HOLD | yes | full_build.worst_hold_slack_ns >= 0 (fixed) | proven |
| TIMING_RECOVERY | yes | full_build.worst_recovery_slack_ns >= 0 (fixed) | proven |
| TIMING_REMOVAL | yes | full_build.worst_removal_slack_ns >= 0 (fixed) | proven |
| CDC | yes | full_build.cdc_ok == True | proven |
| CDC_SKEW | yes | full_build.worst_max_skew_slack_ns >= 0 (fixed) | proven |
| CDC_NET_DELAY | yes | full_build.worst_net_delay_slack_ns >= 0 (fixed) | proven |

## Files

- `rtl/`: 7 files written for this order, plus 4 copied unchanged from the Vulcan IP library (async_mailbox, cdc_ram_lib, cdc_sync, host_image_load).
- `tests/`: 8 test and reference-model files.
- `bench/`: 1 file.
- Left out: 1 generated data files or files over 256 KB (such as board vectors).
- `evidence/summary.json`: the numbers on this page, machine-readable.

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
