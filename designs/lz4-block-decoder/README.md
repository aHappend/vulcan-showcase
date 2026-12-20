# Batch LZ4 Block Decoder with Exact Error Reporting on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7, newest development line (DEV data).** Every number on this page is DEV data (development run, not an evaluation result).

Decodes a batch of up to 65,536 **raw LZ4 blocks** listed in a descriptor table in DDR4. For each block it writes the decoded bytes to the block's output buffer and a 16-byte status record: success, truncation, zero offset, offset out of range, length overflow, output capacity reached, or invalid descriptor, with the input position of the error and the number of bytes written. A malformed block is never decoded past its first error: the bytes decoded before it are kept and the rest of the output buffer is left untouched. Overlapping matches down to an offset of 1 are supported. The job reports how many blocks ended with each outcome, the total bytes written and the first failing block. Invalid job settings are refused without memory access.

## Setup

| Item | Value |
|---|---|
| Function | Batch decoding of raw LZ4 blocks with exact error reporting |
| Host interface | Descriptor table and compressed blocks loaded into the board's DDR4 by DMA; jobs started through 64-bit registers (table address, status-array address, block count); 7 result words (outcome counts, bytes written, first failing block) |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG`, 2 × DDR4 (34.13 GB/s memory bound) |
| Clock | 200 MHz compute clock |
| Built with | Vulcan 7, newest development line, December 2026 (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design) at the 200 MHz clock, at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.171 ns | +0.036 ns | +0.341 ns | +0.249 ns |
| Slow, 0 °C | +0.105 ns | +0.003 ns | +0.519 ns | +0.239 ns |
| Fast, 100 °C | +0.189 ns | +0.012 ns | +0.931 ns | +0.154 ns |
| Fast, 0 °C | +0.201 ns | +0.012 ns | +1.167 ns | +0.134 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.105 ns and hold +0.003 ns over the whole image; setup +0.232 ns on the paths to and from this design.
- **Resources, whole image:** 64,794 ALMs · 468 M20K · 1 DSP.
- **Resources, this design alone:** 14,467 ALMs · 137 M20K · 0 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 45 jobs, each run 3 times: 135 board observations.
- **Checks:** 407 of 407 passed. A check is a result word, a register read or counter change, a refused job, or a DDR4 region read back; each is compared with its expected value from an independent reference in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** blocks from a standard LZ4 compressor at its fast and high-compression settings on random, text-like and highly repetitive data, hand-built blocks for what a compressor rarely emits (offsets 1 and 65,535, overlapping matches, length-extension boundaries, end-of-block sequences, the one-byte block 0x00), every truncation case and error code with their precedence, capacity stops, every invalid descriptor, a block decoding to 64 MiB from a small input, a length overflow built from about 16.85 MB of extension bytes, a mixed batch of 2,048 blocks, a batch of 65,536 blocks, a status array and an output buffer ending at the top of DDR4, and every refused job.

## Build record

- **Wall time:** 5.4 h from the start of the run to delivery (1 run).
- **Rework rounds:** 6 automatic repair rounds after a failed check.
- **Human input:** 0 human answers or interventions during the run.
- **Coverage note:** the engine lists 26 of 175 requirement rows as owed or not shown able to fail on the board; see the order record.

## Measured performance vs bound

| Measurement on the board | Decoded bytes | Measured cycles¹ | Decoded bytes per cycle | Bound |
|---|---:|---:|---:|---:|
| One block, 8 MiB of random (incompressible) data | 8,388,608 | 1,081,602 (5.41 ms) | 7.76 | ≤ 4,198,400 cycles (≥ 2 bytes per cycle) |
| One block, 8 MiB of highly repetitive data | 8,388,608 | 1,050,800 (5.25 ms) | 7.98 | ≤ 4,198,400 cycles (≥ 2 bytes per cycle) |
| One block, 8 MiB of text-like data (reported only) | 8,388,608 | 3,215,557 (16.08 ms) | 2.61 | — |
| Mixed batch of 2,048 blocks (reported only) | 7,619,290 | 1,719,622 (8.60 ms) | 4.43 | — |

At the 200 MHz compute clock, 8 MiB of random data decodes at about 1.55 GB/s. The bound of at least 2 decoded bytes per cycle (400 MB/s) is about 1.2 % of the DDR4 peak, so memory never limits these jobs; the bound is about the decoding rate. The cycle counts predicted before any RTL was written were within 4 % on the two bounded jobs; the text-like block took 34 % more cycles than predicted and the batch 31 % fewer.

---

¹ **Measured:** the median of the 3 board runs, timed by the platform's job-cycle counter at the 200 MHz compute clock. Decoded bytes are the job's own count of output bytes written, which matched the reference in every run.
