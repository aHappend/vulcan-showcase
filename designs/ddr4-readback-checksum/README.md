# DDR4 Read-Back, Checksum and Address-Space Probe on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7 development builds (DEV data).** These are development results, not an evaluation.

A design that checks the board's DDR4 path end to end. A read job streams a range of 64-byte lines from DDR4, across the 4 KiB pages that alternate between the two channels, and returns the XOR and the wrapping sum of all 64-bit words read, the first word and the line count. An address-space job writes a signature at a base address and at every single-bit address offset on each channel, reads them back, and reports where the memory wraps and the capacity this implies, which must equal the board's stated capacity. Jobs outside the memory, or with an invalid count or alignment, are refused without memory access.

## Setup

| Item | Value |
|---|---|
| Function | DDR4 path check: line checksums and per-channel capacity probe |
| Host interface | Data loaded into the board's DDR4 by DMA; jobs started and results read through 64-bit registers |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG`, 2 × DDR4 (34.13 GB/s memory bound) |
| Clock | 200 MHz compute clock |
| Built with | Vulcan 7 development builds (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design), at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.149 ns | +0.037 ns | +0.299 ns | +0.254 ns |
| Slow, 0 °C | +0.105 ns | +0.012 ns | +0.434 ns | +0.259 ns |
| Fast, 100 °C | +0.191 ns | +0.013 ns | +0.881 ns | +0.153 ns |
| Fast, 0 °C | +0.200 ns | +0.009 ns | +1.129 ns | +0.133 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.105 ns and hold +0.009 ns over the whole image; setup +0.514 ns on the paths to and from this design.
- **Resources, whole image:** 60,570 ALMs · 337 M20K · 1 DSP.
- **Resources, this design alone:** 10,074 ALMs · 6 M20K · 0 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 37 jobs, each run 3 times: 111 board observations.
- **Checks:** 294 of 294 passed. A check is a result word, a register read or counter change, a refused job, or a DDR4 region read back; each is compared with its expected value in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** reads of 1 to 4,096 lines, odd-line starts, page crossings in both directions between the two channels, the top and the middle of the memory, the address-space probe on both channels, and every refusal.
- **Address-space probe:** each channel wraps at 2 GiB (address bit 31), 4 GiB in total, which equals the board's stated capacity.

The board observations on this page were recorded in an earlier board session with the same board image and were checked against the expected values again afterwards; the board was not run a second time.

## Measured rate vs bound

This design has no throughput target; this page reports function and timing only.
