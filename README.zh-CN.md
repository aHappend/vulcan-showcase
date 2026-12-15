<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo-dark.svg">
    <img src="brand/logo.svg" width="440" alt="Vulcan">
  </picture>
  <h1>Vulcan 硅片成果总览（Vulcan Silicon Showcase）</h1>
  <p><strong>全壳物理上板 FPGA 芯片舰队（Intel Arria 10 GX PCIe Gen3x8 + DDR4 真机闭环）与可复用基础 RTL IP 目录</strong></p>
  <p>
    <img src="https://img.shields.io/badge/3.0_真机硅片签核-19_颗全壳芯片-0f766e?style=flat-square" alt="Verified">
    <img src="https://img.shields.io/badge/目标器件-Intel_Arria_10_GX_(10AX115N3F40E2SG)-0f766e?style=flat-square" alt="FPGA">
    <img src="https://img.shields.io/badge/全壳时序签核-四温度角_100_MHz%2B_闭合-1d4ed8?style=flat-square" alt="STA">
    <img src="https://img.shields.io/badge/可复用基础_IP-12_款独立硬件核-334155?style=flat-square" alt="IPs">
    <img src="https://img.shields.io/badge/开源协议-MIT-64748b?style=flat-square" alt="License">
  </p>
  <p>
    <a href="https://github.com/aHappend/vulcan-showcase"><strong>Vulcan 总览</strong></a> · <a href="https://github.com/aHappend/anvil-q">Anvil-Q (LLM)</a> · <a href="https://github.com/aHappend/anvil-e">Anvil-E (编码器)</a> · <a href="https://github.com/aHappend/anvil-en">Anvil-EN (Gemma)</a> · <a href="https://github.com/aHappend/anvil-d">Anvil-D (MLA/MoE)</a> · <a href="https://github.com/aHappend/anvil-qn">Anvil-QN (Qwen3)</a> · <a href="https://github.com/aHappend/bellows-l">Bellows-L</a> · <a href="https://github.com/aHappend/bellows-n">Bellows-N</a> · <a href="https://github.com/aHappend/billet-f">Billet-F</a> · <a href="https://github.com/aHappend/billet-t">Billet-T</a> · <a href="https://github.com/aHappend/crucible-g">Crucible-G</a> · <a href="https://github.com/aHappend/furnace-x">Furnace-X</a> · <a href="https://github.com/aHappend/hammer-v">Hammer-V</a> · <a href="https://github.com/aHappend/rivet-a">Rivet-A</a> · <a href="https://github.com/aHappend/rivet-h">Rivet-H</a> · <a href="https://github.com/aHappend/swage-s">Swage-S</a> · <a href="https://github.com/aHappend/sable">SABLE</a> · <a href="README.md"><strong>English</strong></a>
  </p>
</div>

---

**Vulcan Silicon Showcase** 是由 **Vulcan** 自主硬件工程引擎锻造的各芯片家族与独立基础 RTL IP 核的中央公开目录。核心引擎仓库保持私有，下方所有公开芯片包均完整提供可综合 SystemVerilog RTL 源码、自检验证平台、四角静态时序签核凭证、PCIe Gen3x8 + DDR4-2133 物理板卡上板实测记录、同口径 CPU/GPU 基准对比及完整工程签核报告（`REPORT.pdf`）。

## 1. Vulcan 3.0 全壳物理上板芯片舰队（共 19 颗真机签核芯片）

下表全部芯片均已在完整 PCIe Gen3x8 + DDR4-2133 平台外壳（`10AX115N3F40E2SG`，全片 95 个活动时钟域闭合）内通过 **Quartus Prime 17.1 四温度电压角布局布线后静态时序签核** 与 **物理板卡硬件在环（`board_hil`）逐字节实测**：

| 芯片代号 | 所属家族仓库 | 微架构与数据通路范围 | 核心最高主频（`100 MHz` 目标） | 含外壳整芯片资源占用 | 物理板卡 HIL | 工程报告 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| [**`ANVIL-Q1-HT`**](https://github.com/aHappend/anvil-q/blob/main/chips/anvil-q1-ht/README.zh-CN.md) | [`anvil-q`](https://github.com/aHappend/anvil-q) | 完整 24 层 Qwen2.5-0.5B-Instruct-AWQ（896 维、14:2 GQA、151,936 词表、458.3 MB 真实权重）全网 W4A16 推理加速芯片 · 64-MAC 并行内积阵列、512-bit DDR4 跨时钟域突发与 36/36 轮真机逐字节一致通过 | **`104.85 MHz`**（`+0.463 ns`） | `126,613 (30 %)` ALMs · `87` DSP · `1,799` M20K | **实测通过** | [**实测凭证**](https://github.com/aHappend/anvil-q/tree/main/chips/anvil-q1-ht/evidence) |
| [**`BELLOWS-L1`**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-l1/README.zh-CN.md) | [`bellows-l`](https://github.com/aHappend/bellows-l) | 流式 LZ4 块解压引擎 · 64 KiB 环形历史窗口 SRAM、重叠游程高速复制状态机与 DDR4 突发 DMA | **`133.71 MHz`**（`+2.521 ns`） | `43,213 (10 %)` ALMs · `1` DSP · `235` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-l1/REPORT.pdf) |
| [**`BELLOWS-L2`**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-l2/README.zh-CN.md) | [`bellows-l`](https://github.com/aHappend/bellows-l) | 全双工 LZ4 硬件压缩与解压引擎 · 片上哈希最长匹配查找器、字面量缓冲与序列发射器 | **`112.70 MHz`**（`+1.127 ns`） | `46,320 (11 %)` ALMs · `1` DSP · `345` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-l2/REPORT.pdf) |
| [**`BELLOWS-K1`**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-k1/README.zh-CN.md) | [`bellows-l`](https://github.com/aHappend/bellows-l) | 面向大模型 KV-Cache 的在线 BF16/FP16 指数位平面无损压缩与解压芯片 · 分组共享指数紧凑打包与 512-bit DDR4 突发 DMA | **`121.07 MHz`**（`+1.740 ns`） | `50,675 (12 %)` ALMs · `1` DSP · `243` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-k1/REPORT.pdf) |
| [**`BILLET-F1`**](https://github.com/aHappend/billet-f/blob/main/chips/billet-f1/README.zh-CN.md) | [`billet-f`](https://github.com/aHappend/billet-f) | 可编程定点多抽头 FIR 数字滤波器 · 双体系数 SRAM、舍入饱和乘累加通路与 DDR4 流式桥接 | **`116.85 MHz`**（`+1.442 ns`） | `42,341 (10 %)` ALMs · `2` DSP · `203` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/billet-f/blob/main/chips/billet-f1/REPORT.pdf) |
| [**`BILLET-R1`**](https://github.com/aHappend/billet-f/blob/main/chips/billet-r1/README.zh-CN.md) | [`billet-f`](https://github.com/aHappend/billet-f) | 硬件级 RaBitQ 量化向量内积与 Top-K 检索增强（RAG）信号处理芯片 · 位平面并行 Popcount 内积与距离排序引擎 | **`121.65 MHz`**（`+1.780 ns`） | `47,659 (11 %)` ALMs · `4` DSP · `212` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/billet-f/blob/main/chips/billet-r1/REPORT.pdf) |
| [**`BILLET-T1`**](https://github.com/aHappend/billet-t/blob/main/chips/billet-t1/README.zh-CN.md) | [`billet-t`](https://github.com/aHappend/billet-t) | 256 点定点基 2 复数快速傅里叶变换（FFT）芯片 · 乒乓帧缓存 SRAM、位反转寻址与旋转因子蝶形流水线 | **`132.96 MHz`**（`+2.479 ns`） | `42,670 (10 %)` ALMs · `3` DSP · `189` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/billet-t/blob/main/chips/billet-t1/REPORT.pdf) |
| [**`CRUCIBLE-G1`**](https://github.com/aHappend/crucible-g/blob/main/chips/crucible-g1/README.zh-CN.md) | [`crucible-g`](https://github.com/aHappend/crucible-g) | 定点 3D 几何变换与三角形光栅化芯片 · 4 路并行四维点积变换、裁剪投影与分块帧缓冲 DDR4 DMA | **`119.56 MHz`**（`+1.636 ns`） | `48,091 (11 %)` ALMs · `21` DSP · `183` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/crucible-g/blob/main/chips/crucible-g1/REPORT.pdf) |
| [**`CRUCIBLE-G2`**](https://github.com/aHappend/crucible-g/blob/main/chips/crucible-g2/README.zh-CN.md) | [`crucible-g`](https://github.com/aHappend/crucible-g) | 基于分块延迟渲染的可编程 4 通道 SIMT 微型 GPU（Gen-2） · 片上 Z-Buffer 深度剔除、可编程着色核与突发帧缓冲 DMA | **`102.67 MHz`**（`+0.260 ns`） | `127,660 (30 %)` ALMs · `42` DSP · `422` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/crucible-g/blob/main/chips/crucible-g2/REPORT.pdf) |
| [**`FURNACE-X1`**](https://github.com/aHappend/furnace-x/blob/main/chips/furnace-x1/README.zh-CN.md) | [`furnace-x`](https://github.com/aHappend/furnace-x) | 宽拍流式 CRC-32C 校验与高速 DMA 卸载芯片 · 并行整拍/尾拍线性校验流水线、报文累加器与 DDR4 邮箱 | **`126.37 MHz`**（`+2.087 ns`） | `53,787 (13 %)` ALMs · `1` DSP · `174` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/furnace-x/blob/main/chips/furnace-x1/REPORT.pdf) |
| [**`FURNACE-X3`**](https://github.com/aHappend/furnace-x/blob/main/chips/furnace-x3/README.zh-CN.md) | [`furnace-x`](https://github.com/aHappend/furnace-x) | 多引擎异构流式卸载子系统芯片（Gen-3） · 链式描述符调度器、在线数据变换与完整性校验流水线及 DDR4 突发交换架构 | **`105.22 MHz`**（`+0.496 ns`） | `63,109 (15 %)` ALMs · `1` DSP · `240` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/furnace-x/blob/main/chips/furnace-x3/REPORT.pdf) |
| [**`HAMMER-V1`**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v1/README.zh-CN.md) | [`hammer-v`](https://github.com/aHappend/hammer-v) | 五级流水线 RV32IM RISC-V 处理器 · 动态分支预测、全旁路冒险转发、硬件乘除法器与 DDR4 存储桥 | **`103.63 MHz`**（`+0.350 ns`） | `48,580 (11 %)` ALMs · `1` DSP · `267` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v1/REPORT.pdf) |
| [**`HAMMER-V2`**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v2/README.zh-CN.md) | [`hammer-v`](https://github.com/aHappend/hammer-v) | 支持原子指令与机器态异常中断的 RV32IMA 处理器 · 独立指令/数据缓存、LR/SC/AMO 原子单元、CLINT 定时器与 DDR4 桥 | **`106.95 MHz`**（`+0.650 ns`） | `56,831 (13 %)` ALMs · `1` DSP · `248` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v2/REPORT.pdf) |
| [**`HAMMER-V4`**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v4/README.zh-CN.md) | [`hammer-v`](https://github.com/aHappend/hammer-v) | 高阶特权级多发射 RISC-V 系统处理器（Gen-4） · 并行执行流水线、高速缓存层次与高吞吐 DDR4 访存子系统 | **`106.51 MHz`**（`+0.611 ns`） | `59,166 (14 %)` ALMs · `1` DSP · `295` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v4/REPORT.pdf) |
| [**`RIVET-A1`**](https://github.com/aHappend/rivet-a/blob/main/chips/rivet-a1/README.zh-CN.md) | [`rivet-a`](https://github.com/aHappend/rivet-a) | 流式 AES-128-GCM 认证加密芯片 · 在线密钥扩展、CTR 密钥流生成、GF(2^128) GHASH 认证标签与 DDR4 DMA | **`131.25 MHz`**（`+2.381 ns`） | `45,502 (11 %)` ALMs · `1` DSP · `174` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/rivet-a/blob/main/chips/rivet-a1/REPORT.pdf) |
| [**`RIVET-A2`**](https://github.com/aHappend/rivet-a/blob/main/chips/rivet-a2/README.zh-CN.md) | [`rivet-a`](https://github.com/aHappend/rivet-a) | 在线先压缩后认证加密存储安全芯片（Gen-2） · 硬件级联 LZ4 无损压缩与 AES-128-GCM 认证加密一体化流水线 | **`103.20 MHz`**（`+0.310 ns`） | `56,144 (13 %)` ALMs · `4` DSP · `690` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/rivet-a/blob/main/chips/rivet-a2/REPORT.pdf) |
| [**`RIVET-H1`**](https://github.com/aHappend/rivet-h/blob/main/chips/rivet-h1/README.zh-CN.md) | [`rivet-h`](https://github.com/aHappend/rivet-h) | 流式 FIPS 180-4 SHA-256 密码哈希芯片 · 硬件自动填充定界器、64 轮消息扩展流水线与跨时钟域 DDR4 桥 | **`126.57 MHz`**（`+2.099 ns`） | `43,229 (10 %)` ALMs · `1` DSP · `174` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/rivet-h/blob/main/chips/rivet-h1/REPORT.pdf) |
| [**`RIVET-H2`**](https://github.com/aHappend/rivet-h/blob/main/chips/rivet-h2/README.zh-CN.md) | [`rivet-h`](https://github.com/aHappend/rivet-h) | 流式 RFC 2104 HMAC-SHA-256 多上下文消息认证码芯片（Gen-2） · 内外密钥异或流水线、上下文保存恢复与 DDR4 DMA | **`121.36 MHz`**（`+1.760 ns`） | `46,520 (11 %)` ALMs · `1` DSP · `199` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/rivet-h/blob/main/chips/rivet-h2/REPORT.pdf) |
| [**`SWAGE-S1`**](https://github.com/aHappend/swage-s/blob/main/chips/swage-s1/README.zh-CN.md) | [`swage-s`](https://github.com/aHappend/swage-s) | 流式二维双线性图像缩放 ISP 芯片 · Q8.8 亚像素相位发生器、双行 SRAM 行缓冲、DSP 插值阵列与 DDR4 DMA | **`126.09 MHz`**（`+2.069 ns`） | `45,375 (11 %)` ALMs · `8` DSP · `211` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/swage-s/blob/main/chips/swage-s1/REPORT.pdf) |

> **在研极限高并行批次（`512 MACs` 与原生 `266.67 MHz ddr_clk`）：** 新一代 **Anvil** 大模型/混合专家/编码器芯片群（`ANVIL-Q1-HT2`、`ANVIL-Q2-HT`、`ANVIL-QN1-HT`、`ANVIL-QN4-HT`、`ANVIL-D1-HT`、`ANVIL-DSPARK1-HT/HT2`、`ANVIL-E1-HT/HT2`、`ANVIL-E2-HT`、`ANVIL-EN1-HT`、`ANVIL-SE1-HT/HT2` [35B MoE]、`ANVIL-SE2-HT/HT2` [26B MoE]）以及直启 Linux 6.6 的 RISC-V 计算机芯片（`HAMMER-S1`、`HAMMER-V5.1`）正依托 `512-MAC` 阵列、8 笔在途 `64-beat` DDR4 连续突发（`12.5–15.0 GB/s`）与 `T=32..64` Prefill 权重复用分块全速推进。

## 实时演示：大模型在板上运行

[**Qwen3-0.6B 板上对话**](demos/qwen3-0.6b-board-chat/README.zh-CN.md)：由 Vulcan 构建的 Qwen3-0.6B（W4G128，全部 28 层）解码器，在 Arria 10 板卡上实时回答十个问题，每个 token 都由 FPGA 生成；演示中的 1,753 个 token 全部与软件参考一致。交付的加速器与参考结果逐位一致，器件解码速度 **89.9 tok/s**（达到板卡 DDR4 带宽的 84.9%）。

[**Gemma-4-E4B 板上对话**](demos/gemma4-e4b-board-chat/README.zh-CN.md)：由 Vulcan 构建的 Gemma-4-E4B（W4G128，全部 42 层，4,096 上下文）解码器，在同一块板卡上实时回答十个问题，每个 token 都由 FPGA 生成；演示中的 2,670 个 token 全部与软件参考一致。交付的加速器与参考结果逐位一致，器件解码速度 **11.6 tok/s**（达到板卡 DDR4 带宽的 84.0%）。

[**Qwen3-4B 推测解码草稿模型**](demos/speculative-drafter-board/README.zh-CN.md)：由 Vulcan 构建的 Qwen3-4B 块草稿模型（W4G128，全部 5 层，每块 16 个 token），运行在同一块板卡上。记录下来的全部 1,447 轮草稿在 23 次运行中逐一重放（共 33,281 轮），每一行输出都与 W4G128 软件参考逐位一致，故意损坏的权重镜像均被检出。用板卡的 4 位权重离线测得每轮产出 **3.2648** 个 token，未量化时为 3.2744（没有可测损失）；短上下文下器件速率为每秒 **11.58 轮**草稿。

## 2. 可复用基础 RTL IP 核目录（`projects/` 与独立仓库）

| IP 核名称 | 微架构特性 | 验证覆盖摘要 |
| :--- | :--- | :--- |
| [**Ready/valid 同步 FIFO**](projects/ready-valid-fifo/) | 参数化深度缓冲、反压控制与同时读写吞吐 | 13 组配置 · 39 轮随机种子 · 82,645 周期 |
| [**多通道描述符 DMA**](projects/multichannel-dma/) | 队列化描述符、轮询仲裁与 32 位突发搬运 | 7 个 RTL 模块 · 9 组配置 · Yosys 综合通过 |
| [**片上报文路由器**](projects/packet-router/) | 存储转发队列、可编程路由表与整包仲裁 | 17 组配置 · 51 轮随机种子 · 110,088 周期 |
| [**多主多体存储仲裁器**](projects/memory-arbiter/) | 多客户端存储体仲裁、响应槽预留与保序提交 | 27 轮随机种子 · 6,624 笔实测事务 |
| [**定点流式信号处理器**](projects/stream-processor/) | 交织三抽头乘累加流水线、饱和/回绕模式与反压 | 27 轮随机种子 · 56,945 周期 |
| [**信用感知赤字轮询调度器**](projects/credit-scheduler/) | 字节代价 DRR 调度、在途信用流控与在线重配置 | 15 轮随机种子 · 145,884 周期 |
| [**带标签乱序完成重排器**](projects/tagged-completion-reorder/) | 代际标签发射、乱序返回与严格按序退休 | 5 个 RTL 模块 · 15 轮随机种子 |
| [**带 SECDED ECC 多体暂存器**](projects/banked-ecc-scratchpad/) | 单错纠正双错检测 ECC 校验码生成、原子字节写与后台巡检 | 定向故障注入 + 随机压力验证 |
| [**流式 LZ4 块解压核**](projects/streaming-lz4-block-decoder/) | 厂商无关流式 LZ4 字面量与重叠历史复制数据通路 | 多语料逐字节黄金一致性验证 |
| [**流式二维双线性图像缩放核**](projects/streaming-bilinear-image-scaler/) | 定点 Q8.8 二维亚像素插值与双行缓存架构 | 多分辨率逐像素黄金比对 |
| [**SABLE 多流可靠链路传输核**](https://github.com/aHappend/sable) | 多流 CRC-32C 成帧、滑动发送窗口与乱序接收重组 | 10 套链路故障注入测试 · 979 行 SV |
| [**64 点流水线定点 FFT**](https://github.com/aHappend/64-point-fft-hardware) | 折叠流式单路径延迟反馈（SDF）基 2 FFT 硬件核 | 频谱逐点精确联合验证 |

---
<p align="center"><sub>作者：<strong>郭苏峰（Sufeng Guo）</strong> · <a href="https://github.com/aHappend/vulcan-showcase">Vulcan 硅片成果总览</a> · <a href="LICENSE">MIT 开源协议</a></sub></p>
