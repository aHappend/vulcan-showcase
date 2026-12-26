# 16×16 有符号乘法器

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-71936e`，2026-12-25 结束。** 下面的数字都取自这张订单的报告，没有估算。

流水线有符号乘法器，每拍出一个结果，完成 sky130hd 布局布线。

## 结果

| 项目 | 数值 |
|---|---|
| 上板 | 不在范围内（本单只到 compile） |
| ASIC | sky130hd，tt 角，时钟 5.0 ns：fmax 501.9 MHz · 16,115 µm² · 1,468 个单元 · 10.48 mW |
| 变异测试 | 1,626 个变异体，抓到 1,626 个；交付时 0 个没抓到 |
| RTL | 1 个文件，2,558 行 |
| 用时 | 有效 4 小时 18 分（墙钟 11 小时 55 分） |

## 没有达到的

- 合同里的每条要求都已证明。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC_EDGE | 是 | 由对应测试证明 | 已证明 |
| FUNC_RANDOM | 是 | 由对应测试证明 | 已证明 |
| FUNC_STREAM | 是 | 由对应测试证明 | 已证明 |
| LATENCY | 是 | simulate.latency_cycles:LATENCY <= 4（固定） | 已证明 |
| FMAX | 是 | asic_flow.fmax_ports_mhz >= 200（可降至 100），条件 clocks {"clk": 10}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| HOLD | 是 | asic_flow.worst_hold_slack_ns >= 0（固定），条件 clocks {"clk": 10}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| DRC | 是 | asic_flow.drc_violations == 0，条件 clocks {"clk": 10}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| AREA | 是 | asic_flow.area_um2 > 0（固定），条件 clocks {"clk": 10}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| POWER | 是 | asic_power.energy_per_mults_j > 0（固定），在 sky130hd 上 | 已证明 |
| POWER_VECTORLESS |  | asic_flow.power_total_w > 0（固定），条件 clocks {"clk": 10}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| FMAX_SS |  | asic_flow.fmax_ports_mhz > 0（固定），条件 clocks {"clk": 10}; corner "ss"; route "global"，在 sky130hd 上 | 已证明 |
| POWER_SS |  | asic_flow.power_total_w > 0（固定），条件 clocks {"clk": 10}; corner "ss"; route "global"，在 sky130hd 上 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC_EDGE**：边界值 -32768、32767、0、1、-1 两两组合的全部 25 个有序对，以及每个边界值和 1000 个随机数在两种顺序下的组合，乘积 p 都和 Python 参考模型（a*b 按 32 位二进制补码）逐位相同。
- **FUNC_RANDOM**：至少 100,000 组在全范围内均匀分布的随机有符号输入（种子固定），乘积 p 都和 Python 参考模型逐位相同。
- **FUNC_STREAM**：连续多拍每拍都有新输入，以及 in_valid 按随机图样时有时无：每个被接收的输入都在相同的固定延迟后，按原来的顺序给出正确乘积，out_valid 的图样就是 in_valid 图样整体延后这个固定延迟；复位后 out_valid 为 0，复位前在流水线里的数据不会再出现。
- **LATENCY**：从输入被接收到对应结果出现的固定延迟为 1 到 4 拍（计数方式见 Conventions），不超过 4 拍。
- **FMAX**：在 sky130hd 的 tt 角下，交付的那次详细布线（约束周期在 5 到 10 ns 之间，setup、hold 和 DRC 都通过）所有路径（含端口路径）允许的频率，目标 200 MHz，至少 100 MHz。
- **HOLD**：交付的那次 tt 详细布线，保持时间裕量不为负。
- **DRC**：交付的那次详细布线没有设计规则违例。
- **AREA**：报告交付的那次 tt 详细布线的单元面积，另附单元数、核心面积和利用率；只报告，不设上限。
- **POWER**：按真实负载报告功耗和每次乘法的能量：在交付的那次 tt 详细布线的门级网表上，以交付的时钟周期每拍喂一组随机输入；只用这个负载测试（test_power）的门级 SAIF，由 asic_power 算出总功耗及其分项，并给出每次乘法的能量。只报告，不设上限。
- **POWER_VECTORLESS**：另附交付的那次 tt 详细布线的无向量功耗估算，作为参考。
- **FMAX_SS**：在 ss 角（100°C、1.60 V）下另做一次全局布线，报告它能达到的频率；只作参考，不作判定。
- **POWER_SS**：同一次 ss 角布线的无向量功耗，只作参考。
- **LINT**：RTL 用 lint 检查没有错误。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：3 个测试和参考模型文件。
- `bench/`：3 个文件。
- 没有收录：3 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- 2 个文件的注释里引用了引擎内部的作业编号，发布时换成了 `[engine job]`，代码没有改动。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
