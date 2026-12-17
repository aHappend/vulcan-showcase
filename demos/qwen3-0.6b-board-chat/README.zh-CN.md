# Qwen3-0.6B 在 FPGA 板上实时对话

[English](README.md) · [返回展示主页](../../README.zh-CN.md) · [Gemma-4-E4B 演示](../gemma4-e4b-board-chat/README.zh-CN.md) · [Qwen3-4B 草稿模型演示](../speculative-drafter-board/README.zh-CN.md)

这是由 **Vulcan** 根据一份书面意图生成的 **Qwen3-0.6B** 解码加速器，正在一块真实的 **Intel Arria 10 GX** FPGA 板卡上实时回答问题。整个模型都跑在 FPGA 上：全部 28 层 Transformer 加上输出头，4 位权重从板载 DDR4 流式读入。主机只做三件事：分词、查出每个 token 的嵌入向量、打印回复。

## 配置

| 项目 | 内容 |
|---|---|
| 模型 | Qwen3-0.6B，全部 28 层，完整的 151,936 词表，没有任何裁剪 |
| 权重 | W4G128（4 位权重，每 128 个一组，每组配一个 fp16 缩放因子和一个 4 位零点），每生成一个 token 读取 310 MB |
| 板卡 | Intel Arria 10 GX `10AX115N3F40E2SG`，2 × DDR4（内存带宽上限 34.13 GB/s） |
| 计算时钟 | 200 MHz |
| 解码方式 | 贪心解码，使用模型自带的聊天模板并关闭“思考”模式；上下文设计上限 1,024 个 token，板上验证到 1,004 |
| 演示方式 | 10 个问题，每题单独开一段新对话；回复遇到轮次结束符或满 400 个 token 即停止 |
| 演示日期 | 2026-12-13 |

## 上板验证

以下是完整验证套件在板上的运行结果：

- **逐位一致：** 33 条提示词加 3 段多轮对话（共 15 轮），上下文最长到 1,004。三次重复运行中，每个生成的 token 及其 fp32 logit 都与 W4G128 参考结果逐位相同（每次运行 4,255 个 token；8,510 项检查全部通过）。
- **解码速度（器件速率¹）：** 上下文为 32 / 256 / 512 / 900 时分别达到 **89.9 / 80.7 / 72.3 / 62.1 tok/s**；608 个 token 的提示词，预填充速度为 100.8 tok/s。
- **内存带宽：** 实测 28.98 GB/s，达到板卡 34.13 GB/s 上限的 **84.9%**。
- **稳定性：** 在一次不间断的上板运行中连续生成 12,765 个 token，中途没有重新烧写、复位或断点续跑，全部逐 token 正确。
- **对话程序：** 一段 7 轮对话（输入来自脚本）带着完整历史，一直进行到 1,024 上下文中的第 1,004 个位置，全程逐 token 正确。下一轮放不下时，程序给出了上下文上限提示。

## 演示运行：每个 token 都与软件参考一致

在这几次演示运行中，每个回答的每一个 token 都与软件参考一致：**10 个问题全部吻合，共 1,753 个 token**。

软件参考是用同一份量化权重做的 W4G128 贪心解码，使用模型的聊天模板，输入的对话历史也与板卡收到的完全相同。这是一项硬件工作：硬件的职责，就是把量化模型应当算出的结果原样算出来。只要回答与参考逐 token 一致，它就是正确的硬件结果，不论这个 0.6B 模型说了什么。此外，每段对话开始前，对话程序都会先对照参考做一次内置自检，十次全部通过。

关于量化的背景：与未量化的 fp32 模型相比，4 位权重可能会改变回答的措辞。板卡对标的，是它实际运行的那个量化模型。

演示期间，板卡的解码速度为 **74.6–90.7 tok/s**（器件速率¹）。

| # | 问题 | 板上 token 数² | 与参考一致 | 最小 top-2 logit 差³ |
|---:|---|---:|:---:|---:|
| 1 | 给 10 岁孩子讲清气候与天气的区别 | 129 | ✓ | 0.0362 |
| 2 | 把一句话译成地道的法语 | 15 | ✓ | 0.3417 |
| 3 | 猫、狗、老鼠谁大谁小的推理 | 139 | ✓ | 0.0095 |
| 4 | 写一首海边日出的四行短诗 | 36 | ✓ | 0.1651 |
| 5 | 用 AI 学习的三个优点和三个缺点 | 321 | ✓ | 0.0060 |
| 6 | 买书打九折的应用题 | 231 | ✓ | 0.0088 |
| 7 | 把一句话改写得更正式 | 9 | ✓ | 0.0104 |
| 8 | 五种濒危动物及其主要栖息地 | 400 | ✓ | 0.0140 |
| 9 | 同时收到两个人相互矛盾的指示怎么办 | 400 | ✓ | 0.0017 |
| 10 | 关于人工智能的一个常见误解 | 73 | ✓ | 0.0391 |
| | **合计** | **1,753** | **10/10** | |

最小的差值 0.0017 出现在第 9 题：在那一步，模型排名前两位的候选几乎打平，而板卡选出的仍然恰好是参考结果中的那个 token。

## 精选示例

从十个回答中挑出五个可读性较好的，均按板卡生成的原文照录。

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

¹ **器件速率：** 由设计自带的周期计数器在 200 MHz 计算时钟下测得的每秒 token 数。主机端看到的对话速度要低一些，这几次运行约为 6.7 tok/s，因为实验室里主机与板卡之间的链路每访问一次寄存器都要往返一趟。这是实验环境的特点，与设计本身无关。

² 与参考逐一比对的生成 token 数，包含轮次结束符。第 8、9 题达到了 400 个 token 的回复上限。

³ 该回答的参考解码中，各步最高 logit 与次高 logit 之差的最小值。

**开发期构建：** 开发过程中，操作人员也对 Vulcan 的运行进行过干预，这些干预均有记录。本页结果是交付设计的上板实测。
