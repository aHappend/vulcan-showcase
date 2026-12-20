# Register-Mapped I2C Bus Protocol Monitor on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7, newest development line (DEV data).** Every number on this page is DEV data (development run, not an evaluation result).

Decodes an **I2C bus** from SCL and SDA samples that the host writes, up to 8 samples per write, and logs the bus events: START, repeated START, STOP, address and data bytes with their acknowledge bit, idle clocks, and errors (both lines changing at once, or a byte cut short by a START or STOP). A 16-entry event log keeps each event with the number of its sample, and counters track samples, events, STARTs, STOPs, bytes, NACKs, errors, idle clocks and refused writes. The current line levels, whether a transfer is open and the bit count of an unfinished byte can be read at any time.

## Setup

| Item | Value |
|---|---|
| Function | I2C bus decoding and event logging from host-written line samples |
| Host interface | 64-bit memory-mapped registers (sample word, sample count, line state, 9 counters, a 16-entry event log) |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG` |
| Clock | 100 MHz |
| Built with | Vulcan 7, newest development line, December 2026 (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design) at the 100 MHz clock, at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.170 ns | +0.036 ns | +0.406 ns | +0.238 ns |
| Slow, 0 °C | +0.105 ns | +0.017 ns | +0.565 ns | +0.234 ns |
| Fast, 100 °C | +0.233 ns | +0.013 ns | +0.992 ns | +0.150 ns |
| Fast, 0 °C | +0.228 ns | +0.010 ns | +1.228 ns | +0.131 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.105 ns and hold +0.010 ns over the whole image; setup +2.151 ns on the paths to and from this design.
- **Resources, whole image:** 47,236 ALMs · 164 M20K · 1 DSP.
- **Resources, this design alone:** 5,476 ALMs · 0 M20K · 0 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 2,250 test vectors, each run 3 times: 6,750 board observations.
- **Checks:** 18,646 of 18,646 passed. A check is a register read or a counter change, compared with its expected value from an independent reference in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** acknowledged and not-acknowledged bytes, repeated STARTs and clock stretching, every error case, idle clocks, bytes split across writes, sample counts of 1 and 8 and the refused counts 0 and 9, more than 16 events (log wrap-around), 200 random transfers and 2,000 random sample words with a fixed seed, and the counters by their change per vector.
- **Verified in simulation, not on the board:** the wrap of the 32-bit sample number kept with each event, which would need about 537 million writes.

## Build record

- **Wall time:** 5.7 h from the start of the run to delivery (1 run).
- **Rework rounds:** 9 automatic repair rounds after a failed check.
- **Human input:** 0 human answers or interventions during the run.
- **Coverage note:** the engine lists 1 of 201 requirement rows as owed or not shown able to fail on the board; see the order record.

## Measured performance vs bound

This design has no throughput target; this page reports function and timing only.
