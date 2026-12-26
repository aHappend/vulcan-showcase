# 机器定时器与中断控制器

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-1f05fa`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

CLINT 布局的定时器与软件中断，加 16 源 PLIC。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 6,000 / 6,000 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 613.2 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +6.490 ns |
| 变异测试 | 265 个变异体，抓到 208 个；交付时 57 个没抓到。报告写明：它们没有被抓到，也没有被证明等价。 |
| RTL | 3 个文件，462 行；另有 1 个文件（151 行）取自引擎 IP 库 |
| 用时 | 有效 7 小时 31 分（墙钟 11 小时 57 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 57 个变异体没抓到。报告写明：它们没有被抓到，也没有被证明等价。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.142 ns | +0.034 ns | +0.379 ns | +0.277 ns |
| 慢速，0 °C | +0.104 ns | +0.018 ns | +0.485 ns | +0.270 ns |
| 快速，100 °C | +0.134 ns | +0.013 ns | +0.899 ns | +0.158 ns |
| 快速，0 °C | +0.149 ns | +0.010 ns | +1.149 ns | +0.144 ns |

本设计自身路径：建立 +6.490 ns，保持 +0.012 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| REGMAP | 是 | 由对应测试证明 | 已证明 |
| CLINT | 是 | 由对应测试证明 | 已证明 |
| MTIME | 是 | 由对应测试证明 | 已证明 |
| MTIP | 是 | 由对应测试证明 | 已证明 |
| MSIP | 是 | 由对应测试证明 | 已证明 |
| PLIC_REGS | 是 | 由对应测试证明 | 已证明 |
| PLIC_CLAIM | 是 | 由对应测试证明 | 已证明 |
| MEIP | 是 | 由对应测试证明 | 已证明 |
| IRQ_IO | 是 | 由对应测试证明 | 已证明 |
| RESET | 是 | 由对应测试证明 | 已证明 |
| RANDOM_SIM | 是 | simulate.random_ops:RANDOM_SIM >= 50000（固定） | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SIZE | 是 | board.vector_groups_passed >= 5000（固定）；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_IMAGE | 是 | board.image_runs == True | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **REGMAP**：顶层 irq_ctrl 在 softreg 总线上提供间接总线窗口：地址寄存器 BUS_ADDR（32 位物理地址）、访问宽度 BUS_SIZE（4 或 8 字节）、数据寄存器 BUS_DATA（读或写它就在 BUS_ADDR 上执行一次相应宽度的读或写），另有中断线寄存器 IRQ_LINES 和状态寄存器 IRQ_STATUS；每次读都由 reg_rvalid 恰好高一拍、在 1023 拍内应答，未定义的索引读 0、写入无效。
- **CLINT**：CLINT 窗口是从 0x0200_0000 起的 64 KiB，按 SiFive CLINT 布局：msip 在 0x0200_0000（只有 bit 0 可写，其他位读 0），mtimecmp 在 0x0200_4000（64 位），mtime 在 0x0200_BFF8（64 位，可写）；64 位寄存器既可以 8 字节访问，也可以按 4 字节分高低两半访问；窗口内其他偏移读 0、写入无效。
- **MTIME**：mtime 每个 clk 周期加 1（64 位，满了回绕）：在仿真里，两次相隔 K 拍执行的 64 位 mtime 读，结果正好相差 K；写入 mtime（整个 64 位或其中一半）之后，从写入的值继续计数。
- **MTIP**：当 mtime ≥ mtimecmp（64 位无符号比较）时 MTIP 为 1，否则为 0。仿真里检查 mtime 走过 mtimecmp 时，MTIP 在 spec/ 写定的固定拍数内由 0 变 1；改写 mtimecmp 或 mtime 后，MTIP 也随之更新。
- **MSIP**：MSIP 等于 msip 寄存器的 bit 0：写 1 后 MSIP 为 1，写 0 后为 0。
- **PLIC_REGS**：PLIC 窗口是从 0x0C00_0000 起的 64 MiB，按 PLIC 规范 1.0.0 布局，16 个源、1 个上下文：priority[1..16] 在 0x0C00_0004..0x0C00_0040，3 位 WARL（写 0xFFFFFFFF 读回 7），priority[0] 读 0；pending 在 0x0C00_1000（bit 1..16，只读）；使能在 0x0C00_2000（bit 1..16 可写，bit 0 读 0）；阈值在 0x0C20_0000（3 位 WARL）；claim/complete 在 0x0C20_0004；窗口内其他偏移读 0、写入无效。只要中断线为高，而该源既不在待处理、也不在服务中，网关就把它的待处理位置 1，与使能和优先级无关。
- **PLIC_CLAIM**：读 claim 返回已使能、待处理且优先级不为 0 的源里优先级最高的那个 ID（优先级相同时取 ID 最小的），与阈值无关；没有这样的源时返回 0，状态不变。返回非 0 的 ID 时，同时清掉它的待处理位，并让它进入服务状态。在服务中的源不会再次进入待处理。写 complete 时：如果 ID 不在 1..16 内或当前未使能，写入被忽略；如果已使能但不在服务中，不起作用；如果已使能且在服务中，就结束服务。网关按电平触发：结束服务后，如果中断线仍是高电平，该源立即重新进入待处理。
- **MEIP**：只要有已使能、待处理并且优先级高于阈值的源，MEIP 就为 1，否则为 0（优先级为 0 的源从不置 MEIP）。MEIP 随中断线、使能、优先级、阈值的变化以及 claim/complete 更新，更新拍数是 spec/ 里写定的固定值。
- **IRQ_IO**：IRQ_LINES 的 bit i（i = 1..16）驱动第 i 个外部中断源的输入线，写入后可以读回（bit 0 和 bit 17 以上读 0）；IRQ_STATUS 按 mip 的位位置读出三个中断输出：bit 3 是 MSIP，bit 7 是 MTIP，bit 11 是 MEIP，其他位读 0。
- **RESET**：rst_n 复位之后：mtime 为 0，mtimecmp 为全 1，msip 为 0，PLIC 的优先级、待处理位、使能、阈值都为 0，没有源处于服务状态，IRQ_LINES 为 0，MTIP、MSIP、MEIP 都为 0。
- **RANDOM_SIM**：仿真里用随机的寄存器读写、中断线变化和 claim/complete 序列驱动顶层，每次读回的值以及每次读到的 MTIP、MSIP、MEIP 都要与 Python 参考模型一致；mtime 按“不小于上次读到的值”检查，每次写 mtime 后改以写入值为基准（也可以按 spec/ 写定的延迟逐拍精确比较）；随机操作至少 50,000 次。
- **BOARD**：在板上运行由 Python 参考模型生成的随机寄存器读写、中断线变化和 claim/complete 序列，读回的每个值以及 IRQ_STATUS 里的 MTIP、MSIP、MEIP 都与模型一致，而且每一组都能失败。
- **BOARD_SIZE**：板测文件至少有 5,000 个向量组，并且每一组都通过；文件跑 3 遍（runs 为 3）。
- **BOARD_IMAGE**：板上运行的确实是本订单全编译出的镜像。
- **REPLAY**：上板前，用同一份板测向量在仿真里对 RTL 重放，每一组都通过。
- **TIMING_SETUP**：放进 softreg shell 全编译后，在 100 MHz 下四个签核角的建立时间都收敛（整个设计的最差建立裕量不小于 0）。
- **TIMING_HOLD**：全编译后，四个签核角的保持时间都收敛（最差保持裕量不小于 0）。
- **TIMING_RECOVERY**：全编译后，四个签核角的 recovery 裕量都不小于 0。
- **TIMING_REMOVAL**：全编译后，四个签核角的 removal 裕量都不小于 0。
- **LINT**：RTL 用 slang 和 Verilator 做 lint 检查时没有错误。

</details>

## 文件

- `rtl/`：3 个本单编写的文件，另有 1 个原样取自 Vulcan IP 库（rv_clint）。
- `tests/`：4 个测试和参考模型文件。
- `bench/`：2 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- 1 个文件的注释里引用了引擎内部的作业编号，发布时换成了 `[engine job]`，代码没有改动。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
