# Register-Mapped 4-Lane INT8 Dot-Product Unit on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7 development builds (DEV data).** These are development results, not an evaluation.

A small accelerator that the host drives through 64-bit registers. The host writes two vectors of four signed 8-bit lanes; writing the second vector computes their dot product, which either replaces or is added to a signed 64-bit accumulator, depending on a mode bit. An operation counter and an identification register complete the register map.

## Setup

| Item | Value |
|---|---|
| Function | 4-lane signed INT8 dot product with a 64-bit accumulator |
| Host interface | 64-bit memory-mapped registers |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG` |
| Clock | 100 MHz |
| Built with | Vulcan 7 development builds (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design), at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.198 ns | +0.039 ns | +0.348 ns | +0.256 ns |
| Slow, 0 °C | +0.105 ns | +0.023 ns | +0.474 ns | +0.258 ns |
| Fast, 100 °C | +0.186 ns | +0.010 ns | +0.876 ns | +0.157 ns |
| Fast, 0 °C | +0.201 ns | +0.011 ns | +1.117 ns | +0.137 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.105 ns and hold +0.010 ns over the whole image; setup +4.607 ns on the paths to and from this design.
- **Resources, whole image:** 42,659 ALMs · 164 M20K · 3 DSP.
- **Resources, this design alone:** 193 ALMs · 0 M20K · 2 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 25 test vectors, each run 3 times: 75 board observations.
- **Checks:** 75 of 75 passed. A check is a register read or a counter change, compared with its expected value in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** the identification constant, register read-back, ignored writes to read-only registers, the extreme products, each lane alone, mixed-sign accumulation, both accumulation modes, the operation counter, and unlisted registers reading 0.
- **Verified in simulation, not on the board:** the register values right after reset, because the board cannot be reset between runs.

## Measured rate vs bound

This design has no throughput target; this page reports function and timing only.

## Newer engine line (December 2026)

> **Vulcan 7, newest development line (DEV data).** Every number in this section is DEV data (development run, not an evaluation result).

Built again from its written intent by the newest line. The resulting board image is bit-identical to the one above, so timing and resources are unchanged; the board test list grew from 25 to 41 vectors.

| Item | Newer line | Earlier result (above) |
|---|---|---|
| 4-corner timing, whole image | closed · worst setup +0.105 ns · worst hold +0.010 ns | closed · worst setup +0.105 ns · worst hold +0.010 ns |
| Setup slack, paths to and from this design | +4.607 ns | +4.607 ns |
| Resources, whole image | 42,659 ALMs · 164 M20K · 3 DSP | 42,659 ALMs · 164 M20K · 3 DSP |
| Resources, this design alone | 193 ALMs · 0 M20K · 2 DSP | 193 ALMs · 0 M20K · 2 DSP |
| Board runs | 41 test vectors × 3 runs (123 observations) | 25 test vectors × 3 runs (75 observations) |
| Checks | 190 of 190 passed · 0 mismatches · 3 runs agree | 75 of 75 passed · 0 mismatches · 3 runs agree |
| Wall time · rework rounds | 1.4 h · 2 | — |
| Human input | 0 human answers or interventions during the run | — |

Per-corner slack of the newer board image (100 MHz, 950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.198 ns | +0.039 ns | +0.348 ns | +0.256 ns |
| Slow, 0 °C | +0.105 ns | +0.023 ns | +0.474 ns | +0.258 ns |
| Fast, 100 °C | +0.186 ns | +0.010 ns | +0.876 ns | +0.157 ns |
| Fast, 0 °C | +0.201 ns | +0.011 ns | +1.117 ns | +0.137 ns |

**Coverage note:** the engine lists 2 of 25 requirement rows as owed or not shown able to fail on the board; see the order record.
