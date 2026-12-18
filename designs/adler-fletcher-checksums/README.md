# Register-Mapped Adler-32 and Fletcher-32 Checksums on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7 development builds (DEV data).** These are development results, not an evaluation.

A register-mapped checksum unit. The host appends a byte message one to eight bytes per register write, and the unit keeps the message's **Adler-32** (RFC 1950) and **Fletcher-32** (16-bit little-endian words, sums modulo 65,535) up to date, together with the message length and a count of appends.

## Setup

| Item | Value |
|---|---|
| Function | Adler-32 (RFC 1950) and Fletcher-32 over a streamed message |
| Host interface | 64-bit memory-mapped registers |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG` |
| Clock | 100 MHz |
| Built with | Vulcan 7 development builds (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design), at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.090 ns | +0.039 ns | +0.332 ns | +0.237 ns |
| Slow, 0 °C | +0.105 ns | +0.017 ns | +0.537 ns | +0.233 ns |
| Fast, 100 °C | +0.214 ns | +0.012 ns | +0.934 ns | +0.149 ns |
| Fast, 0 °C | +0.208 ns | +0.009 ns | +1.188 ns | +0.129 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.090 ns and hold +0.009 ns over the whole image; setup +4.228 ns on the paths to and from this design.
- **Resources, whole image:** 42,952 ALMs · 164 M20K · 1 DSP.
- **Resources, this design alone:** 829 ALMs · 0 M20K · 0 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 579 test vectors, each run 3 times: 1,737 board observations.
- **Checks:** 3,448 of 3,448 passed. A check is a register read or a counter change, compared with its expected value in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** the published check values, every short length with each append width, one message split in different ways, long constant and random messages, ignored out-of-range settings, and a negative control.

## Measured rate vs bound

This design has no throughput target; this page reports function and timing only.
