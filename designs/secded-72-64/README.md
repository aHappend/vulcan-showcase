# Register-Mapped (72,64) SECDED Error-Correcting Code on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7, newest development line (DEV data).** Every number on this page is DEV data (development run, not an evaluation result).

Encodes and decodes the **(72,64) extended Hamming code** used for SECDED memory protection: 64 data bits, 7 Hamming check bits at the power-of-two positions and an overall parity bit. Encoding returns the 8 check bits of a data word. Decoding takes a received data word and check byte and returns the corrected data, the syndrome, the overall parity, the outcome (clean, single error corrected, double error detected, or uncorrectable) and which bit was corrected. Two counters count corrected and uncorrectable decodes.

## Setup

| Item | Value |
|---|---|
| Function | (72,64) extended Hamming encode, single-error correct, double-error detect |
| Host interface | 64-bit memory-mapped registers (data, check bits, received word, decoded data, syndrome and outcome, two counters) |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG` |
| Clock | 100 MHz |
| Built with | Vulcan 7, newest development line, December 2026 (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design) at the 100 MHz clock, at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.221 ns | +0.037 ns | +0.295 ns | +0.263 ns |
| Slow, 0 °C | +0.105 ns | +0.016 ns | +0.451 ns | +0.222 ns |
| Fast, 100 °C | +0.266 ns | +0.012 ns | +0.851 ns | +0.156 ns |
| Fast, 0 °C | +0.251 ns | +0.011 ns | +1.137 ns | +0.131 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.105 ns and hold +0.011 ns over the whole image; setup +6.321 ns on the paths to and from this design.
- **Resources, whole image:** 42,554 ALMs · 164 M20K · 1 DSP.
- **Resources, this design alone:** 357 ALMs · 0 M20K · 0 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 4,527 test vectors, each run 3 times: 13,581 board observations.
- **Checks:** 16,751 of 16,751 passed. A check is a register read or a counter change, compared with its expected value from an independent reference in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** the check bits of corner words and 500 random words, all 72 single-bit errors of 4 codewords, all 2,556 double-bit errors of one codeword, 1,000 random 3-bit errors, the counters by their change across each vector, and negative controls (a data word with one bit flipped must get different check bits; a codeword with one bit flipped must never decode as clean).
- **Verified in simulation, not on the board:** the register values right after reset, because the board cannot be reset between runs.

## Build record

- **Wall time:** 3.1 h from the start of the run to delivery (1 run).
- **Rework rounds:** 4 automatic repair rounds after a failed check.
- **Human input:** 0 human answers or interventions during the run.
- **Coverage note:** the engine lists all 48 requirement rows as covered; none is owed.

## Measured performance vs bound

This design has no throughput target; this page reports function and timing only.
