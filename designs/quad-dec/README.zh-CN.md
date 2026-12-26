# 正交编码器接口

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261226-92d4cf`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

4 倍频正交解码，带去毛刺滤波和内置两相信号发生器。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 334 / 334 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 1,311.8 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +4.891 ns |
| 变异测试 | 没有跑 |
| RTL | 3 个文件，472 行 |
| 用时 | 有效 2 小时 7 分（墙钟 2 小时 26 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：没有跑。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.128 ns | +0.037 ns | +0.472 ns | +0.237 ns |
| 慢速，0 °C | +0.091 ns | +0.020 ns | +0.614 ns | +0.233 ns |
| 快速，100 °C | +0.142 ns | +0.012 ns | +1.024 ns | +0.149 ns |
| 快速，0 °C | +0.152 ns | +0.009 ns | +1.272 ns | +0.124 ns |

本设计自身路径：建立 +4.891 ns，保持 +0.020 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| DECODE | 是 | 由对应测试证明 | 已证明 |
| FILTER | 是 | 由对应测试证明 | 已证明 |
| ILLEGAL | 是 | 由对应测试证明 | 已证明 |
| INDEX | 是 | 由对应测试证明 | 已证明 |
| GEN | 是 | 由对应测试证明 | 已证明 |
| SWITCH | 是 | 由对应测试证明 | 已证明 |
| VEL | 是 | 由对应测试证明 | 已证明 |
| REGS | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| TIMING | 是 | full_build.violations_count == 0；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SIZE | 是 | board_check.vector_groups_can_fail >= 300（固定） | 已证明 |
| BOARD_SPEED_SLOW | 是 | board.board:BOARD_SPEED_SLOW == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SPEED_MID | 是 | board.board:BOARD_SPEED_MID == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SPEED_FAST | 是 | board.board:BOARD_SPEED_FAST == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_REVERSE | 是 | board.board:BOARD_REVERSE == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_GLITCH_FILTERED | 是 | board.board:BOARD_GLITCH_FILTERED == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_GLITCH_PASS | 是 | board.board:BOARD_GLITCH_PASS == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_ILLEGAL | 是 | board.board:BOARD_ILLEGAL == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_INDEX_CLR | 是 | board.board:BOARD_INDEX_CLR == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_INDEX_NOCLR | 是 | board.board:BOARD_INDEX_NOCLR == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_WRAP | 是 | board.board:BOARD_WRAP == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_MANUAL | 是 | board.board:BOARD_MANUAL == 'pass'；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **DECODE**：解码器对滤波后的 A、B 做 4 倍频解码：每个合法的格雷码跳变使 32 位有符号位置加 1（A 领先 B，正转）或减 1（B 领先 A，反转），超出范围时按补码回绕（0x7FFFFFFF 正转一步得 0x80000000，反之亦然），方向寄存器给出最后一个合法步的方向。
- **FILTER**：A、B、Z 三路输入各经过同一个由主机设定长度 FILT（至少 0 到 255）的数字滤波：一个新电平连续保持 FILT+1 拍才被采纳；孤立的毛刺（前后电平都至少保持 FILT+1 拍，且前后 FILT+1 拍内同相和另一相都没有别的沿）只要持续不超过 FILT 拍就被滤掉，不产生计数、方向变化或错误；其余情况（紧挨真实跳变的毛刺等）的结果按 spec/ 的逐拍规则，由参考模型给出。
- **ILLEGAL**：滤波后的 A、B 在同一拍同时变化时，算一次非法跳变：错误计数加 1（32 位，回绕，主机可清零），位置和方向都不变。
- **INDEX**：滤波后 Z 的每个上升沿算一次索引事件：清零开关打开时，位置在该事件时清零；开关关闭时，索引对位置没有影响。
- **GEN**：内置的两相信号发生器按主机所设的步数、方向和每步拍数输出 A、B 的格雷码序列；每走 N 步（主机设定，0 为关闭）发出一个脉宽由主机设定的 Z 脉冲；可在主机指定的步插入指定相（A 或 B）、指定宽度的毛刺，以及在指定的步让 A、B 同一拍同时翻转（非法跳变）；运行结束后在状态寄存器中给出完成标志。
- **SWITCH**：源选择开关让解码器接内置发生器，或者接主机直接写入 A、B、Z 电平的寄存器；切到其中一侧时，另一侧的信号对解码结果没有影响。
- **VEL**：测速窗口长度由主机设定（单位为拍）；发生器启动时窗口重新对齐；单元保存启动后最初若干个（至少 16 个）完整窗口内的带符号净步数，主机按索引读取，另有一个实时的“最近一个窗口”寄存器；发生器完成后读回的这些缓冲值及其有效个数与主机读的时刻无关。
- **REGS**：寄存器接口符合 spec/ 中的寄存器表：每个寄存器的复位值、读写行为和副作用与表一致，读请求按 softreg 总线协议应答，未定义地址（18 位地址全部译码）读出 0，写入无效果。
- **LINT**：RTL 经 lint 没有错误。
- **TIMING**：在 shell 的 100 MHz 时钟下，全编译后四个签核角落都没有违例路径（建立、保持、恢复、移除）。
- **BOARD**：上板时，板测向量的每一组在每一遍中读回的值都和 Python 参考模型算出的期望值完全相同。
- **BOARD_SIZE**：板测向量中至少有 300 组在一块什么都不做的板上会失败。
- **BOARD_SPEED_SLOW**：板测的固定组 BOARD_SPEED_SLOW 通过：发生器以慢速（每步至少 1,000 拍）运行，读回的位置、方向、错误计数和速度缓冲与模型完全一致。
- **BOARD_SPEED_MID**：板测的固定组 BOARD_SPEED_MID 通过：发生器以中速（每步 20 到 200 拍）运行，读回的值与模型完全一致。
- **BOARD_SPEED_FAST**：板测的固定组 BOARD_SPEED_FAST 通过：发生器以接近滤波极限的快速（每步拍数不超过 FILT+4）运行，读回的值与模型完全一致。
- **BOARD_REVERSE**：板测的固定组 BOARD_REVERSE 通过：它紧跟在一个正转运行的组之后，发生器从上次停下的相位反向运行，读回的位置、方向和速度缓冲（含负的步数）与模型完全一致。
- **BOARD_GLITCH_FILTERED**：板测的固定组 BOARD_GLITCH_FILTERED 通过：插入宽度不超过 FILT 的毛刺，而且毛刺放在一旦穿过滤波器就会改变读回值的地方（例如跨测速窗口边界、在最后一步之后），读回的值与模型完全一致（毛刺被滤掉）。
- **BOARD_GLITCH_PASS**：板测的固定组 BOARD_GLITCH_PASS 通过：插入宽度大于 FILT 的毛刺，而且毛刺放在穿过滤波器会留下痕迹的地方（与它被滤掉时的读回值不同），读回的值与模型完全一致（毛刺穿过滤波器）。
- **BOARD_ILLEGAL**：板测的固定组 BOARD_ILLEGAL 通过：运行中插入多处非法跳变，读回的错误计数、位置和方向与模型完全一致。
- **BOARD_INDEX_CLR**：板测的固定组 BOARD_INDEX_CLR 通过：Z 每 N 步一次且清零开关打开，读回的位置与模型完全一致。
- **BOARD_INDEX_NOCLR**：板测的固定组 BOARD_INDEX_NOCLR 通过：Z 每 N 步一次但清零开关关闭，读回的位置与模型完全一致（不被清零）。
- **BOARD_WRAP**：板测的固定组 BOARD_WRAP 通过：位置预置在 0x7FFFFFFF 附近后正转越过上限，读回的位置（已回绕为负数）与模型完全一致。
- **BOARD_MANUAL**：板测的固定组 BOARD_MANUAL 通过：开关切到电平寄存器，主机写入一串 A、B、Z 电平，读回的位置、方向和错误计数与模型完全一致。
- **BOARD_REPLAY**：上板之前，同一份板测向量在 board_replay 仿真中全部通过。

</details>

## 文件

- `rtl/`：3 个本单编写的文件。
- `tests/`：11 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- 1 个文件的注释里引用了引擎内部的作业编号，发布时换成了 `[engine job]`，代码没有改动。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
