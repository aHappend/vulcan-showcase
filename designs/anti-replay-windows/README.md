# Register-Mapped Sequence-Number Anti-Replay Windows on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7 development builds (DEV data).** These are development results, not an evaluation.

Keeps **four IPsec-style anti-replay windows**. Each channel has a window size of 1 to 64 and tracks its highest accepted 64-bit sequence number and which of the recent numbers were accepted. Each check of a sequence number on a channel gives one of five outcomes: a new highest number, a late number accepted inside the window, a duplicate, a number too old for the window, or the reserved value zero. Window state and accept, reject and refusal counters are readable through 64-bit registers.

## Setup

| Item | Value |
|---|---|
| Function | Four IPsec-style anti-replay windows over 64-bit sequence numbers |
| Host interface | 64-bit memory-mapped registers |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG` |
| Clock | 100 MHz |
| Built with | Vulcan 7 development builds (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design), at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.098 ns | +0.034 ns | +0.426 ns | +0.237 ns |
| Slow, 0 °C | +0.102 ns | +0.004 ns | +0.584 ns | +0.231 ns |
| Fast, 100 °C | +0.123 ns | +0.012 ns | +0.981 ns | +0.147 ns |
| Fast, 0 °C | +0.148 ns | +0.009 ns | +1.224 ns | +0.129 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.098 ns and hold +0.004 ns over the whole image; setup +2.976 ns on the paths to and from this design.
- **Resources, whole image:** 44,524 ALMs · 164 M20K · 1 DSP.
- **Resources, this design alone:** 2,658 ALMs · 0 M20K · 0 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 8,752 test vectors, each run 3 times: 26,256 board observations.
- **Checks:** 52,208 of 52,208 passed. A check is a register read or a counter change, compared with its expected value in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** every outcome on every channel, both window edges, jumps around the window size and very large jumps, the largest sequence number, the smallest and largest window sizes and refused sizes, interleaved channels, a fixed-seed random sequence per channel, and negative controls.

## Measured rate vs bound

This design has no throughput target; this page reports function and timing only.
