# Qwen3-0.6B Chatting Live on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md) · [Gemma-4-E4B demo](../gemma4-e4b-board-chat/) · [Qwen3-4B drafter demo](../speculative-drafter-board/)

A **Qwen3-0.6B** decoder accelerator, produced by **Vulcan** from a written intent, answering questions live on a physical **Intel Arria 10 GX** FPGA board. The full model runs on the FPGA: all 28 transformer layers and the output head, with 4-bit weights streamed from the board's DDR4. The host tokenizes the text, looks up each token's embedding row and prints the reply.

## Setup

| Item | Value |
|---|---|
| Model | Qwen3-0.6B, all 28 layers, full 151,936-token vocabulary, nothing reduced |
| Weights | W4G128 (4-bit weights in groups of 128, one fp16 scale and 4-bit zero point per group), 310 MB streamed per token |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG`, 2 × DDR4 (34.13 GB/s memory bound) |
| Compute clock | 200 MHz |
| Decoding | Greedy, the model's chat template with thinking disabled; context designed for up to 1,024 tokens, verified on the board up to 1,004 |
| Demo | 10 questions, each in its own fresh conversation; a reply ends at the end-of-turn token or at 400 tokens |
| Demo date | 2026-12-13 |

## Board verification

Results of the full verification suite, run on the board:

- **Bit-exact:** 33 prompts and 3 multi-turn conversations (15 turns), at contexts up to 1,004. Every generated token and its fp32 logit matched the W4G128 reference bit for bit, in each of three repeated runs (4,255 tokens per run; 8,510 of 8,510 checks passed).
- **Decode speed (device rate¹):** **89.9 / 80.7 / 72.3 / 62.1 tok/s** at context 32 / 256 / 512 / 900; prefill 100.8 tok/s on a 608-token prompt.
- **Memory bandwidth:** 28.98 GB/s, **84.9 %** of the board's 34.13 GB/s memory bound.
- **Stability:** 12,765 tokens generated token-exact in one continuous run on the board, with no reprogramming, reset or resume in between.
- **Chat program:** a 7-turn conversation, with its input fed from a script, carried its full history up to context 1,004 of 1,024, token-exact. The program reported the context limit when the next turn would not fit.

## Demo runs: every token matched the software reference

In these demo runs, every token of every answer matched the software reference: **10/10 questions, 1,753 tokens**.

The software reference is a W4G128 greedy decode of the same quantized weights, using the model's chat template and the same conversation history the board was fed. This is hardware work: the hardware's job is to compute exactly what the quantized model computes. An answer that matches the reference token for token is a correct hardware result, whatever the 0.6B model chose to say. Each conversation also opened with the chat program's built-in self-check against the reference, which passed all ten times.

For context on quantization: 4-bit weights can change the wording of an answer compared with the unquantized fp32 model. The board is held to the quantized model it actually runs.

During these runs the board decoded at **74.6–90.7 tok/s** (device rate¹).

| # | Question | Board tokens² | Matches reference | Closest top-2 logit gap³ |
|---:|---|---:|:---:|---:|
| 1 | Climate vs. weather for a 10-year-old | 129 | ✓ | 0.0362 |
| 2 | Translate a sentence into natural French | 15 | ✓ | 0.3417 |
| 3 | Cat, dog and mouse: size reasoning | 139 | ✓ | 0.0095 |
| 4 | Four-line poem about sunrise by the sea | 36 | ✓ | 0.1651 |
| 5 | Three pros and three cons of AI for studying | 321 | ✓ | 0.0060 |
| 6 | Book-price word problem with a 10 % discount | 231 | ✓ | 0.0088 |
| 7 | Rewrite a sentence in a formal style | 9 | ✓ | 0.0104 |
| 8 | Five endangered animals and where they live | 400 | ✓ | 0.0140 |
| 9 | Conflicting instructions from two people | 400 | ✓ | 0.0017 |
| 10 | A common misunderstanding about AI | 73 | ✓ | 0.0391 |
| | **Total** | **1,753** | **10/10** | |

The smallest gap, 0.0017 in question 9, marks a step where the model's two best candidates were almost tied. The board still chose exactly the reference's token.

## Selected examples

Five of the ten answers, selected for readability. Each is printed exactly as the board generated it.

### 1. Explain the difference between climate and weather in simple English for a 10-year-old kid.

```text
Sure! Here's a simple explanation for a 10-year-old kid:

**Climate** is how the weather and temperature are in a place. For example, if it's a place like New York, the climate is how hot, cold, and how much rain it rains. It's about the long-term weather.

**Weather** is how the weather is in a place at a time. For example, if it's a place like New York, the weather could be sunny, rainy, or cloudy. It's about the short-term weather.

So, climate is about the long-term, and weather is about the short-term.
```

### 2. Translate this sentence into natural French: "The best way to predict the future is to create it."

```text
La meilleure façon de prévoir le futur est de le créer.
```

### 3. If a cat is bigger than a mouse, and a dog is bigger than a cat, is a mouse smaller than a dog? Why?

```text
If we assume:

1. A cat is bigger than a mouse → (Cat > Mouse)
2. A dog is bigger than a cat → (Dog > Cat)

Then, logically, we can deduce:

**From 1 and 2:**
- Dog > Cat > Mouse → So Dog > Mouse

Therefore, **a dog is bigger than a mouse**.

**Why?**  
Because if a cat is bigger than a mouse, and a dog is bigger than a cat, then the dog is bigger than the cat, and since the cat is bigger than the mouse, the dog is bigger than the mouse. This is a classic example of a chain of inequalities.
```

### 4. Write a short 4-line poem about sunrise by the sea.

```text
The sun rises on the sea's edge,  
A golden wave, a soft embrace.  
The sky paints the horizon in gold,  
A sunrise, a peaceful time.
```

### 6. Solve this word problem: If one book costs $7, how much do 9 books cost, with a 10% discount?

```text
Let's solve this step by step:

### Given:
- One book costs $7.
- We want to find the cost of **9 books** with a **10% discount**.

### Step 1: Find the cost of 1 book.
- $1 \text{ book} = \$7$.

### Step 2: Find the cost of 9 books.
- $9 \text{ books} = 9 \times \$7 = \$63$.

### Step 3: Apply a 10% discount.
- A 10% discount means we're **10% off** the total cost.
- So, we calculate:
  $$
  \text{Discounted cost} = \text{Total cost} \times (1 - \frac{10}{100}) = 63 \times 0.9
  $$

### Step 4: Compute the final cost.
- $63 \times 0.9 = \$56.70$

### Final Answer:
$$
\boxed{\$56.70}
$$
```

---

¹ **Device rate:** tokens per second measured by the design's own cycle counter at the 200 MHz compute clock. The chat rate observed on the host is lower, about 6.7 tok/s in these runs, because the lab's host link to the board makes a round trip for every register access. That is a property of the lab setup, not of the design.

² Generated tokens compared with the reference, including the end-of-turn token. Questions 8 and 9 reached the 400-token reply cap.

³ The smallest gap between the highest and the second-highest logit at any step of that answer's reference decode.

**Development-phase build:** operators also intervened in Vulcan's runs during development; these interventions are recorded. The results on this page are board measurements of the delivered design.
