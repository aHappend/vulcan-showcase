# 4-bit Grouped-Weight GEMV at DDR4 Speed on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7 development builds (DEV data).** These are development results, not an evaluation.

A matrix-vector multiply engine for **4-bit grouped weights (W4G128)**, sized for the linear layers of Qwen3-0.6B. It computes y = W·x for a matrix of 1,024 columns and 1,024, 2,048 or 3,072 rows. Each weight is a signed 4-bit integer, and each group of 128 consecutive weights in a row shares one fp16 scale; x and y are fp16 vectors. The weights and scales are spread over both DDR4 channels, so the matrix streams at memory speed. The host loads the data by DMA, starts each job through registers and reads y back from DDR4. A job whose buffers fall outside the memory, overlap or are misaligned, or whose row count is not supported, is refused without touching memory.

## Setup

| Item | Value |
|---|---|
| Function | W4G128 matrix-vector multiply for Qwen3-0.6B-sized layers |
| Host interface | Data loaded into the board's DDR4 by DMA; jobs started and results read through 64-bit registers |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG`, 2 × DDR4 (34.13 GB/s memory bound) |
| Clock | 200 MHz compute clock |
| Built with | Vulcan 7 development builds (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design), at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.143 ns | +0.036 ns | +0.247 ns | +0.263 ns |
| Slow, 0 °C | +0.105 ns | +0.002 ns | +0.511 ns | +0.251 ns |
| Fast, 100 °C | +0.201 ns | +0.010 ns | +0.830 ns | +0.160 ns |
| Fast, 0 °C | +0.204 ns | +0.010 ns | +1.128 ns | +0.141 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.105 ns and hold +0.002 ns over the whole image; setup +0.184 ns on the paths to and from this design.
- **Resources, whole image:** 127,989 ALMs · 523 M20K · 9 DSP.
- **Resources, this design alone:** 78,064 ALMs · 192 M20K · 8 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 22 jobs, each run 3 times: 66 board observations.
- **Checks:** 205 of 205 passed. A check is a result word, a register read or counter change, a refused job, or a DDR4 region read back; each is compared with its expected value in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** all three row counts, and refused jobs that each break one rule (capacity, overlap, alignment or row count).
- **Bit-exact:** every y vector read back from DDR4 equalled its expected value bit for bit, in all 3 runs.
- **Verified in simulation, not on the board:** the cycle count that the design reports in its own result word, because that value depends on memory timing. The rate below uses the platform's job-cycle counter, which was read on the board.

## Measured rate vs bound

| Measurement on the board | Measured¹ | Bound | Measured / bound |
|---|---:|---:|---:|
| Effective read bandwidth of weights + scales, 3,072 rows | 29.53 GB/s (86.5 % of the DDR4 peak) | ≥ 17.07 GB/s (50 % of the peak) | 1.73 × |

---

¹ **Measured:** the median of the 3 board runs, timed by the platform's job-cycle counter at the 200 MHz compute clock. In the last column, above 1 means the bandwidth beats its minimum.

## Newer engine line (December 2026)

> **Vulcan 7, newest development line (DEV data).** Every number in this section is DEV data (development run, not an evaluation result).

Built again from its written intent by the newest line. The board job list grew from 22 to 49 jobs, now including a 2,048-row job whose buffers end at the top of DDR4 and more refusals.

| Item | Newer line | Earlier result (above) |
|---|---|---|
| 4-corner timing, whole image | closed · worst setup +0.100 ns · worst hold +0.001 ns | closed · worst setup +0.105 ns · worst hold +0.002 ns |
| Setup slack, paths to and from this design | +0.100 ns | +0.184 ns |
| Resources, whole image | 127,553 ALMs · 591 M20K · 9 DSP | 127,989 ALMs · 523 M20K · 9 DSP |
| Resources, this design alone | 76,351 ALMs · 260 M20K · 8 DSP | 78,064 ALMs · 192 M20K · 8 DSP |
| Board runs | 49 jobs × 3 runs (147 observations) | 22 jobs × 3 runs (66 observations) |
| Checks | 386 of 386 passed · 0 mismatches · 3 runs agree | 205 of 205 passed · 0 mismatches · 3 runs agree |
| Read bandwidth of weights + scales, 3,072 rows¹ | 29.44 GB/s (86.2 % of the DDR4 peak), bound ≥ 17.07 GB/s | 29.53 GB/s (86.5 % of the DDR4 peak) |
| Job cycles, 3,072 rows¹ | 11,020 cycles (55.1 µs), bound ≤ 19,007 | — |
| Wall time · rework rounds | 7.5 h over 2 runs (one restart) · 6 | — |
| Human input | 0 human answers to design questions; 2 operator interventions (one restart, one configuration change) | — |

Per-corner slack of the newer board image (200 MHz, 950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.100 ns | +0.039 ns | +0.342 ns | +0.241 ns |
| Slow, 0 °C | +0.105 ns | +0.017 ns | +0.559 ns | +0.238 ns |
| Fast, 100 °C | +0.226 ns | +0.001 ns | +0.892 ns | +0.156 ns |
| Fast, 0 °C | +0.229 ns | +0.011 ns | +1.152 ns | +0.135 ns |

**Coverage note:** the engine lists 5 of 51 requirement rows as owed or not shown able to fail on the board; see the order record.

¹ Newer line: the median of the board samples over the 3 runs, timed by the platform's job-cycle counter at the 200 MHz compute clock.
