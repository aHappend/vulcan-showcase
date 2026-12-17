# Gemma-4-E4B Chatting Live on an FPGA Board

[简体中文](README.zh-CN.md) · [Back to the showcase](../../README.md) · [Qwen3-0.6B demo](../qwen3-0.6b-board-chat/) · [Qwen3-4B drafter demo](../speculative-drafter-board/)

A **Gemma-4-E4B** decoder accelerator, produced by **Vulcan** from a written intent, answering questions live on a physical **Intel Arria 10 GX** FPGA board. The full text decoder runs on the FPGA: all 42 layers with per-layer embeddings, sliding-window and global attention, K/V sharing in the last 18 layers, and the output head, with 4-bit weights streamed from the board's DDR4. The host tokenizes the text, looks up each token's rows in the two embedding tables (kept on the host at full precision) and uploads them; the board does everything else, including the scaling.

## Setup

| Item | Value |
|---|---|
| Model | Gemma-4-E4B instruction-tuned, text decoder: all 42 layers, full 262,144-token vocabulary, nothing reduced |
| Weights | W4G128 (4-bit weights in groups of 128, one fp16 scale and 4-bit zero point per group) for every decoder linear layer, the per-layer projections and the output head; 2.41 GB streamed per token |
| Board | Intel Arria 10 GX `10AX115N3F40E2SG`, 2 × DDR4 (34.13 GB/s memory bound) |
| Compute clock | 200 MHz |
| Decoding | Greedy, the model's chat template with thinking disabled; context designed for up to 4,096 tokens, verified on the board up to 4,024; 4 conversation slots |
| Demo | 10 questions, each in its own fresh conversation; a reply ends at an end-of-turn token or at 400 tokens |
| Demo date | 2026-12-13 |

## Board verification

Results of the full verification suite, run on the board:

- **Bit-exact:** 39 prompts (the longest 3,901 tokens) and 4 multi-turn conversations (20 turns), at contexts up to 4,024 for single prompts and 1,988 in the conversations. Every generated token and its fp32 logit matched the W4G128 reference bit for bit, in each of three repeated runs (5,603 tokens per run; 11,206 of 11,206 checks passed).
- **Decode speed (device rate¹):** **11.59 / 11.08 / 10.94 / 10.67 / 10.18 tok/s** at context 32 / 512 / 1,024 / 2,048 / 4,000; prefill 21.1 tok/s on the 3,901-token prompt.
- **Memory bandwidth:** 28.68 GB/s, **84.0 %** of the board's 34.13 GB/s memory bound.
- **Stability:** 11,206 tokens generated token-exact in one continuous run on the board, with no reprogramming, reset or resume in between.
- **Chat program:** a 25-turn conversation, with its input fed from a script, carried its full history up to context 4,067 of 4,096 and reported the context limit when the next turn would not fit. 745 of its tokens could be compared with the reference, and all 745 matched; the rest of this conversation has no reference to compare against.

## Demo runs: every token matched the software reference

In these demo runs, every token of every answer matched the software reference: **10/10 questions, 2,670 tokens**.

The software reference is a W4G128 greedy decode of the same quantized weights, using the model's chat template and the same conversation history the board was fed. This is hardware work: the hardware's job is to compute exactly what the quantized model computes. An answer that matches the reference token for token is a correct hardware result, whatever the model chose to say.

For context on quantization: 4-bit weights can change the wording of an answer compared with the unquantized fp32 model. The board is held to the quantized model it actually runs.

During these runs the board decoded at **11.38–11.58 tok/s** (device rate¹).

| # | Question | Board tokens² | Matches reference | Closest top-2 logit gap³ |
|---:|---|---:|:---:|---:|
| 1 | Climate vs. weather for a 10-year-old | 400 | ✓ | 0.0214 |
| 2 | Translate a sentence into natural French | 317 | ✓ | 0.0484 |
| 3 | Cat, dog and mouse: size reasoning | 151 | ✓ | 0.0624 |
| 4 | Four-line poem about sunrise by the sea | 34 | ✓ | 0.2153 |
| 5 | Three pros and three cons of AI for studying | 400 | ✓ | 0.0109 |
| 6 | Book-price word problem with a 10 % discount | 297 | ✓ | 0.0913 |
| 7 | Rewrite a sentence in a formal style | 228 | ✓ | 0.1164 |
| 8 | Five endangered animals and where they live | 150 | ✓ | 0.0189 |
| 9 | Conflicting instructions from two people | 400 | ✓ | 0.0472 |
| 10 | A common misunderstanding about AI | 293 | ✓ | 0.0136 |
| | **Total** | **2,670** | **10/10** | |

The smallest gap, 0.0109 in question 5, marks a step where the model's two best candidates were almost tied. The board still chose exactly the reference's token.

## Selected examples

Five of the ten answers, selected for readability. Each is printed exactly as the board generated it.

### 2. Translate this sentence into natural French: "The best way to predict the future is to create it."

```text
Here are a few excellent, natural-sounding ways to translate "The best way to predict the future is to create it" into French, depending on the nuance you want:

**1. Most Direct and Common (Recommended for general use):**

> **Le meilleur moyen de prédire l'avenir, c'est de le créer.**

**2. More Elegant/Literary (Using a stronger verb structure):**

> **La meilleure façon de prédire l'avenir est de le créer.**
*(This is very close to the original structure and sounds quite formal/philosophical.)*

**3. More Proverbial/Idiomatic (Emphasizing the action):**

> **Pour prédire l'avenir, il faut le créer.**
*(This translates to: "To predict the future, one must create it," which carries a strong, established wisdom tone.)*

---

### Quick Breakdown:

* **"The best way"**: *Le meilleur moyen* or *La meilleure façon*
* **"to predict"**: *de prédire*
* **"the future"**: *l'avenir*
* **"is to create it"**: *c'est de le créer* (or *est de le créer*)

**Which one to use?**

* **For a speech, presentation, or a strong statement:** Use **Option 1** or **Option 2**.
* **For a short, punchy motto or saying:** Use **Option 3**.
```

### 3. If a cat is bigger than a mouse, and a dog is bigger than a cat, is a mouse smaller than a dog? Why?

```text
Yes, a mouse is smaller than a dog.

Here's the reasoning using the logic provided:

1. **Premise 1:** Cat > Mouse (A cat is bigger than a mouse)
2. **Premise 2:** Dog > Cat (A dog is bigger than a cat)

Since the dog is bigger than the cat, and the cat is already bigger than the mouse, the dog must be bigger than the mouse.

This is an example of the **Transitive Property** in mathematics and logic: If A is greater than B, and B is greater than C, then A is greater than C.

In this case: **Dog > Cat > Mouse** $\implies$ **Dog > Mouse**
```

### 4. Write a short 4-line poem about sunrise by the sea.

```text
The ocean sleeps in hues of gray,
A blush of rose begins to creep,
Where darkness yields to bright display,
And golden promises awake from sleep.
```

### 6. Solve this word problem: If one book costs $7, how much do 9 books cost, with a 10% discount?

```text
Here is the step-by-step solution:

**1. Calculate the total cost of 9 books before the discount:**
* Cost per book: $\$7$
* Number of books: $9$
* Total cost = $\$7 \times 9 = \$63$

**2. Calculate the discount amount:**
* The discount is $10\%$ of the total cost.
* Discount = $10\%$ of $\$63$
* Discount = $0.10 \times 63 = \$6.30$

**3. Apply the discount to find the final price:**
* Final cost = Total cost - Discount
* Final cost = $\$63 - \$6.30 = \$56.70$

---
**Alternative Method (Calculating the remaining percentage):**

If there is a $10\%$ discount, you are paying $100\% - 10\% = 90\%$ of the original price.

1. **Calculate the original total cost:**
   $\$7 \times 9 = \$63$
2. **Calculate the final price (90% of the original):**
   Final cost = $0.90 \times \$63 = \$56.70$

**Answer:** The 9 books cost **\$56.70** with the 10% discount.
```

### 10. Tell me one common misunderstanding about artificial intelligence.

```text
One of the most common and significant misunderstandings about artificial intelligence is the idea that **current AI possesses genuine consciousness, sentience, or true understanding.**

This is often fueled by science fiction and the incredible capabilities of modern AI.

**The Misconception:** People often see a large language model (like the one you are currently interacting with) generate a coherent, creative, and contextually relevant essay, and they assume the AI *knows* what it is saying, that it *feels* the emotion it is describing, or that it has a self-aware internal life.

**The Reality:** Current advanced AI, including large language models, is fundamentally a sophisticated **pattern-matching and prediction engine.**

* **It does not "understand" in the human sense.** When an LLM generates a poem about grief, it is not accessing a database of human sorrow and projecting it. It is calculating the statistically most probable sequence of words that should follow the prompt "a poem about grief" based on the vast corpus of human text it was trained on.
* **It simulates intelligence, it doesn't possess it.** It is an incredibly advanced form of mimicry. It operates on algorithms, massive datasets, and computational power, but it lacks subjective experience, biological drives, intentionality, or self-awareness—the things that define consciousness in humans.

In short: **People often mistake extremely sophisticated mimicry for genuine life.**
```

---

¹ **Device rate:** tokens per second measured by the design's own cycle counter at the 200 MHz compute clock. The chat rate observed on the host is lower, about 4.3 tok/s in these runs, because the lab's host link to the board makes a round trip for every register access. That is a property of the lab setup, not of the design.

² Generated tokens compared with the reference, including the end-of-turn token. Questions 1, 5 and 9 reached the 400-token reply cap.

³ The smallest gap between the highest and the second-highest logit at any step of that answer's reference decode.

**Development-phase build:** operators also intervened in Vulcan's runs during development; these interventions are recorded. The results on this page are board measurements of the delivered design.
