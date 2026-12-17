# Qwen3-4B Speculative-Decoding Drafter on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md) · [Qwen3-0.6B demo](../qwen3-0.6b-board-chat/) · [Gemma-4-E4B demo](../gemma4-e4b-board-chat/)

A block-parallel **speculative-decoding drafter** for **Qwen3-4B**, produced by **Vulcan** from a written intent and running on a physical **Intel Arria 10 GX** FPGA board. In speculative decoding, a small drafter proposes tokens and the large target model checks them in one pass. This drafter proposes a whole block at a time: in each round the FPGA runs all 5 drafter layers over a 16-row block (the target's latest token plus 15 mask positions), attending over the drafter's K/V cache for the whole context, with 4-bit weights streamed from the board's DDR4, and returns 15 draft rows. The target's output head turns those rows into 15 draft tokens; the target model and the verification run on a GPU.

This page reports drafter correctness and round time; it makes no end-to-end speedup claim.

## Setup

| Item | Value |
|---|---|
| Model | Block drafter for Qwen3-4B: all 5 layers (Qwen3-style layers, non-causal within the block; hidden size 2,560, FFN 9,728, 32 query / 8 KV heads of dimension 128) and the final RMSNorm, nothing reduced |
| Round | 16 block rows in, 15 fp16 draft rows out; the drafter's K/V cache covers the whole context and is rolled back when the target rejects drafts |
| Weights | W4G128 (4-bit weights in groups of 128, one fp16 scale and 4-bit zero point per group) for all 35 linear layers; the 269 MB board image holds them with the final norm, the RoPE table and the mask token's embedding row |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG`, 2 × DDR4 (34.13 GB/s memory bound) |
| Compute clock | 200 MHz |
| On the GPU | Qwen3-4B (fp16, greedy, thinking disabled): its forward pass, the context rows built from its hidden states, the output head over the 15 draft rows, and the verification |
| Test | 53 sequences (38 prompts and multi-turn conversations, up to 128 new tokens each) decoded by Qwen3-4B with the drafter in the loop; all 1,447 draft rounds recorded and replayed on the board, at contexts of 38 to 1,821 positions |
| Board runs | 2026-12-13 (replay); negative controls repeated on 2026-12-14 |

## Board verification

Results of the board replay:

- **Bit-exact:** all 1,447 recorded draft rounds (53 sequences, contexts 38 to 1,821) ran on the board in recorded order, including every K/V rollback, in each of 23 repeated runs: 33,281 rounds in total. Every one of the 15 fp16 output rows of every round, read back from the board's DDR (2.56 GB in total), equalled the W4G128 reference bit for bit: 0 mismatches and 0 disagreements between runs.
- **Negative controls:** two deliberately corrupted weight images ran on the same board. One has the final-norm weights zeroed; the subtle one has one layer's gate-projection group scales multiplied by 1.125, an error chosen because it changes a drafted token. For each image the board's rows differed from the reference in 2 of 2 rounds, both times the controls were run.
- **Stability:** the 23 runs took one board session of 3,383 s, 3,313 s of it device-busy, with no error, hang or mismatch.
- **Round time (device rate¹):** **86.33 ms** per round at context 38–45 (**11.58 rounds/s**); 100.19 / 114.70 / 137.47 ms at context ~512 / ~1,024 / ~1,800 (9.98 / 8.72 / 7.27 rounds/s). Every round returns 15 draft rows.
- **Context cost:** each additional context position adds 5,727 cycles (28.6 µs) to a round (line fit over 32,062 rounds, r² 0.994).

## Proof by replay: every round matched the software reference

The board was proven by replay. Qwen3-4B ran on a GPU with the unquantized drafter in the loop, and every draft round was recorded: its start position, the anchor token, the context rows and the accepted length. The board then recomputed every recorded round, in order. The GPU and the board did not run together in this work.

The software reference computes each round with the same W4G128 weights and the same arithmetic as the design. This is hardware work: the hardware's job is to compute exactly what the quantized drafter computes. A board round whose rows equal the reference bit for bit is a correct hardware result.

## Quantization: no measurable acceptance loss

Acceptance is the number of tokens each verification pass of the target yields: the accepted drafts plus the target's own bonus token. To check what the 4-bit weights cost, the 35 W4G128 matrices were read back from the board image (bit-equal to the quantizer's output) and run in the same speculative-decoding loop on the same 53 sequences (greedy, up to 128 new tokens, thinking disabled). **These are offline closed-loop measurements on a GPU with the board's weights, made after the board run; they are not on-board measurements.**

Tokens per round²:

| Drafter weights in the loop | Rounds | All rounds | Context < 256 | 256–1,023 | 1,024–1,821 |
|---|---:|---:|---:|---:|---:|
| W4G128, read back from the board image | 1,450 | **3.2648** | 3.6375 | 2.7910 | 3.0342 |
| Unquantized (released bf16 weights, run in fp32) | 1,447 | **3.2744** | 3.6089 | 2.8388 | 3.0603 |

- **Difference: −0.0096 tokens per round (−0.29 %), 95 % CI [−0.052, +0.034]** (10,000-resample bootstrap over the 53 sequences). The interval includes zero: on this suite, 4-bit quantization costs no measurable acceptance.
- The context buckets move with the prompt mix more than with context. The suite was built to cover contexts and languages for the correctness replay, not as an acceptance benchmark: 78 % of its rounds are chat, facts, Chinese, long documents or story turns.
- **Output rows** (offline, on a CPU, after the board run): over all 21,705 rows of the 1,447 recorded rounds, the unquantized drafter's rows against the W4G128 reference rows, which the board reproduces bit for bit, have a cosine similarity of 0.9900 on average, 0.9659 at the 1st percentile and 0.9235 at the minimum. A control that runs the drafter's own code on the same 4-bit weights gives 0.999999.

---

¹ **Device rate:** round time measured by the design's own cycle counter at the 200 MHz compute clock, as the median over the replayed rounds in each context window: 38–45 (552 rounds), 486–538 (989), 973–1,058 (713) and 1,771–1,821 (391). Rounds per second = 1 / round time. Context, here and on the rest of this page, is the number of positions a round attends to, including its 16 block rows.

² Each round counts the accepted drafts plus the target's bonus token. The two loops choose their own round boundaries, so their round counts differ.

**Development-phase build:** operators also intervened in Vulcan's runs during development; these interventions are recorded. The results on this page are board measurements of the delivered design.
