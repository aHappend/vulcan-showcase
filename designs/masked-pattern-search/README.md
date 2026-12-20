# Masked Byte-Pattern Search over DDR4 Buffers on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7, newest development line (DEV data).** Every number on this page is DEV data (development run, not an evaluation result).

Finds every occurrence of a **byte pattern of 1 to 16 bytes** in a DDR4 buffer of up to 4 GiB, at any alignment. A mask marks pattern bytes that match any byte, and occurrences may overlap. The offsets of the first occurrences, up to a limit set by the host, are written to DDR4 in ascending order, and the job returns the total count and the first and last offsets. The matcher evaluates 128 start positions per clock. Out-of-range, misaligned or overlapping buffers are refused without memory access.

## Setup

| Item | Value |
|---|---|
| Function | Every occurrence of a masked 1–16-byte pattern in a DDR4 buffer |
| Host interface | Data loaded into the board's DDR4 by DMA; jobs started through 64-bit registers (input address and length, pattern, mask, output address, output limit); result words with the count, the first and last offsets and the offsets written |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG`, 2 × DDR4 (34.13 GB/s memory bound) |
| Clock | 200 MHz compute clock |
| Built with | Vulcan 7, newest development line, December 2026 (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design) at the 200 MHz clock, at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.100 ns | +0.035 ns | +0.403 ns | +0.272 ns |
| Slow, 0 °C | +0.105 ns | +0.016 ns | +0.604 ns | +0.272 ns |
| Fast, 100 °C | +0.210 ns | +0.012 ns | +0.979 ns | +0.158 ns |
| Fast, 0 °C | +0.198 ns | +0.008 ns | +1.225 ns | +0.136 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.100 ns and hold +0.008 ns over the whole image; setup +0.285 ns on the paths to and from this design.
- **Resources, whole image:** 76,199 ALMs · 406 M20K · 1 DSP.
- **Resources, this design alone:** 25,458 ALMs · 75 M20K · 0 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 67 jobs, each run 3 times: 201 board observations.
- **Checks:** 450 of 450 passed. A check is a result word, a register read or counter change, a refused job, or a DDR4 region read back; each is compared with its expected value from an independent reference in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** "aba" in "abababa" (overlapping matches), a 16-byte pattern at every offset modulo 128 and across a 4 KiB page, a match ending at the last byte of DDR4, an all-wildcard mask and inner wildcards, zeros in 1 MiB of zeros past the output limit, 32 MiB of random bytes with 1,000 planted, partly overlapping matches, a search over the whole 4 GiB, negative controls (a planted match with one byte changed, the pattern with one bit flipped) and every refusal.
- **Verified in simulation, not on the board:** that refused jobs issue no memory read, and the zero-length and shorter-than-pattern inputs.

## Build record

- **Wall time:** 4.6 h from the start of the run to delivery (1 run).
- **Rework rounds:** 2 automatic repair rounds after a failed check.
- **Human input:** 0 human answers or interventions during the run.
- **Coverage note:** the engine lists 1 of 82 requirement rows as owed or not shown able to fail on the board; see the order record.

## Measured performance vs bound

| Measurement on the board | Measured¹ | Bound | Measured / bound |
|---|---:|---:|---:|
| 16-byte pattern over 32 MiB of random bytes: job cycles | 262,278.5 cycles (1.311 ms; 6 samples) | ≤ 393,216 cycles | 0.67 × |

The time corresponds to about 25.59 GB/s of input, 75.0 % of the DDR4 peak; the bound is the 32 MiB read at 50 % of the peak.

---

¹ **Measured:** the median of the board samples over the 3 runs (3 samples per measurement unless the table says otherwise), timed by the platform's job-cycle counter at the 200 MHz compute clock. In the last column, below 1 means the job finished inside its cycle budget.
