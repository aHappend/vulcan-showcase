# Register-Mapped Saturating INT16 Vector ALU on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7 development builds (DEV data).** These are development results, not an evaluation.

A **four-lane 16-bit SIMD ALU**. For two 64-bit operands it presents ten lane-wise results at once: saturating signed and unsigned add and subtract, a rounded Q15 multiply, a high-half multiply, saturating absolute value, rounding average, a saturating left shift and a rounding right shift. A flag register marks every lane whose exact result was clamped, and a counter tracks operand writes.

## Setup

| Item | Value |
|---|---|
| Function | Four-lane 16-bit SIMD ALU with saturating and rounding operations |
| Host interface | 64-bit memory-mapped registers |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG` |
| Clock | 100 MHz |
| Built with | Vulcan 7 development builds (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design), at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.140 ns | +0.037 ns | +0.407 ns | +0.261 ns |
| Slow, 0 °C | +0.105 ns | +0.013 ns | +0.501 ns | +0.259 ns |
| Fast, 100 °C | +0.156 ns | +0.013 ns | +0.919 ns | +0.160 ns |
| Fast, 0 °C | +0.168 ns | +0.011 ns | +1.170 ns | +0.139 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.105 ns and hold +0.011 ns over the whole image; setup +5.859 ns on the paths to and from this design.
- **Resources, whole image:** 43,325 ALMs · 164 M20K · 5 DSP.
- **Resources, this design alone:** 1,126 ALMs · 0 M20K · 4 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 378 test vectors, each run 3 times: 1,134 board observations.
- **Checks:** 5,605 of 5,605 passed. A check is a register read or a counter change, compared with its expected value in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** all pairs of a set of lane corner values, every shift amount, a fixed random set, and negative controls.
- **Verified in simulation, not on the board:** the operand and counter values right after reset, because the board cannot be reset between runs.

## Measured rate vs bound

This design has no throughput target; this page reports function and timing only.
