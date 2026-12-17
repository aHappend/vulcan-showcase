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
- **2. Chip fleet:** 19 chips, built with Vulcan 3.0 and published in November 2026 (100 MHz timing target).
- **3. RTL IP:** 12 standalone RTL cores.

The LLM accelerators and the chip fleet use the same FPGA device, Intel Arria 10 GX `10AX115N3F40E2SG`.

## 1. LLMs on the board

The weights are 4-bit (W4G128) and stream from the board's DDR4. Board outputs are checked against a software reference of the same quantized model. Each demo page states which parts run on the FPGA and which on the host.

| Demo | Runs on the FPGA | Verified on the board | Device rate¹ |
| :--- | :--- | :--- | :--- |
| [Qwen3-0.6B board chat](demos/qwen3-0.6b-board-chat/) | Qwen3-0.6B decoder, all 28 layers | Bit-exact on the test suite up to context 1,004 (designed for 1,024). Demo: 10 questions, all 1,753 tokens matched. | 89.9 tok/s at context 32 (84.9 % of the DDR4 bandwidth bound) |
| [Gemma-4-E4B board chat](demos/gemma4-e4b-board-chat/) | Gemma-4-E4B text decoder, all 42 layers | Bit-exact on the test suite up to context 4,024 for single prompts and 1,988 in multi-turn conversations (designed for 4,096). Demo: 10 questions, all 2,670 tokens matched. | 11.6 tok/s at context 32 (84.0 % of the DDR4 bandwidth bound) |
| [Qwen3-4B speculative-decoding drafter](demos/speculative-drafter-board/) | Block drafter for Qwen3-4B, all 5 layers, 16-token blocks | All 1,447 recorded draft rounds replayed in each of 23 runs (33,281 rounds) at contexts 38 to 1,821; every output row bit-exact. Deliberately corrupted weight images were detected. | 11.58 draft rounds/s at context 38–45 |

¹ Measured by the design's own cycle counter at the 200 MHz compute clock. For the two chat demos, the chat rate seen by the lab host is lower; their pages give both.

**Development-phase build:** operators also intervened in Vulcan's runs during development; these interventions are recorded. The results in this section are board measurements of the delivered design.

## 2. Chip fleet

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

## 3. RTL IP

Ten cores are in [`projects/`](projects/); the other two link to their own repositories.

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
