<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo-dark.svg">
    <img src="brand/logo.svg" width="440" alt="Vulcan">
  </picture>
  <h1>Vulcan 硬件芯片与开源 RTL 成果总览</h1>
  <p><strong>Intel Arria 10 GX 全壳物理上板芯片舰队（PCIe Gen3x8 + DDR4 HIL）与可复用基础 RTL IP 库</strong></p>
  <p>
    <img src="https://img.shields.io/badge/3.0_真板实测芯片-9_大家族_11_颗完结芯片-0f766e?style=flat-square" alt="Verified">
    <img src="https://img.shields.io/badge/目标_FPGA-Intel_Arria_10_GX_(10AX115N3F40E2SG)-0f766e?style=flat-square" alt="FPGA">
    <img src="https://img.shields.io/badge/全壳静态时序-四温度角_100_MHz%2B_全部闭合-1d4ed8?style=flat-square" alt="STA">
    <img src="https://img.shields.io/badge/基础_RTL_IP-12_款独立自检核心-334155?style=flat-square" alt="IPs">
    <img src="https://img.shields.io/badge/开源协议-MIT-64748b?style=flat-square" alt="License">
  </p>
  <p>
    <a href="https://github.com/aHappend/vulcan-showcase"><strong>Vulcan 总览</strong></a> · <a href="https://github.com/aHappend/bellows-l">Bellows-L (LZ4)</a> · <a href="https://github.com/aHappend/billet-t">Billet-T (FFT)</a> · <a href="https://github.com/aHappend/billet-f">Billet-F (FIR)</a> · <a href="https://github.com/aHappend/crucible-g">Crucible-G (3D)</a> · <a href="https://github.com/aHappend/furnace-x">Furnace-X (DMA/CRC)</a> · <a href="https://github.com/aHappend/hammer-v">Hammer-V (RISC-V)</a> · <a href="https://github.com/aHappend/rivet-a">Rivet-A (AES-GCM)</a> · <a href="https://github.com/aHappend/rivet-h">Rivet-H (SHA-256)</a> · <a href="https://github.com/aHappend/swage-s">Swage-S (ISP)</a> · <a href="https://github.com/aHappend/sable">SABLE</a> · <a href="README.md"><strong>English</strong></a>
  </p>
</div>

---

**Vulcan Silicon Showcase** 是基于 **Vulcan** 工程体系研发的公开芯片家族与独立 RTL IP 总导航库。Vulcan 核心框架保持私有闭源；下方所有公开芯片项目均提供结构整洁的可综合 SystemVerilog 源码、自检仿真与故障注入测试、全壳静态时序回执、物理板卡上板记录、同口径 CPU/GPU 对标数据及正式工程报告（`REPORT.pdf`）。

## 一、Vulcan 3.0 物理上板芯片舰队（`Intel Arria 10 GX` 全平台外壳签核）

下表全部 **11 颗 3.0 芯片**均已在完整 PCIe Gen3x8 + DDR4-2133 平台外壳（`10AX115N3F40E2SG`，Quartus Prime `17.1.0` 全部 95 个活动时钟域四温度角闭合）下通过布局布线、**物理板卡真实上板（`board_hil`）** 以及同机 **`AMD EPYC 7662` CPU + `NVIDIA Tesla V100` GPU** 同口径实测对比：

| 芯片代号 | 所属家族库 | 微架构与数据通路范围 | 主核 `Fmax`（目标 `100 MHz`） | 含外壳整芯片资源占用 | 物理板卡 HIL | 工程报告 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| [**`BELLOWS-L1`**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-l1/README.zh-CN.md) | [`bellows-l`](https://github.com/aHappend/bellows-l/blob/main/README.zh-CN.md) | 流式 LZ4 块解压引擎 · 64 KiB 环形历史窗口 SRAM、重叠游程高速复制状态机与 DDR4 突发 DMA | **`133.71 MHz`**（`+2.521 ns`） | `43,780 (10%)` ALMs · `1` DSP · `206` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-l1/REPORT.pdf) |
| [**`BELLOWS-L2`**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-l2/README.zh-CN.md) | [`bellows-l`](https://github.com/aHappend/bellows-l/blob/main/README.zh-CN.md) | 全双工 LZ4 硬件压缩 + 解压引擎 · 片上哈希最长匹配查找器、字面量缓冲与序列发射器 | **`112.70 MHz`**（`+1.127 ns`） | `46,320 (11%)` ALMs · `1` DSP · `345` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/bellows-l/blob/main/chips/bellows-l2/REPORT.pdf) |
| [**`BILLET-F1`**](https://github.com/aHappend/billet-f/blob/main/chips/billet-f1/README.zh-CN.md) | [`billet-f`](https://github.com/aHappend/billet-f/blob/main/README.zh-CN.md) | 可编程定点多抽头 FIR 数字滤波器 · 双体系数 SRAM、舍入饱和乘累加流水线与 DDR4 流桥接 | **`116.85 MHz`**（`+1.442 ns`） | `42,833 (10%)` ALMs · `2` DSP · `174` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/billet-f/blob/main/chips/billet-f1/REPORT.pdf) |
| [**`BILLET-T1`**](https://github.com/aHappend/billet-t/blob/main/chips/billet-t1/README.zh-CN.md) | [`billet-t`](https://github.com/aHappend/billet-t/blob/main/README.zh-CN.md) | 256 点定点基-2 复数 FFT 引擎 · 乒乓双缓冲帧 SRAM、位反转寻址与旋转因子蝶形流水线 | **`132.96 MHz`**（`+2.479 ns`） | `42,643 (10%)` ALMs · `3` DSP · `189` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/billet-t/blob/main/chips/billet-t1/REPORT.pdf) |
| [**`CRUCIBLE-G1`**](https://github.com/aHappend/crucible-g/blob/main/chips/crucible-g1/README.zh-CN.md) | [`crucible-g`](https://github.com/aHappend/crucible-g/blob/main/README.zh-CN.md) | 定点 3D 几何变换与三角形光栅化器 · 四通道点积变换、裁剪器、硬件透视除法投影与帧缓冲 DMA | **`119.56 MHz`**（`+1.636 ns`） | `48,091 (11%)` ALMs · `21` DSP · `183` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/crucible-g/blob/main/chips/crucible-g1/REPORT.pdf) |
| [**`FURNACE-X1`**](https://github.com/aHappend/furnace-x/blob/main/chips/furnace-x1/README.zh-CN.md) | [`furnace-x`](https://github.com/aHappend/furnace-x/blob/main/README.zh-CN.md) | 宽拍流式 CRC-32C 与 DMA 卸载引擎 · 并行线性拍级/尾字节 CRC 流水线、包累加器与 DDR4 邮箱桥 | **`126.37 MHz`**（`+2.087 ns`） | `53,787 (13%)` ALMs · `1` DSP · `174` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/furnace-x/blob/main/chips/furnace-x1/REPORT.pdf) |
| [**`HAMMER-V1`**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v1/README.zh-CN.md) | [`hammer-v`](https://github.com/aHappend/hammer-v/blob/main/README.zh-CN.md) | 五级流水线 RV32IM 处理器核 · 动态分支预测、全旁路冒险前递、硬件乘除法器与 AXI-Lite/DDR4 DMA | **`103.63 MHz`**（`+0.350 ns`） | `48,487 (11%)` ALMs · `1` DSP · `267` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v1/REPORT.pdf) |
| [**`HAMMER-V2`**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v2/README.zh-CN.md) | [`hammer-v`](https://github.com/aHappend/hammer-v/blob/main/README.zh-CN.md) | RV32IMA + 机器态 CSR/Trap 处理器 · 独立指令/数据缓存、硬件原子指令单元、CLINT 中断器与 DDR4 桥接 | **`106.95 MHz`**（`+0.650 ns`） | `56,831 (13%)` ALMs · `1` DSP · `248` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/hammer-v/blob/main/chips/hammer-v2/REPORT.pdf) |
| [**`RIVET-A1`**](https://github.com/aHappend/rivet-a/blob/main/chips/rivet-a1/README.zh-CN.md) | [`rivet-a`](https://github.com/aHappend/rivet-a/blob/main/README.zh-CN.md) | 流式 AES-128-GCM 认证加密引擎 · 密钥扩展、CTR 密钥流生成、GF(2^128) GHASH 认证与 DDR4 DMA | **`131.25 MHz`**（`+2.381 ns`） | `45,528 (11%)` ALMs · `1` DSP · `174` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/rivet-a/blob/main/chips/rivet-a1/REPORT.pdf) |
| [**`RIVET-H1`**](https://github.com/aHappend/rivet-h/blob/main/chips/rivet-h1/README.zh-CN.md) | [`rivet-h`](https://github.com/aHappend/rivet-h/blob/main/README.zh-CN.md) | 流式 FIPS 180-4 SHA-256 硬件摘要引擎 · 自动位填充与长度追加、64 轮消息调度压缩与跨时钟域 DDR4 桥 | **`126.57 MHz`**（`+2.099 ns`） | `43,229 (10%)` ALMs · `1` DSP · `174` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/rivet-h/blob/main/chips/rivet-h1/REPORT.pdf) |
| [**`SWAGE-S1`**](https://github.com/aHappend/swage-s/blob/main/chips/swage-s1/README.zh-CN.md) | [`swage-s`](https://github.com/aHappend/swage-s/blob/main/README.zh-CN.md) | 流式二维双线性图像缩放器 · Q8.8 亚像素相位生成、双行缓冲 SRAM、DSP 插值器与分槽 DDR4 DMA | **`135.65 MHz`**（`+2.628 ns`） | `43,714 (10%)` ALMs · `7` DSP · `207` M20K | **实测通过** | [**PDF**](https://github.com/aHappend/swage-s/blob/main/chips/swage-s1/REPORT.pdf) |

> **在研 3.0 舰队进展：** 多代演进子芯片（`FURNACE-X3`、`HAMMER-V3..V5`、`RIVET-H2`）以及满血全模型 **Anvil 3.0 大模型/编码器加速主线**（`ANVIL-Q1`、`ANVIL-E1`、`ANVIL-DSPARK1`）正在持续执行全模型周期精确仿真、全壳静态时序与物理上板签核，完结后将按同一标准同步更新。

## 二、可复用基础数据通路与互连 IP 库（`projects/` 及独立模块库）

无厂商硬核依赖、附带多随机种子回归与综合检查的通用 SystemVerilog 硬件模块：

| IP 核名称 | 微架构特性 | 验证规模 |
| :--- | :--- | :--- |
| [**Ready/valid FIFO**](projects/ready-valid-fifo/) | 参数化深度缓冲、反压流控、单周期同时入队出队 | 13 组配置 · 39 轮随机种子 · 82,645 周期 |
| [**Multi-channel DMA**](projects/multichannel-dma/) | 描述符队列、轮询仲裁、32 位缓冲传输与中断管理 | 7 个 RTL 模块 · 9 组配置 · Yosys 零锁存器 |
| [**Packet router**](projects/packet-router/) | 存储转发队列、可配置路由表、整包无损仲裁 | 17 组配置 · 51 轮随机种子 · 110,088 周期 |
| [**Memory fabric arbiter**](projects/memory-arbiter/) | 多客户端多体仲裁、预留响应槽、按序退役 | 27 轮随机种子 · 6,624 笔实测事务 |
| [**Fixed-point stream processor**](projects/stream-processor/) | 交织三抽头定点流水线、饱和/截断模式与反压 | 27 轮随机种子 · 56,945 周期 |
| [**Credit-aware deficit scheduler**](projects/credit-scheduler/) | 字节代价赤字轮询（DRR）、信用流控与在线重配 | 15 轮随机种子 · 145,884 周期 |
| [**Tagged completion reorder**](projects/tagged-completion-reorder/) | 代际标签发射、乱序完成重排、按客户端保序退役 | 5 个 RTL 模块 · 15 轮随机种子 |
| [**Banked ECC scratchpad**](projects/banked-ecc-scratchpad/) | 多体片上 SRAM 控制器，支持 SECDED 单错纠正双错检测 | 定向与随机单/双比特故障注入验证 |
| [**Streaming LZ4 block decoder**](projects/streaming-lz4-block-decoder/) | 独立无厂商依赖的流式 LZ4 字面量与历史窗口解压核 | 多语料逐字节黄金对拍 |
| [**Streaming bilinear image scaler**](projects/streaming-bilinear-image-scaler/) | 独立 Q8.8 定点双线性二维图像缩放流水线 | 多分辨率黄金参考对拍 |
| [**SABLE 可靠多流链路引擎**](https://github.com/aHappend/sable/blob/main/README.zh-CN.md) | 多流 CRC-32C 成帧、滑动窗口发送与乱序接收重排 | 10 套故障注入测试集 · 979 行 SV |
| [**64 点流水线 FFT 硬件核**](https://github.com/aHappend/64-point-fft-hardware/blob/main/README.zh-CN.md) | 独立 64 点定点快速傅里叶变换硬件实现与测试平台 | 频域逐点精确验证 |
