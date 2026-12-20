# AES-128-GCM Authenticated Records with a CRC-32C Check on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md)

> **Vulcan 7, newest development line (DEV data).** Every number on this page is DEV data (development run, not an evaluation result).

Protects data records with **AES-128-GCM** authenticated encryption (NIST SP 800-38D) and opens them again. A seal job reads up to 128 KiB of plaintext and up to 1 KiB of caller data from DDR4 and writes a self-describing record: a 64-byte cleartext header (lengths, the CRC-32C of the plaintext and the 96-bit nonce), the ciphertext and a 128-bit tag that also covers the header and the caller data. An open job checks the header format, then the tag, then the CRC-32C of the decrypted plaintext, and writes the plaintext only if all three pass; a record that fails any check writes no byte of memory. A load-key job installs the key and a zeroize job erases it. The GHASH multiplier takes one 16-byte block every 2 cycles. Invalid jobs, and seal or open jobs with no key installed, are refused without memory access.

## Setup

| Item | Value |
|---|---|
| Function | AES-128-GCM seal and open of self-describing records, with a CRC-32C check |
| Host interface | Inputs loaded into the board's DDR4 by DMA; jobs started through 64-bit registers (operation, key, nonce, buffer addresses and lengths); 3 result words (result code, result length, CRC-32C) |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG`, 2 × DDR4 (34.13 GB/s memory bound) |
| Clock | 200 MHz compute clock |
| Built with | Vulcan 7, newest development line, December 2026 (DEV data) |

## Timing and resources

Post-fit static timing of the full board image (the platform shell plus this design) at the 200 MHz clock, at all four corners (950 mV):

| Corner | Setup slack | Hold slack | Recovery slack | Removal slack |
|---|---:|---:|---:|---:|
| Slow, 100 °C | +0.025 ns | +0.036 ns | +0.420 ns | +0.244 ns |
| Slow, 0 °C | +0.105 ns | +0.016 ns | +0.638 ns | +0.240 ns |
| Fast, 100 °C | +0.164 ns | +0.014 ns | +0.992 ns | +0.152 ns |
| Fast, 0 °C | +0.173 ns | +0.009 ns | +1.235 ns | +0.129 ns |

- **4-corner timing closed:** every corner has positive setup, hold, recovery and removal slack.
- **Worst slack:** setup +0.025 ns and hold +0.009 ns over the whole image; setup +0.025 ns on the paths to and from this design.
- **Resources, whole image:** 78,322 ALMs · 471 M20K · 1 DSP.
- **Resources, this design alone:** 31,688 ALMs · 140 M20K · 0 DSP.

## Board verification

Results on the physical board:

- **Board runs:** 356 jobs, each run 3 times: 1,068 board observations.
- **Checks:** 1,829 of 1,829 passed. A check is a result word, a register read or counter change, a refused job, or a DDR4 region read back; each is compared with its expected value from an independent reference in all 3 runs. **0 mismatches**, and the 3 runs agree.
- **Test list:** a zeroize job followed by seal and open jobs refused for lack of a key; seals and opens of plaintexts from 0 to 131,072 bytes with caller data of 0 to 1,024 bytes; records made by the independent reference opened by the design; the "123456789" CRC-32C check value; published AES-128-GCM test cases, whose ciphertexts must equal the published ones; a record written and opened at the last byte of DDR4; negative controls (one bit flipped in the first and last ciphertext and tag bytes, the CRC field and a nonce byte, tampered or missing caller data, the wrong key, a valid tag with a wrong CRC, each header-format failure); and every refused start, each followed by a job that still opens a record with the installed key.

## Build record

- **Wall time:** 6.8 h from the start of the run to delivery (1 run).
- **Rework rounds:** 4 automatic repair rounds after a failed check.
- **Human input:** 0 human answers or interventions during the run.
- **Coverage note:** the engine lists 21 of 187 requirement rows as owed or not shown able to fail on the board; see the order record.

## Measured performance vs bound

| Measurement on the board | Measured cycles¹ | Plaintext bytes per cycle | Bound | Measured / bound |
|---|---:|---:|---:|---:|
| Seal 131,072 bytes of plaintext with 1,024 bytes of caller data | 17,761 (88.8 µs) | 7.38 | ≤ 36,864 | 0.48 × |
| Open that record | 17,265 (86.3 µs), 12 samples | 7.59 | ≤ 69,632 | 0.25 × |

The bounds allow 4 cycles per 16-byte block for a seal and 8 for an open, plus 4,096 cycles per job. At the 200 MHz compute clock the seal runs at about 1.48 GB/s of plaintext. The architecture predicted 19,500 and 19,000 cycles before any RTL was written; the board measured fewer for both.

---

¹ **Measured:** the median of the board samples over the 3 runs (3 samples per measurement unless the table says otherwise), timed by the platform's job-cycle counter at the 200 MHz compute clock. In the last column, below 1 means the job finished inside its cycle budget.
