# SHA-256 哈希

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-b9f6a6`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

SHA-256 哈希，任意长度的消息按 FIPS 180-4 自动填充。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 506 / 506 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 3,393.2 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +3.429 ns |
| ASIC | sky130hd，tt 角，时钟 10.0 ns：fmax 102.5 MHz · 169,544 µm² · 15,840 个单元 · 18.22 mW；交付布线有 max slew 违例 434 处、max cap 违例 8 处 |
| 变异测试 | 208 个变异体，抓到 185 个；交付时 23 个没抓到。报告提到有存活者，但没有下结论。 |
| RTL | 2 个文件，338 行 |
| 用时 | 有效 10 小时 17 分（墙钟 14 小时 18 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 23 个变异体没抓到。报告提到有存活者，但没有下结论。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.228 ns | +0.033 ns | +0.298 ns | +0.270 ns |
| 慢速，0 °C | +0.105 ns | +0.003 ns | +0.527 ns | +0.263 ns |
| 快速，100 °C | +0.239 ns | +0.013 ns | +0.959 ns | +0.161 ns |
| 快速，0 °C | +0.230 ns | +0.011 ns | +1.213 ns | +0.139 ns |

本设计自身路径：建立 +3.429 ns，保持 +0.017 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| KAT | 是 | 由对应测试证明 | 已证明 |
| LENGTHS | 是 | simulate.lengths:LENGTHS >= 257（固定） | 已证明 |
| B2B | 是 | 由对应测试证明 | 已证明 |
| STATUS | 是 | 由对应测试证明 | 已证明 |
| ERRORS |  | 由对应测试证明 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0，在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_COUNT | 是 | board.vector_groups_passed >= 504（固定），在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| ASIC_FMAX | 是 | asic_flow.fmax_mhz >= 50（可降至 25），条件 clocks {"clk": 40}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_DRC | 是 | asic_flow.drc_violations == 0，条件 clocks {"clk": 40}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_AREA | 是 | asic_flow.area_um2 > 0（固定），条件 clocks {"clk": 40}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ENERGY | 是 | asic_power.energy_per_blocks_j > 0（固定），在 sky130hd 上 | 已证明 |

<details><summary>合同要求原文</summary>

- **KAT**：仿真中，四条 NIST 向量（空消息、"abc"、448 位、896 位）算出的摘要与 NIST 公布的值逐位相同。
- **LENGTHS**：仿真中，0 到 256 字节的每个长度各送一条随机消息，包括 55/56、63/64/65 这些填充边界，以及最后一个字不满 8 字节的情况，摘要都与 Python hashlib 逐位相同；测试把测过的不同长度个数记为 lengths。
- **B2B**：仿真中，主机读到 STATUS.done 后马上写下一条消息，不复位也不发清除命令；连续多条长度不同的消息（包括 done 之后紧接着一条空消息），摘要都正确。上一条的摘要一直可读，直到下一条算完才被替换。
- **STATUS**：仿真中，主机只读 STATUS 就能知道三件事：单元能不能接收下一个字、当前这条算完了没有（done）、有没有出错。主机按“可写”位以总线最快速度写入时，摘要全部正确。从 END 被接收到 done 置位，不超过 spec/ 写明的最长拍数。
- **ERRORS**：仿真中，单元不能接收时写进来的数据字（缓冲满，或已写 END 但还没 done）会被拒收，并置粘滞错误位。END 给出的字节数与已写入的字数对不上时，也置错误位，并且不产生新摘要。出错之后，下一条正常消息仍能算对。
- **BOARD**：在板子上，4 条 NIST 向量加 500 条随机消息（长度在 0 到 2048 字节之间均匀随机）全部通过：每条的摘要都与 Python hashlib 逐位相同，而且每个向量组都可能失败（什么也不做的板子过不了）。
- **BOARD_COUNT**：板测至少通过 504 个向量组，每组一条消息：4 条 NIST 加 500 条随机。
- **TIMING_SETUP**：在 softreg shell 里全编译后，四个签核角下所有时钟域（包括 shell 的 100 MHz clk）的建立余量都不为负。
- **TIMING_HOLD**：全编译后，四个签核角下的保持余量都不为负。
- **TIMING_RECOVERY**：全编译后，四个签核角下的 recovery 余量都不为负。
- **TIMING_REMOVAL**：全编译后，四个签核角下的 removal 余量都不为负。
- **ASIC_FMAX**：同一份 RTL 在 sky130hd 上综合并详细布线（tt 角），给出能跑到的最高频率：团队扫时钟周期，交付能收敛的最快那一次。门槛是 Fmax ≥ 50 MHz，最低接受 25 MHz。
- **ASIC_DRC**：交付的那次 sky130hd 详细布线没有设计规则违例。
- **ASIC_AREA**：报告交付那次 sky130hd 布线后的单元面积，另附单元数、核心面积和利用率；只报告，不设门槛。
- **ENERGY**：报告每个 64 字节块的能耗。在交付的那次布线和它的时钟下，用布线后网表做门级仿真，跑负载 test_energy（连续送长消息），用窗口内的总能耗除以测试记下的压缩块数（METRICS 的 blocks）。只报告，不设门槛。

</details>

## 文件

- `rtl/`：2 个本单编写的文件。
- `tests/`：2 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
