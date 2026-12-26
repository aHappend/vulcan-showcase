# 32 位最大公约数

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261226-0f61bc`，2026-12-26 结束。** 下面的数字都取自这张订单的报告，没有估算。

在限定拍数内求两个 32 位数的最大公约数。

## 结果

| 项目 | 数值 |
|---|---|
| 器件 | Intel Arria 10 GX `10AX115N3F40E2SG`，softreg shell |
| 上板 | 50,000 / 50,000 组向量通过，跑了 3 次，3 次结果一致 |
| FPGA | 166.9 ALM · 0 M20K · 0 DSP |
| 时序 | 4 个角全部收敛（100 MHz）；本设计路径建立余量 +5.471 ns |
| ASIC | sky130hd，tt 角，时钟 6.666 ns：fmax 175.4 MHz · 12,271 µm² · 1,284 个单元 · 1.84 mW；交付布线有 max slew 违例 97 处、max cap 违例 2 处 |
| 变异测试 | 99 个变异体，抓到 94 个；交付时 5 个没抓到。Lead 读了 diff，判为全部等价，没有运行证明。 |
| RTL | 1 个文件，162 行 |
| 用时 | 有效 2 小时 36 分（墙钟 3 小时 13 分） |

## 没有达到的

- ASIC_SS（非核心）未达标：worst_setup_slack_ns = -4.679，要求 >= 0；该角 fmax 88.1 MHz
- 变异测试：交付时 5 个变异体没抓到。Lead 读了 diff，判为全部等价，没有运行证明。

## FPGA 时序（整片镜像，4 个角，950 mV）

| 角 | 建立 | 保持 | 恢复 | 移除 |
|---|---:|---:|---:|---:|
| 慢速，100 °C | +0.152 ns | +0.039 ns | +0.400 ns | +0.254 ns |
| 慢速，0 °C | +0.105 ns | +0.017 ns | +0.538 ns | +0.252 ns |
| 快速，100 °C | +0.155 ns | +0.012 ns | +0.955 ns | +0.160 ns |
| 快速，0 °C | +0.173 ns | +0.010 ns | +1.193 ns | +0.142 ns |

本设计自身路径：建立 +5.471 ns，保持 +0.019 ns。整片最差余量包括 shell。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| FUNC | 是 | simulate.random_ops:FUNC >= 100000（固定） | 已证明 |
| CYCLES | 是 | 由对应测试证明 | 已证明 |
| BOUND | 是 | simulate.max_cycles:BOUND <= 70（固定） | 已证明 |
| REGS | 是 | 由对应测试证明 | 已证明 |
| LINT |  | lint.errors == 0 | 已证明 |
| REPLAY |  | board_replay.vector_groups_not_passed == 0，在 longspeak-a10 上 | 已证明 |
| BOARD | 是 | board.vector_groups_not_passed == 0，在 longspeak-a10 上；观测到 deterministic false 的运行不算数（它的事实只对那次运行成立） | 已证明 |
| BOARD_COUNT | 是 | board_check.vector_groups >= 50000（固定），在 longspeak-a10 上 | 已证明 |
| FPGA_SETUP | 是 | full_build.worst_setup_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| FPGA_HOLD | 是 | full_build.worst_hold_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| FPGA_RECOVERY | 是 | full_build.worst_recovery_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| FPGA_REMOVAL | 是 | full_build.worst_removal_slack_ns >= 0（固定），在 longspeak-a10 上；seed, fitter_effort 取什么值都算：工单交付其中一次运行，即选中的那次 | 已证明 |
| ASIC_SETUP | 是 | asic_flow.worst_setup_slack_ns >= 0（固定），条件 clocks {"clk": 6.666}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_HOLD | 是 | asic_flow.worst_hold_slack_ns >= 0（固定），条件 clocks {"clk": 6.666}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_DRC | 是 | asic_flow.drc_violations == 0，条件 clocks {"clk": 6.666}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_AREA | 是 | asic_flow.area_um2 > 0（固定），条件 clocks {"clk": 6.666}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_POWER_VL | 是 | asic_flow.power_total_w > 0（固定），条件 clocks {"clk": 6.666}; corner "tt"; route "detailed"，在 sky130hd 上 | 已证明 |
| ASIC_POWER | 是 | asic_power.energy_per_gcd_ops_j > 0（固定），在 sky130hd 上 | 已证明 |
| ASIC_SS |  | asic_sta.worst_setup_slack_ns >= 0（固定），条件 corner "ss"，在 sky130hd 上 | 未达标 |

<details><summary>合同要求原文</summary>

- **FUNC**：在仿真中经寄存器总线驱动顶层 gcd32：写入两个 32 位无符号数并启动，等完成后读回的结果与 Python 的 math.gcd 相同（gcd(0, x) = x，gcd(0, 0) = 0）。用例包括至少 10 万组随机数，以及 0、1、两数相等、互质、2 的幂、最大值 0xFFFFFFFF 这几类边界。测试把实际核对的随机组数记进 METRICS 的 random_ops，只有测试全部通过时这个数才作数。
- **CYCLES**：主机读回的 CYCLES 寄存器值，等于本次运算从启动被接受到完成置位用掉的时钟拍数（按“Conventions:”计数）。测试从总线外部逐拍独立计数，对每组运算核对。
- **BOUND**：每次运算从启动被接受到完成置位不超过 70 拍。测试覆盖随机数、边界值和按算法构造的最坏输入，把测到的最大拍数记进 METRICS 的 max_cycles。
- **REGS**：spec 里的寄存器表在仿真中全部成立：复位值正确；操作数可以回读；STATUS 的 busy 和 done 符合定义，包括写启动后紧接着的读就能看到 done=0、busy=1；运算期间收到的启动命令被忽略；运算期间改写操作数不影响本次结果。
- **LINT**：rtl/ 经 lint 没有错误。
- **REPLAY**：上板向量在 board_replay 中对 RTL 全部组通过（包括写后紧接着访问的节奏）。
- **BOARD**：在 LongsPeak 板 softreg shell 上跑上板向量，全部组通过。每组写两个数、启动、轮询完成，然后读回结果和拍数：结果与 math.gcd 相同，拍数不超过 70，并与 spec 给出的逐组拍数一致。
- **BOARD_COUNT**：上板向量文件共不少于 50,000 组，含全部边界类（0、1、两数相等、互质、2 的幂、最大值），其余为随机数；spec 规定每组恰好一次运算。
- **FPGA_SETUP**：全编译在 shell 的 100 MHz 时钟下，四个签核角的建立时间都收敛。
- **FPGA_HOLD**：全编译在 shell 的 100 MHz 时钟下，四个签核角的保持时间都收敛。
- **FPGA_RECOVERY**：全编译四个签核角的恢复时间（recovery）都收敛。
- **FPGA_REMOVAL**：全编译四个签核角的移除时间（removal）都收敛。
- **ASIC_SETUP**：同一份 RTL 在 sky130hd 上综合、布局并详细布线，在 tt 角下以 6.666 ns（150 MHz）时钟建立时间收敛。
- **ASIC_HOLD**：该版图在同样条件下保持时间也收敛。
- **ASIC_DRC**：该版图详细布线后没有设计规则违例。
- **ASIC_AREA**：报告交付版图的面积（单元面积，以及核心和裸片面积）。用户没有给面积目标，这一条只要求量到并写进报告。
- **ASIC_POWER_VL**：报告交付版图在 150 MHz、tt 角下的无向量功耗估计。
- **ASIC_POWER**：报告交付版图在真实负载下的功耗和每次 GCD 的能量。负载是测试 test_asic_power：在 150 MHz 时钟下经总线连续做随机 GCD，每次都核对结果，并把完成的运算数记进 METRICS 的 gcd_ops。用布线后的门级网表仿真只跑这一个测试得到翻转率，再由 asic_power 在这个测试的窗口上计算。
- **ASIC_SS**：同一份交付版图用 asic_sta 在 ss 角（100°C，1.60 V）下按 6.666 ns 定时，报告建立余量和 Fmax。这是非核心要求：ss 下不收敛时，这一条判为未达标，余量和 Fmax 照实写进报告，订单照样交付。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：5 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：1 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
