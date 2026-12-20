# Register-Mapped PCI Express Flow-Control Credit Checker on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7 development builds (DEV data).** These are development results, not an evaluation.

Decides whether a PCI Express transaction-layer packet (TLP) may be sent under the transmitter's **flow-control credits**. It keeps a header-credit and a data-credit counter for each of the posted, non-posted and completion classes; each counter is uninitialized, finite or infinite, with modular limit and consumed-credit arithmetic. The host offers a TLP (its class and data length) through a register; the unit sends it and charges the credits, or reports which counters blocked it. Out-of-range values are refused and counted.

## Setup

| Item | Value |
|---|---|
| Function | PCIe transmitter flow-control credits for posted, non-posted and completion TLPs |
| Host interface | 64-bit memory-mapped registers |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG` |
| Clock | 100 MHz |
| Built with | Vulcan 7 development builds (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design), at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.140 ns | +0.040 ns | +0.356 ns | +0.252 ns |
| Slow, 0 °C | +0.105 ns | +0.025 ns | +0.477 ns | +0.252 ns |
| Fast, 100 °C | +0.215 ns | +0.013 ns | +0.859 ns | +0.159 ns |
| Fast, 0 °C | +0.209 ns | +0.011 ns | +1.133 ns | +0.141 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.105 ns and hold +0.011 ns over the whole image; setup +4.677 ns on the paths to and from this design.
- **Resources, whole image:** 42,823 ALMs · 164 M20K · 1 DSP.
- **Resources, this design alone:** 516 ALMs · 0 M20K · 0 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 3,740 test vectors, each run 3 times: 11,220 board observations.
- **Checks:** 33,963 of 33,963 passed. A check is a register read or a counter change, compared with its expected value in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** each counter blocking alone, exact fits and the modular boundary on both sides, counter wrap-around, infinite counters, refusals, a fixed-seed random sequence, and negative controls.

## Measured rate vs bound

This design has no throughput target; this page reports function and timing only.

## Newer engine line (December 2026)

> **Vulcan 7, newest development line (DEV data).** Every number in this section is DEV data (development run, not an evaluation result).

Built again from its written intent by the newest line. The newer board test list has fewer vectors with more checks each (378 vectors, about 30 checks per vector): each counter blocking alone, exact fits and the modular boundary on both sides, counter wrap-around, infinite counters, refusals, 3,000 random offers and updates with a fixed seed, and a negative control.

| Item | Newer line | Earlier result (above) |
|---|---|---|
| 4-corner timing, whole image | closed · worst setup +0.091 ns · worst hold +0.003 ns | closed · worst setup +0.105 ns · worst hold +0.011 ns |
| Setup slack, paths to and from this design | +5.333 ns | +4.677 ns |
| Resources, whole image | 42,614 ALMs · 164 M20K · 1 DSP | 42,823 ALMs · 164 M20K · 1 DSP |
| Resources, this design alone | 501 ALMs · 0 M20K · 0 DSP | 516 ALMs · 0 M20K · 0 DSP |
| Board runs | 378 test vectors × 3 runs (1,134 observations) | 3,740 test vectors × 3 runs (11,220 observations) |
| Checks | 11,509 of 11,509 passed · 0 mismatches · 3 runs agree | 33,963 of 33,963 passed · 0 mismatches · 3 runs agree |
| Wall time · rework rounds | 2.1 h · 3 | — |
| Human input | 0 human answers or interventions during the run | — |

Per-corner slack of the newer board image (100 MHz, 950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.126 ns | +0.037 ns | +0.342 ns | +0.254 ns |
| Slow, 0 °C | +0.091 ns | +0.003 ns | +0.538 ns | +0.252 ns |
| Fast, 100 °C | +0.142 ns | +0.013 ns | +0.887 ns | +0.162 ns |
| Fast, 0 °C | +0.155 ns | +0.010 ns | +1.119 ns | +0.142 ns |

**Coverage note:** the engine lists 10 of 258 requirement rows as owed or not shown able to fail on the board; see the order record.
