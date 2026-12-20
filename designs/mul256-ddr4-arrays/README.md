# Exact 256-bit Integer Multiplication over DDR4 Arrays on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7 development builds (DEV data).** These are development results, not an evaluation.

Multiplies arrays of **256-bit integers** held in DDR4. Each 64-byte input record holds the two operands, and each 64-byte output record receives their exact 512-bit product, with the operands read as unsigned or as two's-complement signed integers. The job also reports how many products do not fit in 256 bits. Misaligned, overlapping or out-of-range buffers are refused, and a job writes only its own output buffer.

## Setup

| Item | Value |
|---|---|
| Function | Exact 256 × 256 → 512-bit products, unsigned or signed |
| Host interface | Data loaded into the board's DDR4 by DMA; jobs started and results read through 64-bit registers |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG`, 2 × DDR4 (34.13 GB/s memory bound) |
| Clock | 200 MHz compute clock |
| Built with | Vulcan 7 development builds (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design), at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.059 ns | +0.037 ns | +0.335 ns | +0.234 ns |
| Slow, 0 °C | +0.105 ns | +0.012 ns | +0.441 ns | +0.230 ns |
| Fast, 100 °C | +0.200 ns | +0.012 ns | +0.851 ns | +0.146 ns |
| Fast, 0 °C | +0.200 ns | +0.008 ns | +1.136 ns | +0.128 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.059 ns and hold +0.008 ns over the whole image; setup +0.110 ns on the paths to and from this design.
- **Resources, whole image:** 72,553 ALMs · 438 M20K · 101 DSP.
- **Resources, this design alone:** 21,211 ALMs · 107 M20K · 100 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 33 jobs, each run 3 times: 99 board observations.
- **Checks:** 199 of 199 passed. A check is a result word, a register read or counter change, a refused job, or a DDR4 region read back; each is compared with its expected value in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** all ordered pairs of a set of corner values in both modes, a large random set with operand lengths spread over 1 to 256 bits, single-record, odd-length and maximum-length arrays, a guard region after each output that must stay unchanged, every refusal, and a negative control with one flipped operand bit.

## Measured rate vs bound

| Measurement on the board | Measured¹ | Bound | Measured / bound |
|---|---:|---:|---:|
| Signed job of 2^18 products: job cycles | 262,243 cycles (1.311 ms) | ≤ 655,360 cycles | 0.40 × |

---

¹ **Measured:** the median of the 3 board runs, timed by the platform's job-cycle counter at the 200 MHz compute clock. In the last column, below 1 means the job finished inside its cycle budget.

## Newer engine line (December 2026)

> **Vulcan 7, newest development line (DEV data).** Every number in this section is DEV data (development run, not an evaluation result).

Built again from its written intent by the newest line. The board job list grew from 33 to 54 jobs, including a signed job of the maximum 2^20 products.

| Item | Newer line | Earlier result (above) |
|---|---|---|
| 4-corner timing, whole image | closed · worst setup +0.105 ns · worst hold +0.006 ns | closed · worst setup +0.059 ns · worst hold +0.008 ns |
| Setup slack, paths to and from this design | +0.493 ns | +0.110 ns |
| Resources, whole image | 65,468 ALMs · 512 M20K · 101 DSP | 72,553 ALMs · 438 M20K · 101 DSP |
| Resources, this design alone | 14,462 ALMs · 181 M20K · 100 DSP | 21,211 ALMs · 107 M20K · 100 DSP |
| Board runs | 54 jobs × 3 runs (162 observations) | 33 jobs × 3 runs (99 observations) |
| Checks | 282 of 282 passed · 0 mismatches · 3 runs agree | 199 of 199 passed · 0 mismatches · 3 runs agree |
| Signed job of 2^18 products: job cycles¹ | 262,239 cycles (1.311 ms), bound ≤ 655,360 | 262,243 cycles (1.311 ms) |
| Wall time · rework rounds | 3.8 h · 1 | — |
| Human input | 0 human answers or interventions during the run | — |

Per-corner slack of the newer board image (200 MHz, 950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.137 ns | +0.038 ns | +0.226 ns | +0.239 ns |
| Slow, 0 °C | +0.105 ns | +0.006 ns | +0.519 ns | +0.236 ns |
| Fast, 100 °C | +0.170 ns | +0.011 ns | +0.929 ns | +0.151 ns |
| Fast, 0 °C | +0.187 ns | +0.010 ns | +1.164 ns | +0.131 ns |

**Coverage note:** the engine lists 3 of 80 requirement rows as owed or not shown able to fail on the board; see the order record.

¹ Newer line: the median of the board samples over the 3 runs, timed by the platform's job-cycle counter at the 200 MHz compute clock.
