<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo-dark.svg">
    <img src="brand/logo.svg" width="440" alt="Vulcan">
  </picture>
  <h1>Vulcan Silicon Showcase</h1>
  <p>LLM accelerators, FPGA chip designs and RTL IP built with Vulcan</p>
  <p>
    <img src="https://img.shields.io/badge/FPGA-Intel_Arria_10_GX-0f766e?style=flat-square" alt="FPGA: Intel Arria 10 GX">
    <img src="https://img.shields.io/badge/License-MIT-64748b?style=flat-square" alt="License: MIT">
  </p>
  <p><strong>English</strong> · <a href="README.zh-CN.md">简体中文</a></p>
</div>

---

Vulcan is a private, closed-source AI hardware-design engine. This repository is its public showcase. It covers two Vulcan generations and a set of standalone RTL IP cores:

- **1. LLMs on the board:** three LLM accelerators, built with Vulcan 7 development builds (December 2026); 200 MHz compute clock.
- **2. More designs on the board:** 17 designs (a RISC-V processor, compression, encryption, DDR4 streaming, arithmetic, checksums, error correction and control logic), built with Vulcan 7 development builds (DEV data).
- **3. Chip fleet:** 19 chips, built with Vulcan 3.0 and published in November 2026 (100 MHz timing target).
- **4. RTL IP:** 12 standalone RTL cores.

The LLM accelerators, the designs in section 2 and the chip fleet use the same FPGA device, Intel Arria 10 GX `10AX115N3F40E2SG`.









<!-- vulcan9:begin -->
## Vulcan 9 designs (December 2026)

51 designs ordered with Vulcan 9 this week and ended, one page each with the RTL, the tests and where every number comes from. A design ordered more than once shows its latest delivered run. Only proven results are counted:

- **47** passed on the board with identical signatures in all 3 runs;
- **47** closed timing at all 4 corners in the full board image;
- **9** also finished a sky130hd layout with detailed routing and 0 DRC violations; in 7 of them the delivered route still has max-slew or max-capacitance violations, counted on each page;
- **3** have a requirement that was not met or not measured, and **33** have mutants not caught at delivery; both are listed below and on each page.

| Design | Size | Shell | Board | Not met | Effective time |
| :--- | :---: | :--- | :--- | :--- | ---: |
| [8b/10b codec](designs/enc8b10b/) | medium | softreg | 1,595/1,595 groups × 3 runs, identical | 10 mutants not caught | 8 h 47 min |
| [8×8 inverse DCT](designs/idct8x8-host/) | medium | softreg | 60,013/60,013 groups × 3 runs, identical | — | 6 h 47 min |
| [AES-128 encryption](designs/aes128-enc/) | medium | softreg | 5,002/5,002 groups × 3 runs, identical | 5 mutants not caught | 10 h 41 min |
| [DDR4 streaming int16 dot product](designs/ddr-stream/) | medium | ddr_stream | 21/21 groups × 3 runs, identical | 13 mutants not caught | 3 h 40 min |
| [Ethernet frame checker](designs/eth-frame-check/) | medium | softreg | 5,000/5,000 groups × 3 runs, identical | 9 mutants not caught | 6 h 3 min |
| [Machine timer and interrupt controller](designs/irq-ctrl/) | medium | softreg | 6,000/6,000 groups × 3 runs, identical | 57 mutants not caught | 7 h 31 min |
| [RV32IM execute unit](designs/rv32-exu/) | medium | softreg | 50,000/50,000 groups × 3 runs, identical | 3 mutants not caught | 6 h 50 min |
| [SHA-256 hash](designs/sha256-host/) | medium | softreg | 506/506 groups × 3 runs, identical | 23 mutants not caught | 10 h 17 min |
| [Sine and cosine unit](designs/sincos16/) | medium | softreg | 65,538/65,538 groups × 3 runs, identical | — | 6 h 34 min |
| [SPI host controller](designs/spi-host/) | medium | softreg | 10,000/10,000 groups × 3 runs, identical | — | 6 h 8 min |
| [Three-phase PWM with dead time](designs/pwm3-dt/) | medium | softreg | 1,001/1,001 groups × 3 runs, identical | — | 6 h 22 min |
| [UART with CRC-16 frame checks](designs/uart-frame/) | medium | softreg | 48/48 groups × 3 runs, identical | — | 2 h 10 min |
| [(72,64) SECDED codec](designs/secded64/) | small | softreg | 50,000/50,000 groups × 3 runs, identical | 9 mutants not caught | 6 h 52 min |
| [16-entry masked CAM](designs/cam16/) | small | softreg | 32,000/32,000 groups × 3 runs, identical | — | 5 h 10 min |
| [16×16 signed multiplier](designs/mul16s/) | small | — | — | — | 4 h 18 min |
| [32-bit barrel shifter](designs/shifter32/) | small | softreg | 14,368/14,368 groups × 3 runs, identical | 4 mutants not caught | 2 h 42 min |
| [32-bit GCD unit](designs/gcd32/) | small | softreg | 50,000/50,000 groups × 3 runs, identical | ASIC_SS; 5 mutants not caught | 2 h 36 min |
| [4-way arbiter, formally proved](designs/rr4/) | small | — | — | 1 mutants not caught | 23 min |
| [64-bit bit-manipulation unit](designs/bitcount/) | small | softreg | 30,230/30,230 groups × 3 runs, identical | — | 4 h 58 min |
| [64×512 synchronous FIFO](designs/sync-fifo/) | small | softreg | 6,482/6,482 groups × 3 runs, identical | 2 mutants not caught | 1 h 50 min |
| [8-channel PWM and timer bank](designs/pwm-bank/) | small | softreg | 1,040/1,040 groups × 3 runs, identical | 5 mutants not caught | 1 h 55 min |
| [8-input sorting network](designs/sort8/) | small | softreg | 32,000/32,000 groups × 3 runs, identical | — | 6 h 7 min |
| [8-way tree pseudo-LRU](designs/plru8/) | small | softreg | 11,623/11,623 groups × 3 runs, identical | 3 mutants not caught | 2 h 39 min |
| [Base64 codec](designs/base64/) | small | softreg | 1,200/1,200 groups × 3 runs, identical | 31 mutants not caught | 2 h 15 min |
| [Binary/BCD converter](designs/bcd-conv/) | small | softreg | 42,919/42,919 groups × 3 runs, identical | — | 6 h 19 min |
| [Biquad IIR filter](designs/biquad/) | small | softreg | 64/64 groups × 3 runs, identical | 11 mutants not caught | 6 h 25 min |
| [Byte histogram](designs/histogram/) | small | softreg | 14/14 groups × 3 runs, identical | 5 mutants not caught | 6 h 15 min |
| [COBS codec](designs/cobs/) | small | softreg | 3,557/3,557 groups × 3 runs, identical | 16 mutants not caught | 6 h 20 min |
| [CRC-32 stream unit](designs/crc32-stream/) | small | softreg | 100/100 groups × 3 runs, identical | 4 mutants not caught | 1 h 34 min |
| [Frequency meter](designs/freq-meter/) | small | softreg | 563/563 groups × 3 runs, identical | — | 6 h 30 min |
| [Gray-code converter and counter](designs/gray-conv/) | small | softreg | 42,401/42,401 groups × 3 runs, identical | 1 mutants not caught | 4 h 8 min |
| [Half-precision float unit](designs/fp16-unit/) | small | softreg | 102,717/102,717 groups × 3 runs, identical | 54 mutants not caught | 3 h 45 min |
| [INT8 dot product, 8 lanes](designs/int8-dot8/) | small | softreg | 2,500/2,500 groups × 3 runs, identical | 5 mutants not caught | 8 h 1 min |
| [Integer square root](designs/isqrt32/) | small | softreg | 62,286/62,286 groups × 3 runs, identical | — | 6 h 50 min |
| [Machine-mode CSRs and traps](designs/csr-m/) | small | — | — | 4 mutants not caught | 5 h 7 min |
| [Manchester codec](designs/manchester/) | small | softreg | 501/501 groups × 3 runs, identical | 3 mutants not caught | 3 h 8 min |
| [Moving-average filter](designs/movavg/) | small | softreg | 1,220/1,220 groups × 3 runs, identical | 6 mutants not caught | 2 h 8 min |
| [Multiply-accumulate bank](designs/mac-bank/) | small | softreg | 10/10 groups × 3 runs, identical | 12 mutants not caught | 5 h 17 min |
| [MurmurHash3](designs/murmur3/) | small | softreg | 5,386/5,386 groups × 3 runs, identical | 15 mutants not caught | 1 h 42 min |
| [PackBits codec](designs/packbits/) | small | softreg | 1,060/1,060 groups × 3 runs, identical | — | 2 h 9 min |
| [PRBS generator and checker](designs/prbs-gen/) | small | softreg | 1,068/1,068 groups × 3 runs, identical | 14 mutants not caught | 2 h 57 min |
| [Quadrature encoder interface](designs/quad-dec/) | small | softreg | 334/334 groups × 3 runs, identical | — | 2 h 7 min |
| [Real-time clock and calendar](designs/rtc-cal/) | small | softreg | 5,105/5,105 groups × 3 runs, identical | — | 4 h 31 min |
| [RISC-V M-extension unit](designs/muldiv32/) | small | softreg | 30,200/30,200 groups × 3 runs, identical | — | 8 h 18 min |
| [RISC-V register file](designs/regfile32/) | small | — | — | FMAX; 2 mutants not caught | 6 h 17 min |
| [Round-robin arbiter](designs/rr-arbiter/) | small | softreg | 3,200/3,200 groups × 3 runs, identical | 4 mutants not caught | 1 h 33 min |
| [RV32C instruction expander](designs/rvc-expand/) | small | softreg | 65,536/65,536 groups × 3 runs, identical | 26 mutants not caught | 9 h 27 min |
| [RV32I ALU](designs/alu32/) | small | softreg | 100,000/100,000 groups × 3 runs, identical | ASIC_SS; 8 mutants not caught | 10 h 19 min |
| [Timer and watchdog](designs/wdt-timer/) | small | softreg | 6,524/6,524 groups × 3 runs, identical | — | 5 h 48 min |
| [Weighted round-robin arbiter](designs/wrr-arb/) | small | softreg | 304/304 groups × 3 runs, identical | 30 mutants not caught | 1 h 41 min |
| [XTEA cipher](designs/xtea/) | small | softreg | 40,020/40,020 groups × 3 runs, identical | — | 5 h 20 min |

Effective time counts the minutes in which a job of the order was running or a model session was working; waiting for answers, queues and outages are left out.
<!-- vulcan9:end -->

## What's new (December 2026)

12 designs passed on the board with the newest Vulcan 7 development line (DEV data: development runs, not evaluation results): 6 new designs and 6 earlier designs built again. Each closed 4-corner post-fit timing in the full board image, every board check passed in each of 3 repeated runs, and 10 of the 12 runs needed no human input.

- **New:** [RV64IM processor](designs/rv64im-processor/) runs GCC-built RISC-V programs from DDR4; 51,893 of 51,893 board checks; insertion sort at 0.67 instructions per cycle (37.98 M cycles vs a 42.17 M bound).
- **New:** [LZ4 block decoder](designs/lz4-block-decoder/) decodes batches of LZ4 blocks with exact error reporting; 407 of 407 board checks; 7.76 decoded bytes per cycle on 8 MiB of random data (bound ≥ 2).
- **New:** [AES-128-GCM record engine](designs/aes-gcm-records/) seals and opens authenticated records with a CRC-32C check; 1,829 of 1,829 board checks; a 128 KiB seal in 17,761 cycles (bound ≤ 36,864).
- **New:** [Masked pattern search](designs/masked-pattern-search/) finds every match of a 1–16-byte masked pattern in DDR4; 450 of 450 board checks; 32 MiB searched in 1.31 ms, 75 % of the DDR4 peak (bound: 50 %).
- **New:** [I2C bus monitor](designs/i2c-bus-monitor/) decodes and logs I2C bus events from line samples; 18,646 of 18,646 board checks.
- **New:** [(72,64) SECDED codec](designs/secded-72-64/) encodes, corrects single-bit errors and detects double-bit errors; 16,751 of 16,751 board checks.
- **Built again with the newest line:** [W4G128 GEMV](designs/w4g128-gemv/#newer-engine-line-december-2026) · [CRC-32 / CRC-64 engine](designs/crc-ddr4-ranges/#newer-engine-line-december-2026) · [256-bit multiplier](designs/mul256-ddr4-arrays/#newer-engine-line-december-2026) · [PCIe flow-control credits](designs/pcie-flow-control-credits/#newer-engine-line-december-2026) · [INT8 dot-product unit](designs/int8-dot4/#newer-engine-line-december-2026) · [DDR4 read-back and address probe](designs/ddr4-readback-checksum/#newer-engine-line-december-2026). Each page has a new "Newer engine line" section with the newer numbers next to the earlier ones.

## 1. LLMs on the board

| Demo | Runs on the FPGA | Verified on the board | Device rate |
| :--- | :--- | :--- | :--- |
| [Qwen3-0.6B board chat](demos/qwen3-0.6b-board-chat/) | Qwen3-0.6B decoder, all 28 layers | Bit-exact against the software reference on the board test suite; demo: 10 questions, all 1,753 tokens matched | 89.9 tok/s (84.9 % of the board's DDR4 bandwidth) |
| [Gemma-4-E4B board chat](demos/gemma4-e4b-board-chat/) | Gemma-4-E4B decoder, all 42 layers | Bit-exact against the software reference on the board test suite; demo: 10 questions, all 2,670 tokens matched | 11.6 tok/s (84.0 % of the board's DDR4 bandwidth) |
| [Qwen3-4B speculative-decoding drafter](demos/speculative-drafter-board/) | Block drafter for Qwen3-4B, all 5 layers, 16-token blocks | All 1,447 recorded draft rounds replayed in each of 23 runs (33,281 rounds); every output row matched the W4G128 software reference bit for bit; deliberately corrupted weight images were caught | 11.58 draft rounds/s at short context |

## 2. More designs on the board

Seventeen designs, built with Vulcan 7 development builds (DEV data: development results, not an evaluation) and run on the same FPGA board. Each design closed 4-corner post-fit timing in the full board image, and every board check passed in each of 3 repeated runs. The last six rows are new in December 2026, built with the newest line; six of the earlier designs were also built again with it (see What's new).

| Design | Function | Clock | Board verification | Measured vs bound |
| :--- | :--- | :--- | :--- | :--- |
| [W4G128 GEMV](designs/w4g128-gemv/) | W4G128 matrix-vector multiply for Qwen3-0.6B-sized layers | 200 MHz | 22 jobs × 3 runs · 205/205 checks · 0 mismatches | 29.53 GB/s (86.5 % of DDR4 peak) vs ≥ 17.07 GB/s |
| [INT8 dot-product unit](designs/int8-dot4/) | 4-lane signed INT8 dot product with a 64-bit accumulator | 100 MHz | 25 vectors × 3 runs · 75/75 checks · 0 mismatches | — |
| [DDR4 read-back and address probe](designs/ddr4-readback-checksum/) | DDR4 path check: line checksums and per-channel capacity probe | 200 MHz | 37 jobs × 3 runs · 294/294 checks · 0 mismatches | — |
| [CRC-32 / CRC-64 engine](designs/crc-ddr4-ranges/) | CRC-32/ISO-HDLC, CRC-32/BZIP2 and CRC-64/XZ over any DDR4 byte range | 200 MHz | 1,216 jobs × 3 runs · 4,853/4,853 checks · 0 mismatches | 25.59 GB/s (75.0 % of DDR4 peak) vs ≥ 17.07 GB/s |
| [256-bit multiplier](designs/mul256-ddr4-arrays/) | Exact 256 × 256 → 512-bit products, unsigned or signed | 200 MHz | 33 jobs × 3 runs · 199/199 checks · 0 mismatches | 262,243 cycles vs ≤ 655,360 |
| [Adler-32 / Fletcher-32](designs/adler-fletcher-checksums/) | Adler-32 (RFC 1950) and Fletcher-32 over a streamed message | 100 MHz | 579 vectors × 3 runs · 3,448/3,448 checks · 0 mismatches | — |
| [PCIe flow-control credits](designs/pcie-flow-control-credits/) | PCIe transmitter flow-control credits for posted, non-posted and completion TLPs | 100 MHz | 3,740 vectors × 3 runs · 33,963/33,963 checks · 0 mismatches | — |
| [LRU tag directory](designs/lru-tag-directory/) | Fully associative 16-entry directory of 64-bit tags in exact LRU order | 100 MHz | 94 vectors × 3 runs · 5,165/5,165 checks · 0 mismatches | — |
| [Anti-replay windows](designs/anti-replay-windows/) | Four IPsec-style anti-replay windows over 64-bit sequence numbers | 100 MHz | 8,752 vectors × 3 runs · 52,208/52,208 checks · 0 mismatches | — |
| [Saturating INT16 ALU](designs/saturating-int16-alu/) | Four-lane 16-bit SIMD ALU with saturating and rounding operations | 100 MHz | 378 vectors × 3 runs · 5,605/5,605 checks · 0 mismatches | — |
| [Shared-buffer queues](designs/shared-buffer-queues/) | Four FIFO queues sharing one 64-entry buffer with reserves and limits | 100 MHz | 5,418 vectors × 3 runs · 70,965/70,965 checks · 0 mismatches | — |
| [RV64IM processor](designs/rv64im-processor/) | RV64IM RISC-V core running host-loaded programs from DDR4 | 200 MHz | 1,166 jobs × 3 runs · 51,893/51,893 checks · 0 mismatches | 37,981,802 cycles vs ≤ 42,165,536 (insertion sort) |
| [LZ4 block decoder](designs/lz4-block-decoder/) | Batch decoding of raw LZ4 blocks with exact error reporting | 200 MHz | 45 jobs × 3 runs · 407/407 checks · 0 mismatches | 1,081,602 cycles vs ≤ 4,198,400 (8 MiB random block) |
| [AES-128-GCM record engine](designs/aes-gcm-records/) | AES-128-GCM seal and open of self-describing records, with a CRC-32C check | 200 MHz | 356 jobs × 3 runs · 1,829/1,829 checks · 0 mismatches | 17,761 cycles vs ≤ 36,864 (128 KiB seal) |
| [Masked pattern search](designs/masked-pattern-search/) | Every occurrence of a masked 1–16-byte pattern in a DDR4 buffer | 200 MHz | 67 jobs × 3 runs · 450/450 checks · 0 mismatches | 262,278.5 cycles vs ≤ 393,216 (32 MiB) |
| [I2C bus monitor](designs/i2c-bus-monitor/) | I2C bus decoding and event logging from host-written line samples | 100 MHz | 2,250 vectors × 3 runs · 18,646/18,646 checks · 0 mismatches | — |
| [(72,64) SECDED codec](designs/secded-72-64/) | (72,64) extended Hamming encode, single-error correct, double-error detect | 100 MHz | 4,527 vectors × 3 runs · 16,751/16,751 checks · 0 mismatches | — |

## 3. Chip fleet

Every chip listed below completed **4-corner Quartus Prime 17.1 post-fit STA** inside the full PCIe Gen3x8 + DDR4-2133 platform shell (`10AX115N3F40E2SG`, all 95 active clocks closed) and **physical board hardware-in-the-loop** bit-exact execution. Every public chip package linked below provides open synthesizable SystemVerilog RTL, self-checking verification harnesses, 4-corner post-fit static timing receipts, physical PCIe Gen3x8 + DDR4-2133 board execution receipts, matched CPU/GPU benchmarks, and full engineering reports (`REPORT.pdf`).

| Chip | Family | Architecture and datapath | Core Fmax (100 MHz target) | Whole-shell utilization | Board HIL | Report |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| [**`ANVIL-Q1-HT`**](https://github.com/aHappend/anvil-q/tree/main/chips/anvil-q1-ht) | [`anvil-q`](https://github.com/aHappend/anvil-q) | Full 24-layer Qwen2.5-0.5B-Instruct-AWQ (896d, 14:2 GQA, 151,936 vocab, 458.3 MB real weights) W4A16 inference accelerator · 64-MAC parallel dot-product array, 512-bit DDR4 burst CDC & 36/36 deterministic physical runs | **`104.85 MHz`** (`+0.463 ns`) | `126,613 (30 %)` ALMs · `87` DSP · `1,799` M20K | **PASSED** | [**Receipts**](https://github.com/aHappend/anvil-q/tree/main/chips/anvil-q1-ht/evidence) |
| [**`BELLOWS-L1`**](https://github.com/aHappend/bellows-l/tree/main/chips/bellows-l1) | [`bellows-l`](https://github.com/aHappend/bellows-l) | Streaming LZ4 block decompressor · 64 KiB circular history SRAM, overlap RLE copy FSM & DDR4 burst DMA | **`133.71 MHz`** (`+2.521 ns`) | `43,213 (10 %)` ALMs · `1` DSP · `235` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-l1/REPORT.pdf) |
| [**`BELLOWS-L2`**](https://github.com/aHappend/bellows-l/tree/main/chips/bellows-l2) | [`bellows-l`](https://github.com/aHappend/bellows-l) | Full-duplex LZ4 hardware compressor + decompressor · On-chip hash-table match finder, literal buffer & token emitter | **`112.70 MHz`** (`+1.127 ns`) | `46,320 (11 %)` ALMs · `1` DSP · `345` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-l2/REPORT.pdf) |
| [**`BELLOWS-K1`**](https://github.com/aHappend/bellows-l/tree/main/chips/bellows-k1) | [`bellows-l`](https://github.com/aHappend/bellows-l) | LLM KV-Cache inline BF16/FP16 exponent-bitplane lossless compressor & decompressor · Group-shared exponent packing & 512-bit DDR4 DMA | **`121.07 MHz`** (`+1.740 ns`) | `50,675 (12 %)` ALMs · `1` DSP · `243` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-k1/REPORT.pdf) |
| [**`BILLET-F1`**](https://github.com/aHappend/billet-f/tree/main/chips/billet-f1) | [`billet-f`](https://github.com/aHappend/billet-f) | Programmable fixed-point multi-tap FIR filter · Dual-bank coefficient SRAM, rounding/saturation MAC & DDR4 stream bridge | **`116.85 MHz`** (`+1.442 ns`) | `42,341 (10 %)` ALMs · `2` DSP · `203` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/billet-f/blob/main/chips/billet-f1/REPORT.pdf) |
| [**`BILLET-R1`**](https://github.com/aHappend/billet-f/tree/main/chips/billet-r1) | [`billet-f`](https://github.com/aHappend/billet-f) | Hardware RaBitQ quantized vector inner-product & Top-K RAG retrieval DSP engine · Popcount bitplane dot-product & distance scorer | **`121.65 MHz`** (`+1.780 ns`) | `47,659 (11 %)` ALMs · `4` DSP · `212` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/billet-f/blob/main/chips/billet-r1/REPORT.pdf) |
| [**`BILLET-T1`**](https://github.com/aHappend/billet-t/tree/main/chips/billet-t1) | [`billet-t`](https://github.com/aHappend/billet-t) | 256-point fixed-point Radix-2 complex FFT · Ping-pong frame SRAM, bit-reversal addressing & twiddle butterfly pipeline | **`132.96 MHz`** (`+2.479 ns`) | `42,670 (10 %)` ALMs · `3` DSP · `189` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/billet-t/blob/main/chips/billet-t1/REPORT.pdf) |
| [**`CRUCIBLE-G1`**](https://github.com/aHappend/crucible-g/tree/main/chips/crucible-g1) | [`crucible-g`](https://github.com/aHappend/crucible-g) | Fixed-point 3D geometry + triangle rasterizer · 4-lane dot4 transform, clipper, divider projection & tile framebuffer DMA | **`119.56 MHz`** (`+1.636 ns`) | `48,091 (11 %)` ALMs · `21` DSP · `183` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/crucible-g/blob/main/chips/crucible-g1/REPORT.pdf) |
| [**`CRUCIBLE-G2`**](https://github.com/aHappend/crucible-g/tree/main/chips/crucible-g2) | [`crucible-g`](https://github.com/aHappend/crucible-g) | Tile-based deferred programmable 4-lane SIMT Mini-GPU · Z-buffer occlusion culling, programmable shader core & burst framebuffer DMA | **`102.67 MHz`** (`+0.260 ns`) | `127,660 (30 %)` ALMs · `42` DSP · `422` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/crucible-g/blob/main/chips/crucible-g2/REPORT.pdf) |
| [**`FURNACE-X1`**](https://github.com/aHappend/furnace-x/tree/main/chips/furnace-x1) | [`furnace-x`](https://github.com/aHappend/furnace-x) | Wide-beat streaming CRC-32C & DMA offload · Parallel linear beat/tail CRC pipelines, packet accumulator & DDR4 mailbox | **`126.37 MHz`** (`+2.087 ns`) | `53,787 (13 %)` ALMs · `1` DSP · `174` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/furnace-x/blob/main/chips/furnace-x1/REPORT.pdf) |
| [**`FURNACE-X3`**](https://github.com/aHappend/furnace-x/tree/main/chips/furnace-x3) | [`furnace-x`](https://github.com/aHappend/furnace-x) | Multi-engine heterogeneous streaming offload SoC · Chained descriptor scheduler, inline transform/integrity pipeline & DDR4 burst fabric | **`105.22 MHz`** (`+0.496 ns`) | `63,109 (15 %)` ALMs · `1` DSP · `240` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/furnace-x/blob/main/chips/furnace-x3/REPORT.pdf) |
| [**`HAMMER-V1`**](https://github.com/aHappend/hammer-v/tree/main/chips/hammer-v1) | [`hammer-v`](https://github.com/aHappend/hammer-v) | 5-stage pipelined RV32IM processor · Dynamic branch predictor, full hazard forwarding, hardware mul/div & AXI-Lite/DDR4 DMA | **`103.63 MHz`** (`+0.350 ns`) | `48,580 (11 %)` ALMs · `1` DSP · `267` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v1/REPORT.pdf) |
| [**`HAMMER-V2`**](https://github.com/aHappend/hammer-v/tree/main/chips/hammer-v2) | [`hammer-v`](https://github.com/aHappend/hammer-v) | RV32IMA + M-mode CSR/Trap processor · Split I-Cache & D-Cache, atomic LR/SC/AMO unit, CLINT timer & DDR4 burst bridge | **`106.95 MHz`** (`+0.650 ns`) | `56,831 (13 %)` ALMs · `1` DSP · `248` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v2/REPORT.pdf) |
| [**`HAMMER-V4`**](https://github.com/aHappend/hammer-v/tree/main/chips/hammer-v4) | [`hammer-v`](https://github.com/aHappend/hammer-v) | Privileged superscalar/out-of-order-ready RISC-V system processor · Multi-issue execution, coherent cache hierarchy & DDR4 DMA subsystem | **`106.51 MHz`** (`+0.611 ns`) | `59,166 (14 %)` ALMs · `1` DSP · `295` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v4/REPORT.pdf) |
| [**`RIVET-A1`**](https://github.com/aHappend/rivet-a/tree/main/chips/rivet-a1) | [`rivet-a`](https://github.com/aHappend/rivet-a) | Streaming AES-128-GCM authenticated cipher · Key-schedule expansion, CTR keystream engine, GF(2^128) GHASH & DDR4 DMA | **`131.25 MHz`** (`+2.381 ns`) | `45,502 (11 %)` ALMs · `1` DSP · `174` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/rivet-a/blob/main/chips/rivet-a1/REPORT.pdf) |
| [**`RIVET-A2`**](https://github.com/aHappend/rivet-a/tree/main/chips/rivet-a2) | [`rivet-a`](https://github.com/aHappend/rivet-a) | Inline compress-then-encrypt storage security pipeline · Chained LZ4 lossless compression + AES-128-GCM authenticated encryption engine | **`103.20 MHz`** (`+0.310 ns`) | `56,144 (13 %)` ALMs · `4` DSP · `690` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/rivet-a/blob/main/chips/rivet-a2/REPORT.pdf) |
| [**`RIVET-H1`**](https://github.com/aHappend/rivet-h/tree/main/chips/rivet-h1) | [`rivet-h`](https://github.com/aHappend/rivet-h) | Streaming FIPS 180-4 SHA-256 digest engine · Hardware bit/length padder, 64-round message scheduler & CDC DDR4 bridge | **`126.57 MHz`** (`+2.099 ns`) | `43,229 (10 %)` ALMs · `1` DSP · `174` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/rivet-h/blob/main/chips/rivet-h1/REPORT.pdf) |
| [**`RIVET-H2`**](https://github.com/aHappend/rivet-h/tree/main/chips/rivet-h2) | [`rivet-h`](https://github.com/aHappend/rivet-h) | Streaming RFC 2104 HMAC-SHA-256 & multi-context message authenticator · Inner/outer key pad pipeline, context save/restore & DDR4 DMA | **`121.36 MHz`** (`+1.760 ns`) | `46,520 (11 %)` ALMs · `1` DSP · `199` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/rivet-h/blob/main/chips/rivet-h2/REPORT.pdf) |
| [**`SWAGE-S1`**](https://github.com/aHappend/swage-s/tree/main/chips/swage-s1) | [`swage-s`](https://github.com/aHappend/swage-s) | Streaming 2D bilinear image scaler · Q8.8 sub-pixel phase generator, dual-row SRAM line buffer, DSP interpolator & DDR4 DMA | **`126.09 MHz`** (`+2.069 ns`) | `45,375 (11 %)` ALMs · `8` DSP · `211` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/swage-s/blob/main/chips/swage-s1/REPORT.pdf) |

**Family repositories:** <a href="https://github.com/aHappend/anvil-q">Anvil-Q (LLM)</a> · <a href="https://github.com/aHappend/bellows-l">Bellows-L</a> · <a href="https://github.com/aHappend/billet-f">Billet-F</a> · <a href="https://github.com/aHappend/billet-t">Billet-T</a> · <a href="https://github.com/aHappend/crucible-g">Crucible-G</a> · <a href="https://github.com/aHappend/furnace-x">Furnace-X</a> · <a href="https://github.com/aHappend/hammer-v">Hammer-V</a> · <a href="https://github.com/aHappend/rivet-a">Rivet-A</a> · <a href="https://github.com/aHappend/rivet-h">Rivet-H</a> · <a href="https://github.com/aHappend/swage-s">Swage-S</a> · <a href="https://github.com/aHappend/sable">SABLE</a>

**Other family repositories (archived sources; no chip listed):** <a href="https://github.com/aHappend/anvil-e">Anvil-E (Embed)</a> · <a href="https://github.com/aHappend/anvil-en">Anvil-EN (Gemma)</a> · <a href="https://github.com/aHappend/anvil-d">Anvil-D (MLA/MoE)</a> · <a href="https://github.com/aHappend/anvil-qn">Anvil-QN (Qwen3)</a> · <a href="https://github.com/aHappend/bellows-n">Bellows-N</a>

## 4. RTL IP

| IP core | Highlights | Verification |
| :--- | :--- | :--- |
| [**Ready/valid FIFO**](projects/ready-valid-fifo/) | Parameterized depth buffering, backpressure & simultaneous enqueue/dequeue | 13 configs · 39 seeded runs · 82,645 cycles |
| [**Multi-channel DMA**](projects/multichannel-dma/) | Queued descriptors, round-robin arbitration & buffered 32-bit transfers | 7 RTL modules · 9 configs · Yosys clean |
| [**Packet router**](projects/packet-router/) | Store-and-forward queues, programmable routing table & whole-packet arbitration | 17 configs · 51 seeded runs · 110,088 cycles |
| [**Memory fabric arbiter**](projects/memory-arbiter/) | Multi-client bank arbitration, reserved response slots & ordered retirement | 27 seeded runs · 6,624 transactions |
| [**Fixed-point stream processor**](projects/stream-processor/) | Interleaved 3-tap DSP pipeline, saturation/wrap modes & backpressure | 27 seeded runs · 56,945 cycles |
| [**Credit-aware deficit scheduler**](projects/credit-scheduler/) | Byte-cost DRR scheduling, outstanding credit flow control & live reconfiguration | 15 seeded runs · 145,884 cycles |
| [**Tagged completion reorder**](projects/tagged-completion-reorder/) | Generation-tagged issue, out-of-order completion & in-order retirement | 5 RTL modules · 15 seeded runs |
| [**Banked ECC scratchpad**](projects/banked-ecc-scratchpad/) | Multi-bank SRAM controller with SECDED ECC syndrome generation & correction | Directed + randomized fault injection |
| [**Streaming LZ4 block decoder**](projects/streaming-lz4-block-decoder/) | Standalone vendor-neutral LZ4 literal/match history replay datapath | Multi-corpus bit-exact golden parity |
| [**Streaming bilinear image scaler**](projects/streaming-bilinear-image-scaler/) | Standalone Q8.8 fixed-point 2D image resizer with line buffers | Multi-resolution golden parity |
| [**SABLE reliable link engine**](https://github.com/aHappend/sable) | Multi-stream CRC-32C framing, sliding send window & out-of-order RX reassembly | 10 fault-injection suites · 979 lines SV |
| [**64-Point pipelined FFT**](https://github.com/aHappend/64-point-fft-hardware) | Standalone 64-point fixed-point FFT hardware implementation & testbench | Bit-exact spectral verification |

---
<p align="center"><sub>Author: <strong>Sufeng Guo</strong> · <a href="https://github.com/aHappend/vulcan-showcase">Vulcan Silicon Showcase</a> · <a href="LICENSE">MIT License</a></sub></p>
