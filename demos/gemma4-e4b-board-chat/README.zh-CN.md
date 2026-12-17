# Gemma-4-E4B 在 FPGA 板上实时对话

[English](README.md) · [返回展示主页](../../README.zh-CN.md) · [Qwen3-0.6B 演示](../qwen3-0.6b-board-chat/README.zh-CN.md) · [Qwen3-4B 草稿模型演示](../speculative-drafter-board/README.zh-CN.md)

这是由 **Vulcan** 根据一份书面意图生成的 **Gemma-4-E4B** 解码加速器，正在一块真实的 **Intel Arria 10 GX** FPGA 板卡上实时回答问题。完整的文本解码器都跑在 FPGA 上：全部 42 层（含逐层嵌入、滑动窗口与全局注意力，以及最后 18 层的 K/V 共享）加上输出头，4 位权重从板载 DDR4 流式读入。主机负责分词，并从两张嵌入表（以全精度保存在主机上）中查出每个 token 对应的行、上传到板卡；其余计算，包括缩放在内，全部由板卡完成。

## 配置

| 项目 | 内容 |
|---|---|
| 模型 | Gemma-4-E4B 指令微调版的文本解码器：全部 42 层，完整的 262,144 词表，没有任何裁剪 |
| 权重 | W4G128（4 位权重，每 128 个一组，每组配一个 fp16 缩放因子和一个 4 位零点），覆盖所有解码器线性层、逐层投影和输出头；每生成一个 token 读取 2.41 GB |
| 板卡 | Intel Arria 10 GX `10AX115N3F40E2SG`，2 × DDR4（内存带宽上限 34.13 GB/s） |
| 计算时钟 | 200 MHz |
| 解码方式 | 贪心解码，使用模型自带的聊天模板并关闭“思考”模式；上下文设计上限 4,096 个 token，板上验证到 4,024；支持 4 个对话槽位 |
| 演示方式 | 10 个问题，每题单独开一段新对话；回复遇到轮次结束符或满 400 个 token 即停止 |
| 演示日期 | 2026-12-13 |

## 上板验证

以下是完整验证套件在板上的运行结果：

- **逐位一致：** 39 条提示词（最长 3,901 个 token）加 4 段多轮对话（共 20 轮）；单条提示词的上下文最长到 4,024，多轮对话最长到 1,988。三次重复运行中，每个生成的 token 及其 fp32 logit 都与 W4G128 参考结果逐位相同（每次运行 5,603 个 token；11,206 项检查全部通过）。
- **解码速度（器件速率¹）：** 上下文为 32 / 512 / 1,024 / 2,048 / 4,000 时分别达到 **11.59 / 11.08 / 10.94 / 10.67 / 10.18 tok/s**；3,901 个 token 的提示词，预填充速度为 21.1 tok/s。
- **内存带宽：** 实测 28.68 GB/s，达到板卡 34.13 GB/s 上限的 **84.0%**。
- **稳定性：** 在一次不间断的上板运行中连续生成 11,206 个 token，中途没有重新烧写、复位或断点续跑，全部逐 token 正确。
- **对话程序：** 一段 25 轮对话（输入来自脚本）带着完整历史，一直进行到 4,096 上下文中的第 4,067 个位置；下一轮放不下时，程序给出了上下文上限提示。其中 745 个 token 可以与参考比对，745 个全部一致；这段对话的其余部分没有可比对的参考。

## 演示运行：每个 token 都与软件参考一致

在这几次演示运行中，每个回答的每一个 token 都与软件参考一致：**10 个问题全部吻合，共 2,670 个 token**。

软件参考是用同一份量化权重做的 W4G128 贪心解码，使用模型的聊天模板，输入的对话历史也与板卡收到的完全相同。这是一项硬件工作：硬件的职责，就是把量化模型应当算出的结果原样算出来。只要回答与参考逐 token 一致，它就是正确的硬件结果，不论模型说了什么。

关于量化的背景：与未量化的 fp32 模型相比，4 位权重可能会改变回答的措辞。板卡对标的，是它实际运行的那个量化模型。

演示期间，板卡的解码速度为 **11.38–11.58 tok/s**（器件速率¹）。

| # | 问题 | 板上 token 数² | 与参考一致 | 最小 top-2 logit 差³ |
|---:|---|---:|:---:|---:|
| 1 | 给 10 岁孩子讲清气候与天气的区别 | 400 | ✓ | 0.0214 |
| 2 | 把一句话译成地道的法语 | 317 | ✓ | 0.0484 |
| 3 | 猫、狗、老鼠谁大谁小的推理 | 151 | ✓ | 0.0624 |
| 4 | 写一首海边日出的四行短诗 | 34 | ✓ | 0.2153 |
| 5 | 用 AI 学习的三个优点和三个缺点 | 400 | ✓ | 0.0109 |
| 6 | 买书打九折的应用题 | 297 | ✓ | 0.0913 |
| 7 | 把一句话改写得更正式 | 228 | ✓ | 0.1164 |
| 8 | 五种濒危动物及其主要栖息地 | 150 | ✓ | 0.0189 |
| 9 | 同时收到两个人相互矛盾的指示怎么办 | 400 | ✓ | 0.0472 |
| 10 | 关于人工智能的一个常见误解 | 293 | ✓ | 0.0136 |
| | **合计** | **2,670** | **10/10** | |

最小的差值 0.0109 出现在第 5 题：在那一步，模型排名前两位的候选几乎打平，而板卡选出的仍然恰好是参考结果中的那个 token。

## 精选示例

从十个回答中挑出五个可读性较好的，均按板卡生成的原文照录。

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

¹ **器件速率：** 由设计自带的周期计数器在 200 MHz 计算时钟下测得的每秒 token 数。主机端看到的对话速度要低一些，这几次运行约为 4.3 tok/s，因为实验室里主机与板卡之间的链路每访问一次寄存器都要往返一趟。这是实验环境的特点，与设计本身无关。

² 与参考逐一比对的生成 token 数，包含轮次结束符。第 1、5、9 题达到了 400 个 token 的回复上限。

³ 该回答的参考解码中，各步最高 logit 与次高 logit 之差的最小值。

**开发期构建：** 开发过程中，操作人员也对 Vulcan 的运行进行过干预，这些干预均有记录。本页结果是交付设计的上板实测。
