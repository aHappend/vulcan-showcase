# AES-128 加密

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-1df6b0`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

AES-128 ECB 加密，用 FIPS-197 向量和数千组随机数据核对。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 5,002 / 5,002 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 1,954.5 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +3.137 ns |
| ASIC | sky130hd，tt 角，时钟 10.0 ns：fmax 135.7 MHz · 104,948 µm² · 7,470 个单元 · 6.41 mW；交付布线有 max slew 违例 479 处、max cap 违例 7 处 |
| 变异测试 | 193 个变异体，抓到 188 个；交付时 5 个没抓到。报告没有对它们下结论。 |
| RTL | 3 个文件，343 行 |
| 用时 | 有效 10 小时 41 分（墙钟 15 小时 52 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 5 个变异体没抓到。报告没有对它们下结论。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.193 ns | +0.040 ns | +0.454 ns | +0.220 ns |
| 慢速，0 °C | +0.105 ns | +0.024 ns | +0.584 ns | +0.232 ns |
| 快速，100 °C | +0.184 ns | +0.014 ns | +0.984 ns | +0.147 ns |
| 快速，0 °C | +0.198 ns | +0.010 ns | +1.220 ns | +0.129 ns |

本设计自身路径：建立 +3.137 ns，保持 +0.017 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| KAT | 是 | 由对应测试证明 | 已证明 |
| RANDOM | 是 | simulate.blocks:RANDOM >= 10000（固定） | 已证明 |
| KEY_REUSE | 是 | 由对应测试证明 | 已证明 |
| START_STATUS | 是 | 由对应测试证明 | 已证明 |
| KEY_WO | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0，在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SIZE | 是 | board_check.vector_groups >= 5002（固定），在 longspeak-a10 上 | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0，在 longspeak-a10 上 | 已证明 |
| ASIC_FMAX | 是 | asic_flow.fmax_mhz >= 50（固定），条件 clocks {"clk": 20}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_AREA | 是 | asic_flow.area_um2 <= 1000000（固定），条件 clocks {"clk": 20}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ENERGY | 是 | asic_power.energy_per_blocks_j <= 1e-08（固定），在 sky130hd 上 | 已证明 |

<details><summary>合同要求原文</summary>

- **KAT**：仿真中，按大端字节顺序写入 FIPS-197 附录 B 和附录 C.1 的 AES-128 密钥与明文，读回的 CT0/CT1 与标准给出的密文逐位相同。
- **RANDOM**：仿真中，至少 10,000 个随机密钥和随机明文组成的块，读回的密文与 Python cryptography 库的 AES-128 ECB 结果逐位相同；测试把它比对过的块数记进 METRICS["blocks"]。
- **KEY_REUSE**：写入一次密钥后，只换明文、不重写密钥，就能连续加密很多块；仿真中至少测一个密钥连续加密 1,000 块，以及换密钥后的第一块即用新密钥，每块密文都与 cryptography 库相同。
- **START_STATUS**：写 PT1 自动启动一块的加密；主机读 STATUS 能知道这一块是否完成，完成后 CT0/CT1 读到这一块的密文，下一块启动后 STATUS 重新显示未完成，直到它也完成。
- **KEY_WO**：密钥寄存器 KEY0/KEY1 只写：主机读它们得到 0，而写进去的密钥照样用于加密（同一测试里同时检查读出为 0 和密文正确）。
- **LINT**：RTL 用 slang 和 Verilator lint，没有错误。
- **TIMING_SETUP**：在 softreg shell 的 100 MHz 时钟下全编译时序收敛：四个角、所有时钟域的最差建立余量不为负。
- **TIMING_HOLD**：同一全编译中，四个角的最差保持余量不为负。
- **TIMING_RECOVERY**：同一全编译中，四个角的最差恢复（recovery）余量不为负。
- **TIMING_REMOVAL**：同一全编译中，四个角的最差移除（removal）余量不为负。
- **BOARD**：交付的全编译镜像在 LongsPeak 板上跑板测向量，每个向量组都通过：FIPS-197 附录 B 和 C.1 两条向量、1,000 个随机密钥每个连续加密 4 个随机明文块、一个密钥连续加密 1,000 块，期望密文全部由 Python cryptography 库计算。
- **BOARD_SIZE**：板测向量文件至少有 5,002 个向量组（每块一组：2 条标准向量 + 4,000 个随机块 + 1,000 个同一密钥的连续块）。
- **REPLAY**：上板前，同一份板测向量在仿真中按板子的寄存器总线模型重放，每个向量组都通过。
- **ASIC_FMAX**：同一份 RTL（顶层 aes128_enc，含寄存器接口）在 sky130hd 上综合并详细布线，tt 角下最高频率至少 50 MHz；报告里给出扫频找到的最高收敛点及其 fmax_mhz（寄存器到寄存器）和 fmax_ports_mhz（含端口路径）。
- **ASIC_AREA**：sky130hd 上详细布线后的标准单元面积不超过 1 mm²（1,000,000 µm²）；这只是宽松上限，报告里给出各扫频点的单元面积、核心面积和单元数。
- **ENERGY**：sky130hd 上每加密一块的能耗不超过 10 nJ（宽松上限，报告给出实测值）：在布线后的门级网表上仿真一段同一密钥连续加密的负载，测试把加密的块数记进 METRICS["blocks"]，asic_power 给出该测试窗口的能耗除以块数；时钟尽量用 10 ns（100 MHz），收敛不了就用能收敛的最紧周期。

</details>

## 文件

- `rtl/`：3 个本单编写的文件。
- `tests/`：5 个测试和参考模型文件。
- `bench/`：3 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
