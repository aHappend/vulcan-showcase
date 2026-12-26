# CRC-32 流式单元

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-5e7fc8`，2026-12-25 结束。** 下面的数字都取自这张订单的报告，没有估算。

按 IEEE 802.3 计算 CRC-32，每次 64 位，帧尾可不足 8 字节。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 100 / 100 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 352.8 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +1.798 ns |
| 变异测试 | 75 个变异体，抓到 71 个；交付时 4 个没抓到（之后又跑了 1 次）。报告没有对它们下结论。 |
| RTL | 1 个文件，109 行 |
| 用时 | 有效 1 小时 34 分（墙钟 2 小时 10 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 4 个变异体没抓到。报告没有对它们下结论。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.085 ns | +0.035 ns | +0.308 ns | +0.245 ns |
| 慢速，0 °C | +0.068 ns | +0.011 ns | +0.542 ns | +0.229 ns |
| 快速，100 °C | +0.106 ns | +0.013 ns | +0.930 ns | +0.128 ns |
| 快速，0 °C | +0.122 ns | +0.009 ns | +1.174 ns | +0.099 ns |

本设计自身路径：建立 +1.798 ns，保持 +0.029 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC_FRAMES | 是 | 由对应测试证明 | 已证明 |
| MID_FRAME | 是 | 由对应测试证明 | 已证明 |
| B2B | 是 | 由对应测试证明 | 已证明 |
| LAST_BYTES | 是 | 由对应测试证明 | 已证明 |
| REGS | 是 | 由对应测试证明 | 已证明 |
| RESET | 是 | 由对应测试证明 | 已证明 |
| LINT | 是 | lint.errors == 0 | 已证明 |
| TIMING_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定），在 longspeak-a10 上 | 已证明 |
| TIMING_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定），在 longspeak-a10 上 | 已证明 |
| TIMING_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定），在 longspeak-a10 上 | 已证明 |
| TIMING_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定），在 longspeak-a10 上 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0，在 longspeak-a10 上 | 已证明 |
| BOARD_SIZE | 是 | board_check.vector_groups >= 100（固定） | 已证明 |
| BOARD_REPLAY |  | board_replay.vector_groups_not_passed == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **FUNC_FRAMES**：仿真中约 1000 个随机帧（长度 1 字节到 4 KiB，8 种帧尾即长度模 8 为 0 到 7 都覆盖，并含 1、7、8、9、4095、4096 这些长度），每帧结束后读到的 CRC 等于 zlib.crc32(帧)，COUNT 等于帧的字节数。
- **MID_FRAME**：帧进行到一半随时读 CRC 和 COUNT，得到的是当前帧到此为止已吸收字节的 zlib.crc32 和字节数。刚写完 START 时读到 CRC=0x00000000、COUNT=0。帧中途再写 START，帧从头开始。
- **B2B**：DATA 每个时钟周期写一次、连续不停时，每个写都被吸收，一个不丢。START、LAST_BYTES 与 DATA 紧挨着写、相邻两帧之间没有空拍时也是这样。写后零间隔的读能看到这些写。
- **LAST_BYTES**：写 LAST_BYTES=n（1 到 8）后，紧接着的那一个 DATA 字只吸收低 n 个字节（高字节无论是什么值都不参与），然后 LAST_BYTES 回到 8，帧继续，之后的 DATA 照常按 8 字节吸收。写入 1 到 8 以外的值，这次写被忽略：待用值保持原样，CRC 和 COUNT 不变。
- **REGS**：寄存器按假设中的映射工作：每个读只被一个 reg_rvalid 应答，并且在 1023 拍内应答；没有读时不出现 reg_rvalid；只写寄存器和未定义地址读出 0；写 CRC、COUNT 或未定义地址不改变任何状态。
- **RESET**：rst_n 复位后（帧中途复位也一样）状态等同于刚写完 START：CRC=0x00000000，COUNT=0，待用 LAST_BYTES=8。之后吸收的帧 CRC 正确。
- **LINT**：RTL 经 lint（slang 与 Verilator）检查无错误。
- **TIMING_SETUP**：在 softreg shell 的 100 MHz 时钟下，整个镜像（shell 加 role）四个签核角的建立余量都不小于 0。
- **TIMING_HOLD**：整个镜像四个签核角的保持余量都不小于 0。
- **TIMING_RECOVERY**：整个镜像四个签核角的恢复（recovery）余量都不小于 0。
- **TIMING_REMOVAL**：整个镜像四个签核角的移除（removal）余量都不小于 0。
- **BOARD**：在板上用交付的镜像跑板测向量，每一组都通过：每个随机帧读回的 CRC 和 COUNT 与 zlib.crc32 和帧长逐帧一致，3 遍都一致。
- **BOARD_SIZE**：板测向量至少有 100 组，每组一个随机帧。
- **BOARD_REPLAY**：上板之前，同一份板测向量在 board_replay 仿真中每组都通过。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：3 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
