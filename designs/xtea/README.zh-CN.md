# XTEA 分组密码

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-91d514`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

32 轮 XTEA，128 位密钥，可加密也可解密。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 40,020 / 40,020 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 366.8 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +4.379 ns |
| 变异测试 | 没有跑 |
| RTL | 1 个文件，115 行 |
| 用时 | 有效 5 小时 20 分（墙钟 7 小时 54 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：没有跑。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.134 ns | +0.037 ns | +0.459 ns | +0.288 ns |
| 慢速，0 °C | +0.100 ns | +0.031 ns | +0.593 ns | +0.277 ns |
| 快速，100 °C | +0.166 ns | +0.012 ns | +0.981 ns | +0.165 ns |
| 快速，0 °C | +0.176 ns | +0.010 ns | +1.227 ns | +0.148 ns |

本设计自身路径：建立 +4.379 ns，保持 +0.012 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| KAT | 是 | 由对应测试证明 | 已证明 |
| FUNC | 是 | simulate.ops_checked:FUNC >= 20000（固定） | 已证明 |
| STATUS | 是 | 由对应测试证明 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定）；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_SCALE | 是 | board.vector_groups_passed >= 40020（固定）；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |

<details><summary>合同要求原文</summary>

- **KAT**：经寄存器接口，对 libtomcrypt 的 10 组 XTEA 公开向量（见假设），加密得到的密文和解密还原的明文都与向量逐位相同。
- **FUNC**：仿真里经寄存器接口跑至少 10,000 对随机密钥和明文：每对加密结果与 Python 参考模型逐位相同，解密该密文读回原明文，合计至少 20,000 次运算全部正确。
- **STATUS**：主机读 STATUS 能知道算完没有：启动后运算期间 BUSY=1、DONE=0，算完后 DONE=1、BUSY=0，此时 RESULT 是这次运算的结果；复位值和忙时再次启动的处理符合假设中的寄存器表。
- **TIMING_SETUP**：在 softreg shell 的 100 MHz 时钟下全编译，四角建立时间余量不为负。
- **TIMING_HOLD**：全编译四角保持时间余量不为负。
- **TIMING_RECOVERY**：全编译四角 recovery 余量不为负。
- **TIMING_REMOVAL**：全编译四角 removal 余量不为负。
- **BOARD**：上板跑交付镜像，板测向量的每一组都通过，而且每一组都可能读错：2 万对随机密钥和明文各一组加密、一组解密，加上 10 组公开向量的加密和解密，期望值都来自 Python 参考模型或公开向量。
- **BOARD_SCALE**：同一次板测中，至少 40,020 组通过（每组一次运算：20,000 对随机 × 加密和解密 + 10 组公开向量 × 加密和解密）。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：4 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
