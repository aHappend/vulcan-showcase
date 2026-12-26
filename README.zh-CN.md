<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/logo-dark.svg">
    <img src="brand/logo.svg" width="440" alt="Vulcan">
  </picture>
  <h1>Vulcan 硅片成果总览（Vulcan Silicon Showcase）</h1>
  <p>由 Vulcan 构建的大模型加速器、FPGA 芯片设计与 RTL IP</p>
  <p>
    <img src="https://img.shields.io/badge/FPGA-Intel_Arria_10_GX-0f766e?style=flat-square" alt="FPGA: Intel Arria 10 GX">
    <img src="https://img.shields.io/badge/开源协议-MIT-64748b?style=flat-square" alt="开源协议：MIT">
  </p>
  <p><a href="README.md">English</a> · <strong>简体中文</strong></p>
</div>

---

Vulcan 是一个私有、闭源的 AI 硬件设计引擎，本仓库是它的公开展示页。内容来自两代 Vulcan，另附一组独立 RTL IP 核：

- **1. 板上运行的大模型：** 3 个大模型加速器，用 Vulcan 7 开发版构建（2026 年 12 月）；计算时钟 200 MHz。
- **2. 板上运行的其他设计：** 17 个设计（RISC-V 处理器、压缩、加密、DDR4 流式处理、算术、校验和、纠错与控制逻辑），用 Vulcan 7 开发版构建（DEV 数据）。
- **3. 芯片舰队：** 19 颗芯片，由 Vulcan 3.0 构建，2026 年 11 月发布（时序目标 100 MHz）。
- **4. RTL IP：** 12 个独立 RTL 核。

大模型加速器、第 2 节的设计与芯片舰队使用同一型号的 FPGA 器件：Intel Arria 10 GX `10AX115N3F40E2SG`。









<!-- vulcan9:begin -->
## Vulcan 9 设计（2026 年 12 月）

这一周用 Vulcan 9 下单并结束的 51 个设计，每个设计一页，附 RTL、测试和数字来源。同一个设计下过多次单的，只列最后交付的那次。只统计已经证明的结果：

- **47** 个在板上通过，3 次运行的签名完全一致；
- **47** 个在整片板卡镜像上 4 个角时序全部收敛；
- **9** 个另外做完了 sky130hd 详细布线，DRC 为 0；其中 7 个的交付布线还有 max slew 或 max cap 违例，数量写在各自页面上；
- **3** 个有没达到或没测到的要求，**33** 个交付时还有没抓到的变异体，都在表里和各自页面上写明。

| 设计 | 规模 | Shell | 上板 | 没有达到的 | 有效时间 |
| :--- | :---: | :--- | :--- | :--- | ---: |
| [8b/10b 编解码](designs/enc8b10b/README.zh-CN.md) | 中 | softreg | 1,595/1,595 组 × 3 次，一致 | 10 个变异体没抓到 | 8 小时 47 分 |
| [8×8 二维反 DCT](designs/idct8x8-host/README.zh-CN.md) | 中 | softreg | 60,013/60,013 组 × 3 次，一致 | — | 6 小时 47 分 |
| [AES-128 加密](designs/aes128-enc/README.zh-CN.md) | 中 | softreg | 5,002/5,002 组 × 3 次，一致 | 5 个变异体没抓到 | 10 小时 41 分 |
| [DDR4 流式 int16 点积](designs/ddr-stream/README.zh-CN.md) | 中 | ddr_stream | 21/21 组 × 3 次，一致 | 13 个变异体没抓到 | 3 小时 40 分 |
| [以太网帧检查](designs/eth-frame-check/README.zh-CN.md) | 中 | softreg | 5,000/5,000 组 × 3 次，一致 | 9 个变异体没抓到 | 6 小时 3 分 |
| [机器定时器与中断控制器](designs/irq-ctrl/README.zh-CN.md) | 中 | softreg | 6,000/6,000 组 × 3 次，一致 | 57 个变异体没抓到 | 7 小时 31 分 |
| [RV32IM 执行单元](designs/rv32-exu/README.zh-CN.md) | 中 | softreg | 50,000/50,000 组 × 3 次，一致 | 3 个变异体没抓到 | 6 小时 50 分 |
| [SHA-256 哈希](designs/sha256-host/README.zh-CN.md) | 中 | softreg | 506/506 组 × 3 次，一致 | 23 个变异体没抓到 | 10 小时 17 分 |
| [正弦余弦单元](designs/sincos16/README.zh-CN.md) | 中 | softreg | 65,538/65,538 组 × 3 次，一致 | — | 6 小时 34 分 |
| [SPI 主机控制器](designs/spi-host/README.zh-CN.md) | 中 | softreg | 10,000/10,000 组 × 3 次，一致 | — | 6 小时 8 分 |
| [三相互补 PWM 带死区](designs/pwm3-dt/README.zh-CN.md) | 中 | softreg | 1,001/1,001 组 × 3 次，一致 | — | 6 小时 22 分 |
| [串口帧收发与 CRC 检查](designs/uart-frame/README.zh-CN.md) | 中 | softreg | 48/48 组 × 3 次，一致 | — | 2 小时 10 分 |
| [(72,64) SECDED 纠错](designs/secded64/README.zh-CN.md) | 小 | softreg | 50,000/50,000 组 × 3 次，一致 | 9 个变异体没抓到 | 6 小时 52 分 |
| [16 项带掩码 CAM](designs/cam16/README.zh-CN.md) | 小 | softreg | 32,000/32,000 组 × 3 次，一致 | — | 5 小时 10 分 |
| [16×16 有符号乘法器](designs/mul16s/README.zh-CN.md) | 小 | — | — | — | 4 小时 18 分 |
| [32 位桶形移位器](designs/shifter32/README.zh-CN.md) | 小 | softreg | 14,368/14,368 组 × 3 次，一致 | 4 个变异体没抓到 | 2 小时 42 分 |
| [32 位最大公约数](designs/gcd32/README.zh-CN.md) | 小 | softreg | 50,000/50,000 组 × 3 次，一致 | ASIC_SS；5 个变异体没抓到 | 2 小时 36 分 |
| [四路轮询仲裁器（形式证明）](designs/rr4/README.zh-CN.md) | 小 | — | — | 1 个变异体没抓到 | 23 分 |
| [64 位位运算单元](designs/bitcount/README.zh-CN.md) | 小 | softreg | 30,230/30,230 组 × 3 次，一致 | — | 4 小时 58 分 |
| [64×512 同步 FIFO](designs/sync-fifo/README.zh-CN.md) | 小 | softreg | 6,482/6,482 组 × 3 次，一致 | 2 个变异体没抓到 | 1 小时 50 分 |
| [8 通道 PWM/定时器组](designs/pwm-bank/README.zh-CN.md) | 小 | softreg | 1,040/1,040 组 × 3 次，一致 | 5 个变异体没抓到 | 1 小时 55 分 |
| [8 数排序网络](designs/sort8/README.zh-CN.md) | 小 | softreg | 32,000/32,000 组 × 3 次，一致 | — | 6 小时 7 分 |
| [8 路树形伪 LRU](designs/plru8/README.zh-CN.md) | 小 | softreg | 11,623/11,623 组 × 3 次，一致 | 3 个变异体没抓到 | 2 小时 39 分 |
| [Base64 编解码](designs/base64/README.zh-CN.md) | 小 | softreg | 1,200/1,200 组 × 3 次，一致 | 31 个变异体没抓到 | 2 小时 15 分 |
| [二进制与 BCD 互转](designs/bcd-conv/README.zh-CN.md) | 小 | softreg | 42,919/42,919 组 × 3 次，一致 | — | 6 小时 19 分 |
| [二阶 IIR 滤波器](designs/biquad/README.zh-CN.md) | 小 | softreg | 64/64 组 × 3 次，一致 | 11 个变异体没抓到 | 6 小时 25 分 |
| [字节直方图](designs/histogram/README.zh-CN.md) | 小 | softreg | 14/14 组 × 3 次，一致 | 5 个变异体没抓到 | 6 小时 15 分 |
| [COBS 编解码](designs/cobs/README.zh-CN.md) | 小 | softreg | 3,557/3,557 组 × 3 次，一致 | 16 个变异体没抓到 | 6 小时 20 分 |
| [CRC-32 流式单元](designs/crc32-stream/README.zh-CN.md) | 小 | softreg | 100/100 组 × 3 次，一致 | 4 个变异体没抓到 | 1 小时 34 分 |
| [频率计](designs/freq-meter/README.zh-CN.md) | 小 | softreg | 563/563 组 × 3 次，一致 | — | 6 小时 30 分 |
| [Gray 码转换与计数](designs/gray-conv/README.zh-CN.md) | 小 | softreg | 42,401/42,401 组 × 3 次，一致 | 1 个变异体没抓到 | 4 小时 8 分 |
| [半精度浮点单元](designs/fp16-unit/README.zh-CN.md) | 小 | softreg | 102,717/102,717 组 × 3 次，一致 | 54 个变异体没抓到 | 3 小时 45 分 |
| [8 路 INT8 点积](designs/int8-dot8/README.zh-CN.md) | 小 | softreg | 2,500/2,500 组 × 3 次，一致 | 5 个变异体没抓到 | 8 小时 1 分 |
| [整数开平方](designs/isqrt32/README.zh-CN.md) | 小 | softreg | 62,286/62,286 组 × 3 次，一致 | — | 6 小时 50 分 |
| [机器模式 CSR 与陷阱](designs/csr-m/README.zh-CN.md) | 小 | — | — | 4 个变异体没抓到 | 5 小时 7 分 |
| [曼彻斯特编解码](designs/manchester/README.zh-CN.md) | 小 | softreg | 501/501 组 × 3 次，一致 | 3 个变异体没抓到 | 3 小时 8 分 |
| [滑动平均滤波器](designs/movavg/README.zh-CN.md) | 小 | softreg | 1,220/1,220 组 × 3 次，一致 | 6 个变异体没抓到 | 2 小时 8 分 |
| [乘累加器组](designs/mac-bank/README.zh-CN.md) | 小 | softreg | 10/10 组 × 3 次，一致 | 12 个变异体没抓到 | 5 小时 17 分 |
| [MurmurHash3 哈希](designs/murmur3/README.zh-CN.md) | 小 | softreg | 5,386/5,386 组 × 3 次，一致 | 15 个变异体没抓到 | 1 小时 42 分 |
| [PackBits 行程编解码](designs/packbits/README.zh-CN.md) | 小 | softreg | 1,060/1,060 组 × 3 次，一致 | — | 2 小时 9 分 |
| [PRBS 发生与检查](designs/prbs-gen/README.zh-CN.md) | 小 | softreg | 1,068/1,068 组 × 3 次，一致 | 14 个变异体没抓到 | 2 小时 57 分 |
| [正交编码器接口](designs/quad-dec/README.zh-CN.md) | 小 | softreg | 334/334 组 × 3 次，一致 | — | 2 小时 7 分 |
| [实时时钟与日历](designs/rtc-cal/README.zh-CN.md) | 小 | softreg | 5,105/5,105 组 × 3 次，一致 | — | 4 小时 31 分 |
| [RISC-V M 扩展乘除法单元](designs/muldiv32/README.zh-CN.md) | 小 | softreg | 30,200/30,200 组 × 3 次，一致 | — | 8 小时 18 分 |
| [RISC-V 寄存器堆](designs/regfile32/README.zh-CN.md) | 小 | — | — | FMAX；2 个变异体没抓到 | 6 小时 17 分 |
| [轮询仲裁器](designs/rr-arbiter/README.zh-CN.md) | 小 | softreg | 3,200/3,200 组 × 3 次，一致 | 4 个变异体没抓到 | 1 小时 33 分 |
| [RV32C 压缩指令展开器](designs/rvc-expand/README.zh-CN.md) | 小 | softreg | 65,536/65,536 组 × 3 次，一致 | 26 个变异体没抓到 | 9 小时 27 分 |
| [RV32I ALU](designs/alu32/README.zh-CN.md) | 小 | softreg | 100,000/100,000 组 × 3 次，一致 | ASIC_SS；8 个变异体没抓到 | 10 小时 19 分 |
| [定时器与看门狗](designs/wdt-timer/README.zh-CN.md) | 小 | softreg | 6,524/6,524 组 × 3 次，一致 | — | 5 小时 48 分 |
| [加权轮询仲裁器](designs/wrr-arb/README.zh-CN.md) | 小 | softreg | 304/304 组 × 3 次，一致 | 30 个变异体没抓到 | 1 小时 41 分 |
| [XTEA 分组密码](designs/xtea/README.zh-CN.md) | 小 | softreg | 40,020/40,020 组 × 3 次，一致 | — | 5 小时 20 分 |

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
<!-- vulcan9:end -->

## 最新进展（2026 年 12 月）

用 Vulcan 7 开发版最新一代，12 个设计通过了上板验证（DEV 数据：开发运行，不是评测结果）：6 个新设计，以及 6 个重新构建的早期设计。每个设计都在完整板上镜像中通过了四角布局布线后时序收敛，所有上板检查在 3 次重复运行中均全部通过，12 次运行中有 10 次无需任何人工参与。

- **新增：** [RV64IM 处理器](designs/rv64im-processor/README.zh-CN.md)，从 DDR4 运行 GCC 编译的 RISC-V 程序；51,893/51,893 项上板检查通过；插入排序每周期 0.67 条指令（37.98 M 个周期，界限 42.17 M）。
- **新增：** [LZ4 块解码器](designs/lz4-block-decoder/README.zh-CN.md)，批量解码 LZ4 块并精确报告错误；407/407 项上板检查通过；8 MiB 随机数据上每周期解码 7.76 字节（界限 ≥ 2）。
- **新增：** [AES-128-GCM 记录引擎](designs/aes-gcm-records/README.zh-CN.md)，封装并打开带 CRC-32C 校验的认证记录；1,829/1,829 项上板检查通过；封装 128 KiB 用 17,761 个周期（界限 ≤ 36,864）。
- **新增：** [掩码模式搜索](designs/masked-pattern-search/README.zh-CN.md)，在 DDR4 中查找 1–16 字节掩码模式的所有匹配；450/450 项上板检查通过；搜索 32 MiB 用 1.31 ms，达到 DDR4 峰值的 75%（界限 50%）。
- **新增：** [I2C 总线监视器](designs/i2c-bus-monitor/README.zh-CN.md)，根据线采样解码并记录 I2C 总线事件；18,646/18,646 项上板检查通过。
- **新增：** [(72,64) SECDED 编解码器](designs/secded-72-64/README.zh-CN.md)，编码、纠正单比特错误并检测双比特错误；16,751/16,751 项上板检查通过。
- **用最新一代重新构建：** [W4G128 GEMV](designs/w4g128-gemv/README.zh-CN.md) · [CRC-32 / CRC-64 引擎](designs/crc-ddr4-ranges/README.zh-CN.md) · [256 位乘法器](designs/mul256-ddr4-arrays/README.zh-CN.md) · [PCIe 流控信用](designs/pcie-flow-control-credits/README.zh-CN.md) · [INT8 点积单元](designs/int8-dot4/README.zh-CN.md) · [DDR4 读回与地址探测](designs/ddr4-readback-checksum/README.zh-CN.md)。每个页面新增“新一代引擎结果”一节，新数据与早期结果并列。

## 1. 板上运行的大模型

| 演示 | 在 FPGA 上运行 | 上板验证 | 器件速率 |
| :--- | :--- | :--- | :--- |
| [Qwen3-0.6B 板上对话](demos/qwen3-0.6b-board-chat/README.zh-CN.md) | Qwen3-0.6B 解码器，全部 28 层 | 在板上测试套件中与软件参考逐位一致；演示：10 个问题，1,753 个 token 全部一致 | 89.9 tok/s（达到板卡 DDR4 带宽的 84.9%） |
| [Gemma-4-E4B 板上对话](demos/gemma4-e4b-board-chat/README.zh-CN.md) | Gemma-4-E4B 解码器，全部 42 层 | 在板上测试套件中与软件参考逐位一致；演示：10 个问题，2,670 个 token 全部一致 | 11.6 tok/s（达到板卡 DDR4 带宽的 84.0%） |
| [Qwen3-4B 推测解码草稿模型](demos/speculative-drafter-board/README.zh-CN.md) | Qwen3-4B 的块草稿模型，全部 5 层，每块 16 个 token | 记录下来的全部 1,447 轮草稿在 23 次运行中逐一重放（共 33,281 轮），每一行输出都与 W4G128 软件参考逐位一致；故意损坏的权重镜像均被检出 | 短上下文下每秒 11.58 轮草稿 |

## 2. 板上运行的其他设计

17 个设计，用 Vulcan 7 开发版构建（DEV 数据：开发阶段的结果，不是评测结果），在同一块 FPGA 板上运行。每个设计都在完整板上镜像中通过了四角布局布线后时序收敛，所有上板检查在 3 次重复运行中均全部通过。最后 6 行是 2026 年 12 月用最新一代构建的新设计；另有 6 个早期设计也用最新一代重新构建（见“最新进展”）。

| 设计 | 功能 | 时钟 | 上板验证 | 实测与界限 |
| :--- | :--- | :--- | :--- | :--- |
| [W4G128 GEMV](designs/w4g128-gemv/README.zh-CN.md) | 面向 Qwen3-0.6B 规模层的 W4G128 矩阵-向量乘 | 200 MHz | 22 个作业 × 3 次运行 · 205/205 项检查 · 0 处不一致 | 29.53 GB/s（DDR4 峰值的 86.5%），界限 ≥ 17.07 GB/s |
| [INT8 点积单元](designs/int8-dot4/README.zh-CN.md) | 4 路有符号 INT8 点积，64 位累加器 | 100 MHz | 25 个向量 × 3 次运行 · 75/75 项检查 · 0 处不一致 | — |
| [DDR4 读回与地址探测](designs/ddr4-readback-checksum/README.zh-CN.md) | DDR4 通路检查：行校验和与各通道容量探测 | 200 MHz | 37 个作业 × 3 次运行 · 294/294 项检查 · 0 处不一致 | — |
| [CRC-32 / CRC-64 引擎](designs/crc-ddr4-ranges/README.zh-CN.md) | 对任意 DDR4 字节区间计算 CRC-32/ISO-HDLC、CRC-32/BZIP2 与 CRC-64/XZ | 200 MHz | 1,216 个作业 × 3 次运行 · 4,853/4,853 项检查 · 0 处不一致 | 25.59 GB/s（DDR4 峰值的 75.0%），界限 ≥ 17.07 GB/s |
| [256 位乘法器](designs/mul256-ddr4-arrays/README.zh-CN.md) | 精确的 256 × 256 → 512 位乘积，无符号或有符号 | 200 MHz | 33 个作业 × 3 次运行 · 199/199 项检查 · 0 处不一致 | 262,243 个周期，界限 ≤ 655,360 |
| [Adler-32 / Fletcher-32](designs/adler-fletcher-checksums/README.zh-CN.md) | 对流式写入的消息计算 Adler-32（RFC 1950）与 Fletcher-32 | 100 MHz | 579 个向量 × 3 次运行 · 3,448/3,448 项检查 · 0 处不一致 | — |
| [PCIe 流控信用](designs/pcie-flow-control-credits/README.zh-CN.md) | 针对 posted、non-posted 与 completion TLP 的 PCIe 发送端流控信用 | 100 MHz | 3,740 个向量 × 3 次运行 · 33,963/33,963 项检查 · 0 处不一致 | — |
| [LRU 标签目录](designs/lru-tag-directory/README.zh-CN.md) | 全相联 16 项 64 位标签目录，严格 LRU 顺序 | 100 MHz | 94 个向量 × 3 次运行 · 5,165/5,165 项检查 · 0 处不一致 | — |
| [防重放窗口](designs/anti-replay-windows/README.zh-CN.md) | 4 个 IPsec 风格的 64 位序列号防重放窗口 | 100 MHz | 8,752 个向量 × 3 次运行 · 52,208/52,208 项检查 · 0 处不一致 | — |
| [饱和 INT16 ALU](designs/saturating-int16-alu/README.zh-CN.md) | 带饱和与舍入运算的 4 路 16 位 SIMD ALU | 100 MHz | 378 个向量 × 3 次运行 · 5,605/5,605 项检查 · 0 处不一致 | — |
| [共享缓冲队列](designs/shared-buffer-queues/README.zh-CN.md) | 4 个 FIFO 队列共享一个 64 项缓冲区，带预留与上限 | 100 MHz | 5,418 个向量 × 3 次运行 · 70,965/70,965 项检查 · 0 处不一致 | — |
| [RV64IM 处理器](designs/rv64im-processor/README.zh-CN.md) | 运行主机载入程序的 RV64IM RISC-V 内核（程序在 DDR4 中） | 200 MHz | 1,166 个作业 × 3 次运行 · 51,893/51,893 项检查 · 0 处不一致 | 37,981,802 个周期，界限 ≤ 42,165,536（插入排序） |
| [LZ4 块解码器](designs/lz4-block-decoder/README.zh-CN.md) | 带精确错误报告的原始 LZ4 块批量解码 | 200 MHz | 45 个作业 × 3 次运行 · 407/407 项检查 · 0 处不一致 | 1,081,602 个周期，界限 ≤ 4,198,400（8 MiB 随机块） |
| [AES-128-GCM 记录引擎](designs/aes-gcm-records/README.zh-CN.md) | 自描述记录的 AES-128-GCM 封装与打开，附 CRC-32C 校验 | 200 MHz | 356 个作业 × 3 次运行 · 1,829/1,829 项检查 · 0 处不一致 | 17,761 个周期，界限 ≤ 36,864（封装 128 KiB） |
| [掩码模式搜索](designs/masked-pattern-search/README.zh-CN.md) | 在 DDR4 缓冲区中查找 1–16 字节掩码模式的所有出现位置 | 200 MHz | 67 个作业 × 3 次运行 · 450/450 项检查 · 0 处不一致 | 262,278.5 个周期，界限 ≤ 393,216（32 MiB） |
| [I2C 总线监视器](designs/i2c-bus-monitor/README.zh-CN.md) | 根据主机写入的线采样解码 I2C 总线并记录事件 | 100 MHz | 2,250 个向量 × 3 次运行 · 18,646/18,646 项检查 · 0 处不一致 | — |
| [(72,64) SECDED 编解码器](designs/secded-72-64/README.zh-CN.md) | (72,64) 扩展汉明码编码、单错纠正、双错检测 | 100 MHz | 4,527 个向量 × 3 次运行 · 16,751/16,751 项检查 · 0 处不一致 | — |

## 3. 芯片舰队

下表全部芯片均已在完整 PCIe Gen3x8 + DDR4-2133 平台外壳（`10AX115N3F40E2SG`，全片 95 个活动时钟域闭合）内通过 **Quartus Prime 17.1 四温度电压角布局布线后静态时序签核** 与 **物理板卡硬件在环逐字节实测**。下方所有公开芯片包均完整提供可综合 SystemVerilog RTL 源码、自检验证平台、四角静态时序签核凭证、PCIe Gen3x8 + DDR4-2133 物理板卡上板实测记录、同口径 CPU/GPU 基准对比及完整工程签核报告（`REPORT.pdf`）。

| 芯片 | 家族 | 微架构与数据通路 | 核心最高主频（100 MHz 目标） | 含外壳整芯片资源占用 | 板卡 HIL | 报告 |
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

**家族仓库：** <a href="https://github.com/aHappend/anvil-q">Anvil-Q (LLM)</a> · <a href="https://github.com/aHappend/bellows-l">Bellows-L</a> · <a href="https://github.com/aHappend/billet-f">Billet-F</a> · <a href="https://github.com/aHappend/billet-t">Billet-T</a> · <a href="https://github.com/aHappend/crucible-g">Crucible-G</a> · <a href="https://github.com/aHappend/furnace-x">Furnace-X</a> · <a href="https://github.com/aHappend/hammer-v">Hammer-V</a> · <a href="https://github.com/aHappend/rivet-a">Rivet-A</a> · <a href="https://github.com/aHappend/rivet-h">Rivet-H</a> · <a href="https://github.com/aHappend/swage-s">Swage-S</a> · <a href="https://github.com/aHappend/sable">SABLE</a>

**其他家族仓库（归档源码，未列芯片）：** <a href="https://github.com/aHappend/anvil-e">Anvil-E (编码器)</a> · <a href="https://github.com/aHappend/anvil-en">Anvil-EN (Gemma)</a> · <a href="https://github.com/aHappend/anvil-d">Anvil-D (MLA/MoE)</a> · <a href="https://github.com/aHappend/anvil-qn">Anvil-QN (Qwen3)</a> · <a href="https://github.com/aHappend/bellows-n">Bellows-N</a>

## 4. RTL IP

| IP 核 | 特性 | 验证 |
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
