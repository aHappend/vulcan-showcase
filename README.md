<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo-dark.svg">
    <img src="brand/logo.svg" width="440" alt="Vulcan">
  </picture>
  <h1>Vulcan Silicon Showcase</h1>
  <p><strong>Full-Shell FPGA Silicon Fleet (Intel Arria 10 GX PCIe Gen3x8 + DDR4 HIL) &amp; Reusable RTL IP Catalog</strong></p>
  <p>
    <img src="https://img.shields.io/badge/3.0_Silicon_Verified-11_Chips_Across_9_Families-0f766e?style=flat-square" alt="Verified">
    <img src="https://img.shields.io/badge/Target_FPGA-Intel_Arria_10_GX_(10AX115N3F40E2SG)-0f766e?style=flat-square" alt="FPGA">
    <img src="https://img.shields.io/badge/Full--Shell_STA-4--Corner_100_MHz%2B_Closed-1d4ed8?style=flat-square" alt="STA">
    <img src="https://img.shields.io/badge/Reusable_RTL_IPs-12_Standalone_Cores-334155?style=flat-square" alt="IPs">
    <img src="https://img.shields.io/badge/License-MIT-64748b?style=flat-square" alt="License">
  </p>
  <p>
    <a href="https://github.com/aHappend/vulcan-showcase"><strong>Vulcan Showcase</strong></a> · <a href="https://github.com/aHappend/bellows-l">Bellows-L (LZ4)</a> · <a href="https://github.com/aHappend/billet-t">Billet-T (FFT)</a> · <a href="https://github.com/aHappend/billet-f">Billet-F (FIR)</a> · <a href="https://github.com/aHappend/crucible-g">Crucible-G (3D)</a> · <a href="https://github.com/aHappend/furnace-x">Furnace-X (DMA/CRC)</a> · <a href="https://github.com/aHappend/hammer-v">Hammer-V (RISC-V)</a> · <a href="https://github.com/aHappend/rivet-a">Rivet-A (AES-GCM)</a> · <a href="https://github.com/aHappend/rivet-h">Rivet-H (SHA-256)</a> · <a href="https://github.com/aHappend/swage-s">Swage-S (ISP)</a> · <a href="https://github.com/aHappend/sable">SABLE</a> · <a href="README.zh-CN.md"><strong>简体中文</strong></a>
  </p>
</div>

---

**Vulcan Silicon Showcase** is the central public catalog for chip families and standalone RTL IP cores engineered with **Vulcan**. While the Vulcan engine itself remains private, every public chip directory below provides open synthesizable SystemVerilog RTL, self-checking verification harnesses, post-fit static timing receipts, physical FPGA board execution summaries, matched CPU/GPU benchmarks, and full engineering reports (`REPORT.pdf`).

## 1. Vulcan 3.0 Physical Silicon Fleet (`Intel Arria 10 GX` Full-Shell Signoff)

Every chip listed below completed **4-corner Quartus Prime 17.1 Post-Fit STA** inside the full PCIe Gen3x8 + DDR4-2133 platform shell (`10AX115N3F40E2SG`, all 95 active clocks closed), **physical board hardware-in-the-loop (`board_hil`)** bit-exact execution, and **matched `AMD EPYC 7662` CPU + `NVIDIA Tesla V100` GPU** benchmarking:

| Chip | Family Repo | Architecture & Datapath Scope | Core `Fmax` (`100 MHz` Target) | Whole-Shell Utilization | Board HIL | Report |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| [**`BELLOWS-L1`**](https://github.com/aHappend/bellows-l/tree/main/chips/bellows-l1) | [`bellows-l`](https://github.com/aHappend/bellows-l) | Streaming LZ4 block decompressor · 64 KiB circular history SRAM, overlap RLE copy FSM & DDR4 burst DMA | **`133.71 MHz`** (`+2.521 ns`) | `43,780 (10%)` ALMs · `1` DSP · `206` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-l1/REPORT.pdf) |
| [**`BELLOWS-L2`**](https://github.com/aHappend/bellows-l/tree/main/chips/bellows-l2) | [`bellows-l`](https://github.com/aHappend/bellows-l) | Full-duplex LZ4 hardware compressor + decompressor · On-chip hash-table match finder, literal buffer & token emitter | **`112.70 MHz`** (`+1.127 ns`) | `46,320 (11%)` ALMs · `1` DSP · `345` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-l2/REPORT.pdf) |
| [**`BILLET-F1`**](https://github.com/aHappend/billet-f/tree/main/chips/billet-f1) | [`billet-f`](https://github.com/aHappend/billet-f) | Programmable fixed-point multi-tap FIR filter · Dual-bank coefficient SRAM, rounding/saturation MAC & DDR4 stream bridge | **`116.85 MHz`** (`+1.442 ns`) | `42,833 (10%)` ALMs · `2` DSP · `174` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/billet-f/blob/main/chips/billet-f1/REPORT.pdf) |
| [**`BILLET-T1`**](https://github.com/aHappend/billet-t/tree/main/chips/billet-t1) | [`billet-t`](https://github.com/aHappend/billet-t) | 256-point fixed-point Radix-2 complex FFT · Ping-pong frame SRAM, bit-reversal addressing & twiddle butterfly pipeline | **`132.96 MHz`** (`+2.479 ns`) | `42,643 (10%)` ALMs · `3` DSP · `189` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/billet-t/blob/main/chips/billet-t1/REPORT.pdf) |
| [**`CRUCIBLE-G1`**](https://github.com/aHappend/crucible-g/tree/main/chips/crucible-g1) | [`crucible-g`](https://github.com/aHappend/crucible-g) | Fixed-point 3D geometry + triangle rasterizer · 4-lane dot4 transform, clipper, divider projection & tile framebuffer DMA | **`119.56 MHz`** (`+1.636 ns`) | `48,091 (11%)` ALMs · `21` DSP · `183` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/crucible-g/blob/main/chips/crucible-g1/REPORT.pdf) |
| [**`FURNACE-X1`**](https://github.com/aHappend/furnace-x/tree/main/chips/furnace-x1) | [`furnace-x`](https://github.com/aHappend/furnace-x) | Wide-beat streaming CRC-32C & DMA offload · Parallel linear beat/tail CRC pipelines, packet accumulator & DDR4 mailbox | **`126.37 MHz`** (`+2.087 ns`) | `53,787 (13%)` ALMs · `1` DSP · `174` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/furnace-x/blob/main/chips/furnace-x1/REPORT.pdf) |
| [**`HAMMER-V1`**](https://github.com/aHappend/hammer-v/tree/main/chips/hammer-v1) | [`hammer-v`](https://github.com/aHappend/hammer-v) | 5-stage pipelined RV32IM processor · Dynamic branch predictor, full hazard forwarding, hardware mul/div & AXI-Lite/DDR4 DMA | **`103.63 MHz`** (`+0.350 ns`) | `48,487 (11%)` ALMs · `1` DSP · `267` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v1/REPORT.pdf) |
| [**`HAMMER-V2`**](https://github.com/aHappend/hammer-v/tree/main/chips/hammer-v2) | [`hammer-v`](https://github.com/aHappend/hammer-v) | RV32IMA + M-mode CSR/Trap processor · Split I-Cache & D-Cache, atomic LR/SC/AMO unit, CLINT timer & Bedrock DDR4 bridge | **`106.95 MHz`** (`+0.650 ns`) | `56,831 (13%)` ALMs · `1` DSP · `248` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v2/REPORT.pdf) |
| [**`RIVET-A1`**](https://github.com/aHappend/rivet-a/tree/main/chips/rivet-a1) | [`rivet-a`](https://github.com/aHappend/rivet-a) | Streaming AES-128-GCM authenticated cipher · Key-schedule expansion, CTR keystream engine, GF(2^128) GHASH & DDR4 DMA | **`131.25 MHz`** (`+2.381 ns`) | `45,528 (11%)` ALMs · `1` DSP · `174` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/rivet-a/blob/main/chips/rivet-a1/REPORT.pdf) |
| [**`RIVET-H1`**](https://github.com/aHappend/rivet-h/tree/main/chips/rivet-h1) | [`rivet-h`](https://github.com/aHappend/rivet-h) | Streaming FIPS 180-4 SHA-256 digest engine · Hardware bit/length padder, 64-round message scheduler & CDC DDR4 bridge | **`126.57 MHz`** (`+2.099 ns`) | `43,229 (10%)` ALMs · `1` DSP · `174` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/rivet-h/blob/main/chips/rivet-h1/REPORT.pdf) |
| [**`SWAGE-S1`**](https://github.com/aHappend/swage-s/tree/main/chips/swage-s1) | [`swage-s`](https://github.com/aHappend/swage-s) | Streaming 2D bilinear image scaler · Q8.8 sub-pixel phase generator, dual-row SRAM line buffer, DSP interpolator & DDR4 DMA | **`135.65 MHz`** (`+2.628 ns`) | `43,714 (10%)` ALMs · `7` DSP · `207` M20K | **PASSED** | [**PDF**](https://github.com/aHappend/swage-s/blob/main/chips/swage-s1/REPORT.pdf) |

> **Active 3.0 Pipeline:** Generational expansions (`FURNACE-X3`, `HAMMER-V3..V5`, `RIVET-H2`) and the full-model **Anvil 3.0** AI/LLM accelerator line (`ANVIL-Q1`, `ANVIL-E1`, `ANVIL-DSPARK1`) are actively executing full-model Verilator / Quartus STA / physical HIL qualification and will be published upon physical-board signoff.

## 2. Reusable Foundational RTL IP Gallery (`projects/` & Standalone Cores)

Self-contained, vendor-neutral SystemVerilog building blocks with multi-seed verification and synthesis signoff:

| IP Core | Architectural Highlights | Verification Summary |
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
