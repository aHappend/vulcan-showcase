# Qwen3-0.6B 在 FPGA 板上实时对话

[English](README.md) · [返回展示主页](../../README.zh-CN.md)

一个由 **Vulcan** 根据自然语言意图端到端生成的 **Qwen3-0.6B** 解码加速器，在一块真实的 **Intel Arria 10 GX** 板卡（PCIe Gen3x8 + 2 × DDR4）上实时回答问题。下面的每一个 token 都由 FPGA 生成；主机只负责分词、发送提示和打印回复。

## 配置

| 项目 | 数值 |
|---|---|
| 模型 | Qwen3-0.6B，全部 28 层，完整 151,936 词表 |
| 权重 | W4G128（4 位权重，每 128 个一组），每个 token 读取 310 MB |
| 板卡 | Intel Arria 10 GX `10AX115N3F40E2SG`，PCIe Gen3x8，2 × DDR4（峰值 34.13 GB/s） |
| 加速器时钟 | 200 MHz |
| 解码方式 | 贪心解码，聊天模板关闭"思考"模式，上下文 1,024 个 token |
| 演示日期 | 2026-12-11 |

## 交付加速器的板上验证结果

- **逐位一致：** 4,255 个生成 token 及其 fp32 logits，在三轮运行中与 W4G128 参考结果逐位一致（共 23,409 项观测）；两个故意改错的对照组均被检出。
- **解码速度（板上速度，按周期计数器）：** 上下文 32 / 256 / 512 / 900 时分别为 **89.9 / 80.7 / 72.3 / 62.1 tok/s**；预填充 100.8 tok/s。
- **内存带宽：** 实测 28.99 GB/s，达到板卡峰值 34.13 GB/s 的 **84.9%**。
- **稳定性：** 一次连续的上板会话中生成 12,765 个 token，全部逐位正确。

## 实时演示

十个问题，每题在同一个板上镜像里各开一段新对话（第 2 题例外，见说明）。两次演示会话中板卡共解码 **2,201 个 token，板上速度 68–91 tok/s**（由加速器的周期计数器测得，上下文越长越慢）。用户在屏幕上看到的速度要低得多，约 **6.6 tok/s**：本次演示的主机通过远程桥接程序逐个寄存器地驱动板卡，观察到的速度由这条主机链路决定，而不是加速器本身。首个 token 的等待时间为 2.6–5.6 秒，原因相同。回答按板卡生成的原样列出，模型的错误也保留。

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

> **说明：**与第 1 题在同一段对话中提问（第一次演示）；其余每题都是独立的新对话。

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

### 5. What are three pros and three cons of using AI for studying?

```text
**Pros of Using AI for Studying:**

1. **Personalized Learning Paths:** AI can tailor study plans to individual needs, helping users learn at their own pace and focus on specific subjects or skills.

2. **Access to Expertise:** AI can access a vast database of knowledge, including books, articles, and research, which can be used to enhance learning and problem-solving skills.

3. **Interactive Learning Tools:** AI can provide interactive learning tools, such as quizzes, practice exercises, and real-time feedback, which can improve learning outcomes and engagement.

**Cons of Using AI for Studying:**

1. **Over-reliance on AI:** Over-reliance on AI can lead to a lack of critical thinking and problem-solving skills, as students may not develop the ability to think independently or solve complex problems.

2. **Lack of Human Interaction:** AI may not provide the same level of personal interaction and support as human teachers or mentors, which can be a concern for some students.

3. **Potential for Misinformation:** AI systems may not always be accurate or reliable in providing information, which could lead to misinformation or incorrect information being shared with students.

4. **Job Market Displacement:** The rise of AI could lead to job displacement in certain fields, which may affect the job market and the future of certain professions.

5. **Data Privacy Concerns:** Using AI for studying may involve collecting and analyzing personal data, which could raise concerns about privacy and data security.

These pros and cons can be considered to help in making informed decisions about using AI for studying.
```

### 6. Solve this word problem: If one book costs $7, how much do 9 books cost, with a 10% discount?

```text
Let's solve this step by step:

- One book costs $7.
- We want to find the cost of **9 books** with a **10% discount**.

- $1 \text{ book} = \$7$.

- $9 \text{ books} = 9 \times \$7 = \$63$.

- A 10% discount means we're **10% off** the total cost.
- So, we calculate:
  $$
  \text{Discounted cost} = \text{Total cost} \times (1 - \frac{10}{100}) = 63 \times 0.9
  $$

- $63 \times 0.9 = \$56.70$

$$
\boxed{\$56.70}
$$
```

### 7. Rewrite this sentence in a more formal style: "I think this plan will work really well."

```text
I believe this plan will effectively work.
```

### 8. Name 5 endangered animals and where they mainly live.

```text
Here are five endangered animals and their main habitats:

1. **Gila Monkeys**  
   - **Main Habitat**: Central and South American lowland forests, particularly in countries like Brazil, Colombia, and Peru.  
   - **Why They're Endangered**: These monkeys are highly vulnerable due to habitat loss and human encroachment. They rely on dense canopy trees, which are destroyed as deforestation progresses.

2. **Green River Sharks**  
   - **Main Habitat**: The Green River in the United States, specifically in states like California, New York, and Florida.  
   - **Why They're Endangered**: These sharks are critically endangered due to overfishing and habitat destruction along the river. They inhabit a specific area where human activity disrupts the natural balance.

3. **Green Sea Turtles**  
   - **Main Habitat**: The Atlantic coast near the Gulf of Mexico, including the Florida Keys, New England, and the Gulf of Mexico.  
   - **Why They're Endangered**: These turtles face threats from climate change, habitat loss, and human disturbance. They are also facing a decline in sea levels, which affects their nesting sites.

4. **Bengal Tigers**  
   - **Main Habitat**: The Indian subcontinent, particularly in states like Assam, Punjab, and Haryana.  
   - **Why They're Endangered**: These tigers face habitat loss and poaching due to local communities exploiting their food. They are also facing threats from human encroachment and illegal hunting.

5. **Indian Monkeys**  
   - **Main Habitat**: The Indian subcontinent, specifically in states like Assam, Punjab, and Haryana.  
   - **Why They're Endangered**: These monkeys are critically endangered due to habitat loss, poaching, and deforestation. They are also facing threats from climate change and human encroachment.

These animals face significant threats from human activities and environmental changes, making it crucial to protect their habitats and implement conservation programs to ensure their survival.
```

> **说明：**事实错误：“Gila monkeys”“Green River sharks”并不存在，孟加拉虎的分布也写错了，这是 0.6B 小模型的典型表现。

### 9. What would you do if you got conflicting instructions from two different people at the same time?

```text
If I were to face conflicting instructions from two different people at the same time, I would need to approach this situation with a combination of flexibility, integrity, and a willingness to adapt. Here’s how I might handle it:

1. **Acknowledge the Conflict**: First, I would acknowledge the conflict. It’s important to recognize that conflicting instructions can happen in various situations, whether in a professional setting, a personal situation, or a personal life.

2. **Reflect on the Purpose**: I would reflect on the purpose behind the conflicting instructions. Is the goal to achieve something, or is it to follow a different path? This reflection helps me understand what the conflicting instructions might be aiming for, and how I can adjust my approach accordingly.

3. **Seek Common Ground**: I would look for areas where both instructions might be aligned. For example, if one instruction is about a specific task, the other might be about a different task, but both are important. I would aim to find a way to work on both tasks, even if they are at different times or in different contexts.

4. **Prioritize the Most Important Task**: If the conflicting instructions are from two different people, I would prioritize the task that is most important to me. This might mean that I would choose one instruction over the other, but I would also ensure that I am doing the other instruction as well, even if it means some time or effort being spent on it.

5. **Stay Open to Change**: I would remain open to change, even if it means adjusting my approach or methods. It’s important to adapt to new information or new instructions, even if it means making a decision or taking a different path.

6. **Maintain Integrity**: I would always maintain my integrity, which means I would not compromise my values or principles in the face of conflicting instructions.

7. **Act on the Best Option**: If I am to act on the best option, I would choose the instruction that aligns with my values and goals. This might mean that I would choose a different approach or method, but I would ensure that I am doing the best possible in the face of conflicting instructions.

In this way, I would be able to navigate the situation with flexibility, integrity, and a commitment to my own values and goals.
```

### 10. Tell me one common misunderstanding about artificial intelligence.

```text
One common misunderstanding about AI is that it can be trusted without any limitations or ethical considerations. In reality, AI systems, especially those involving complex decision-making, rely on ethical frameworks and transparency to ensure accountability and fairness. This misunderstanding often leads to the assumption that AI can be fully controlled or optimized without any constraints, which is a critical oversight in modern AI development.
```

## 这说明了什么

- **硬件按设计工作：** 每段对话开始前都会对照参考结果自检，解码速度始终接近板卡带宽的上限。
- **回答是 0.6B 模型的水平：** 算术、简单推理、翻译和一般性建议都还不错；具体事实（第 8 题）可能被编造。加速器只是逐位复现模型，不会让模型更聪明。
- **小模型更需要独立对话：** 之前一次把十个问题放在同一段对话里，前一题的法语翻译会串进后面的回答；改成一题一段对话后，这个问题就消失了。
