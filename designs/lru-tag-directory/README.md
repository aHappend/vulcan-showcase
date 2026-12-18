# Register-Mapped 16-Entry LRU Tag Directory on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7 development builds (DEV data).** These are development results, not an evaluation.

A fully associative directory of **16 entries**, each empty or holding a unique 64-bit tag and a pin flag, kept in exact least-recently-used order. Commands: lookup; insert, which takes an empty entry or else evicts the least recently used unpinned entry, or is refused when every entry is pinned; remove; pin; and unpin. Each entry's state (in use, pinned, recency rank, tag) and the hit, miss, eviction and refusal counters are readable through 64-bit registers.

## Setup

| Item | Value |
|---|---|
| Function | Fully associative 16-entry directory of 64-bit tags in exact LRU order |
| Host interface | 64-bit memory-mapped registers |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG` |
| Clock | 100 MHz |
| Built with | Vulcan 7 development builds (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design), at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.181 ns | +0.040 ns | +0.465 ns | +0.259 ns |
| Slow, 0 °C | +0.105 ns | +0.023 ns | +0.560 ns | +0.253 ns |
| Fast, 100 °C | +0.217 ns | +0.012 ns | +1.012 ns | +0.162 ns |
| Fast, 0 °C | +0.215 ns | +0.010 ns | +1.250 ns | +0.142 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.105 ns and hold +0.010 ns over the whole image; setup +1.960 ns on the paths to and from this design.
- **Resources, whole image:** 44,710 ALMs · 164 M20K · 1 DSP.
- **Resources, this design alone:** 2,685 ALMs · 0 M20K · 0 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 94 test vectors, each run 3 times: 282 board observations.
- **Checks:** 5,165 of 5,165 passed. A check is a register read or a counter change, compared with its expected value in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** a full directory and its eviction order, re-insertion of a present tag, reuse of emptied entries, pinning and refusal with all entries pinned, extreme tag values, a fixed-seed random command sequence, and a negative control.

## Measured rate vs bound

This design has no throughput target; this page reports function and timing only.
