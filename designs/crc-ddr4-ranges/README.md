# CRC-32 and CRC-64 over DDR4 Byte Ranges on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7 development builds (DEV data).** These are development results, not an evaluation.

Computes **CRC-32/ISO-HDLC** (IEEE 802.3), **CRC-32/BZIP2** or **CRC-64/XZ** over any byte range of the board's DDR4, at any alignment and length, in address order. A job can continue an earlier job's result, so a long range can be split into a chain of jobs. Both DDR4 channels are read in parallel into a 1,024-bit CRC datapath (128 bytes per clock). Jobs never write memory; invalid selections and ranges outside the memory are refused without memory access.

## Setup

| Item | Value |
|---|---|
| Function | CRC-32/ISO-HDLC, CRC-32/BZIP2 and CRC-64/XZ over any DDR4 byte range |
| Host interface | Data loaded into the board's DDR4 by DMA; jobs started and results read through 64-bit registers |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG`, 2 × DDR4 (34.13 GB/s memory bound) |
| Clock | 200 MHz compute clock |
| Built with | Vulcan 7 development builds (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design), at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.053 ns | +0.037 ns | +0.420 ns | +0.250 ns |
| Slow, 0 °C | +0.105 ns | +0.014 ns | +0.648 ns | +0.242 ns |
| Fast, 100 °C | +0.237 ns | +0.013 ns | +1.026 ns | +0.155 ns |
| Fast, 0 °C | +0.226 ns | +0.010 ns | +1.256 ns | +0.135 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.053 ns and hold +0.010 ns over the whole image; setup +0.435 ns on the paths to and from this design.
- **Resources, whole image:** 70,157 ALMs · 401 M20K · 1 DSP.
- **Resources, this design alone:** 19,556 ALMs · 70 M20K · 0 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 1,216 jobs, each run 3 times: 3,648 board observations.
- **Checks:** 4,853 of 4,853 passed. A check is a result word, a register read or counter change, a refused job, or a DDR4 region read back; each is compared with its expected value in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** the standard check strings at an odd address, every short length and start offset, a range ending at the last byte of DDR4, a 32 MiB buffer whole and as a chain of jobs, every refusal, and negative controls with one changed byte or bit.

## Measured rate vs bound

| Measurement on the board | Measured¹ | Bound | Measured / bound |
|---|---:|---:|---:|
| CRC-32/ISO-HDLC, 32 MiB buffer | 25.59 GB/s (75.0 % of the DDR4 peak) | ≥ 17.07 GB/s (50 % of the peak) | 1.50 × |
| CRC-64/XZ, 32 MiB buffer | 25.59 GB/s (75.0 % of the DDR4 peak) | ≥ 17.07 GB/s (50 % of the peak) | 1.50 × |
| CRC-32/ISO-HDLC, 32 MiB buffer: job cycles | 262,223 cycles (1.311 ms) | ≤ 393,216 cycles | 0.67 × |
| CRC-64/XZ, 32 MiB buffer: job cycles | 262,223 cycles (1.311 ms) | ≤ 393,216 cycles | 0.67 × |

---

¹ **Measured:** the median of the 3 board runs, timed by the platform's job-cycle counter at the 200 MHz compute clock. In the last column, above 1 is better for a bandwidth (a minimum) and below 1 is better for a cycle count (a maximum).

## Newer engine line (December 2026)

> **Vulcan 7, newest development line (DEV data).** Every number in this section is DEV data (development run, not an evaluation result).

Built again from its written intent by the newest line, and verified on the board with 1,304 jobs.

| Item | Newer line | Earlier result (above) |
|---|---|---|
| 4-corner timing, whole image | closed · worst setup +0.098 ns · worst hold +0.010 ns | closed · worst setup +0.053 ns · worst hold +0.010 ns |
| Setup slack, paths to and from this design | +0.292 ns | +0.435 ns |
| Resources, whole image | 72,209 ALMs · 401 M20K · 1 DSP | 70,157 ALMs · 401 M20K · 1 DSP |
| Resources, this design alone | 22,301 ALMs · 70 M20K · 0 DSP | 19,556 ALMs · 70 M20K · 0 DSP |
| Board runs | 1,304 jobs × 3 runs (3,912 observations) | 1,216 jobs × 3 runs (3,648 observations) |
| Checks | 5,397 of 5,397 passed · 0 mismatches · 3 runs agree | 4,853 of 4,853 passed · 0 mismatches · 3 runs agree |
| CRC-32/ISO-HDLC, 32 MiB: bandwidth¹ | 25.59 GB/s (75.0 % of the DDR4 peak), bound ≥ 17.07 GB/s | 25.59 GB/s (75.0 % of the DDR4 peak) |
| CRC-64/XZ, 32 MiB: bandwidth¹ | 25.59 GB/s (75.0 % of the DDR4 peak), bound ≥ 17.07 GB/s | 25.59 GB/s (75.0 % of the DDR4 peak) |
| CRC-32/ISO-HDLC, 32 MiB: job cycles¹ | 262,243 cycles (1.311 ms), bound ≤ 393,216 | 262,223 cycles (1.311 ms) |
| CRC-64/XZ, 32 MiB: job cycles¹ | 262,252 cycles (1.311 ms), bound ≤ 393,216 | 262,223 cycles (1.311 ms) |
| Wall time · rework rounds | 4.7 h · 3 | — |
| Human input | 0 human answers or interventions during the run | — |

Per-corner slack of the newer board image (200 MHz, 950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.098 ns | +0.037 ns | +0.443 ns | +0.259 ns |
| Slow, 0 °C | +0.105 ns | +0.013 ns | +0.637 ns | +0.249 ns |
| Fast, 100 °C | +0.197 ns | +0.012 ns | +0.937 ns | +0.161 ns |
| Fast, 0 °C | +0.202 ns | +0.010 ns | +1.225 ns | +0.135 ns |

**Coverage note:** the engine lists 5 of 92 requirement rows as owed or not shown able to fail on the board; see the order record.

¹ Newer line: the median of the board samples over the 3 runs (6 samples per 32 MiB measurement), timed by the platform's job-cycle counter at the 200 MHz compute clock.
