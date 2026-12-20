# RV64IM Processor Running Host-Loaded Programs from DDR4 on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7, newest development line (DEV data).** Every number on this page is DEV data (development run, not an evaluation result).

A 64-bit RISC-V processor (**RV64I plus the M extension**) that runs one program per job. The host places a 128 KiB program image in DDR4. Each job loads it into a 64 KiB instruction memory and a 64 KiB data memory, starts at PC = 0 with every register zero, and runs until a terminating event: ECALL, EBREAK, a misaligned or out-of-range fetch, load or store, an illegal instruction, or an instruction limit set by the host (up to 2^40). Programs can also load and store through a 64 KiB window into DDR4. At the end the job returns the cause, the PC, the instruction count, the trap value and all 32 registers, and writes the final data memory back to DDR4. The core is an in-order pipeline with result forwarding, a 64 × 64-bit multiplier on 9 DSP blocks and an iterative divider. Out-of-range, misaligned or overlapping job buffers are refused without memory access.

## Setup

| Item | Value |
|---|---|
| Function | RV64IM RISC-V core running host-loaded programs from DDR4 |
| Host interface | Program image loaded into the board's DDR4 by DMA; jobs started through 64-bit registers (image, output and window addresses, instruction limit); 40 result words (cause, PC, instruction count, trap value, x0–x31) |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG`, 2 × DDR4 (34.13 GB/s memory bound) |
| Clock | 200 MHz compute clock |
| Built with | Vulcan 7, newest development line, December 2026 (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design) at the 200 MHz clock, at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.116 ns | +0.036 ns | +0.353 ns | +0.292 ns |
| Slow, 0 °C | +0.105 ns | +0.009 ns | +0.442 ns | +0.274 ns |
| Fast, 100 °C | +0.238 ns | +0.012 ns | +0.933 ns | +0.173 ns |
| Fast, 0 °C | +0.230 ns | +0.010 ns | +1.162 ns | +0.142 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.105 ns and hold +0.009 ns over the whole image; setup +0.240 ns on the paths to and from this design.
- **Resources, whole image:** 65,633 ALMs · 429 M20K · 10 DSP.
- **Resources, this design alone:** 14,832 ALMs · 98 M20K · 9 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 1,166 jobs, each run 3 times: 3,498 board observations.
- **Checks:** 51,893 of 51,893 passed. A check is a result word, a register read or counter change, a refused job, or a DDR4 region read back; each is compared with its expected value from an independent reference in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** every RV64IM instruction (W-form sign extension, shifts by 0, 31, 32 and 63, every load width at every byte offset of both data regions), the M-extension corner cases (division by zero, the most negative value divided by −1, the MULH sign mixes), every terminating event, instruction limits of 1, one below a program's length and 2^40, illegal encodings (CSR accesses, FENCE.I, MRET, WFI, compressed, 48-, 64- and 80-bit and reserved encodings), C programs built with GCC at -O0 and -O2 (sorting, matrix multiply, CRC-32, recursion, DDR4 window traffic), 1,000 random programs, image, output and window at the top of DDR4, a negative control with one instruction bit flipped, and every refused start.

## Build record

- **Wall time:** 16.2 h from the start of the run to delivery (1 run).
- **Rework rounds:** 5 automatic repair rounds after a failed check.
- **Human input:** 0 human answers or interventions during the run.
- **Coverage note:** the engine lists 63 of 374 requirement rows as owed or not shown able to fail on the board; see the order record.

## Measured performance vs bound

| Program on the board | Instructions | Measured cycles¹ | Cycle bound | Instructions per cycle |
|---|---:|---:|---:|---:|
| Insertion sort of 4,096 64-bit values (GCC -O2) | 25,327,742 | 37,981,802 (189.9 ms) | ≤ 42,165,536 | 0.67 (bound ≥ 0.5) |
| Bitwise CRC-32 over 32 KiB, 10 times (GCC -O2) | 23,146,614 | 27,138,134 (135.7 ms) | ≤ 40,065,536 | 0.85 (bound ≥ 0.5) |
| Multiply/divide-heavy program (reported only) | 2,000,035 | 31,814,308 (159.1 ms) | — | 0.063 |
| Program loading mostly through the DDR4 window (reported only) | 524,346 | 1,363,194 (6.8 ms) | — | 0.38 |

The intent asks for at least 0.5 instructions per cycle on the two GCC -O2 programs, that is at most 2 cycles per instruction plus 65,536 cycles for loading the image and writing the data memory back. The cycle bounds in the table are the fixed limits checked on the board; they are stricter than that rule for these instruction counts. The architecture stated its expected cycle counts before any RTL was written (33.7 M and 24.9 M); the board measured 12.7 % and 9.0 % more.

---

¹ **Measured:** the median of the 3 board runs, timed by the platform's job-cycle counter at the 200 MHz compute clock. Instruction counts are the reference model's counts, which the board's own count matched in every run.
