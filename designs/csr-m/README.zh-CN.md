# 机器模式 CSR 与陷阱

[English](README.md) · [返回总览](../../README.md)

> **Vulcan 9 订单 `20261225-2944f0`，2026-12-25 结束。** 下面的数字都取自这张订单的报告，没有估算。

RISC-V 机器模式 CSR 与陷阱进出，经仿真和形式验证。

## 结果

| 项目 | 数值 |
|---|---|
| 上板 | 不在范围内（本单只到 simulation） |
| 变异测试 | 158 个变异体，抓到 154 个；交付时 4 个没抓到。四个都把 ID 寄存器的读地址改成相邻地址，在默认参数（ID 全为 0）下与原设计等价。根据 diff 判断，没有运行证明。 |
| RTL | 1 个文件，179 行 |
| 用时 | 有效 5 小时 7 分（墙钟 6 小时 54 分） |

## 没有达到的

- 合同里的每条要求都已证明。
- 变异测试：交付时 4 个变异体没抓到。四个都把 ID 寄存器的读地址改成相邻地址，在默认参数（ID 全为 0）下与原设计等价。根据 diff 判断，没有运行证明。

## 合同要求

| 编号 | 核心 | 检查 | 状态 |
|---|:---:|---|---|
| CSR_MAP | 是 | 由对应测试证明 | 已证明 |
| CSR_OPS | 是 | 由对应测试证明 | 已证明 |
| CSR_ILLEGAL | 是 | 由对应测试证明 | 已证明 |
| TRAP_ENTRY | 是 | 由对应测试证明 | 已证明 |
| IRQ_ACCEPT | 是 | 由对应测试证明 | 已证明 |
| MTVEC_VECTOR | 是 | 由对应测试证明 | 已证明 |
| MRET | 是 | 由对应测试证明 | 已证明 |
| COUNTERS | 是 | 由对应测试证明 | 已证明 |
| EN_HOLD | 是 | 由对应测试证明 | 已证明 |
| FV_TRAP_MIE | 是 | formal.task:FV_TRAP_MIE == 'pass' | 已证明 |
| FV_MRET_MIE | 是 | formal.task:FV_MRET_MIE == 'pass' | 已证明 |
| FV_MEPC_ALIGN | 是 | formal.task:FV_MEPC_ALIGN == 'pass' | 已证明 |
| FV_IRQ | 是 | formal.task:FV_IRQ == 'pass' | 已证明 |
| FV_NO_WRITE | 是 | formal.task:FV_NO_WRITE == 'pass' | 已证明 |
| LINT | 是 | lint.errors == 0 | 已证明 |
| LINT_WARN |  | lint.warnings == 0 | 已证明 |

<details><summary>合同要求原文</summary>

- **CSR_MAP**：每个已实现 CSR 的复位值、可写位和只读位都符合本合同的约定；约定以特权规范 1.12 为准，偏离之处列在假设里。涉及的 CSR 如下：mstatus 的 MIE、MPIE 可写，MPP 恒读 11；misa 恒读 0x40001104，写入合法但被忽略；mie、mip；mtvec 的 BASE 和 MODE（0 直接，1 向量）；mscratch、mepc、mcause、mtval；mstatush 读 0；mconfigptr 读 0；mvendorid、marchid、mimpid、mhartid 读参数值。
- **CSR_OPS**：CSRRW、CSRRS、CSRRC 及其立即数形式按 Zicsr 语义执行：读出的是指令执行前的值；CSRRW 总是写；CSRRS/CSRRC 在 rs1=x0 或 uimm=0 时不写，所以访问只读 CSR 也合法。
- **CSR_ILLEGAL**：以下三种情况报非法指令：访问未实现的 CSR 地址；对只读地址（addr[11:10]=11，如 mvendorid、mhartid、cycle）做会写的操作；csr_op 为 00。报非法时不写任何 CSR：mcycle 和 minstret 照常计数，其余存储的 CSR 状态保持不变。
- **TRAP_ENTRY**：进入异常陷阱时：mepc 取 pc（最低位清 0）；mcause 取异常码，最高位为 0；mtval 取 tval；MPIE 取原 MIE；MIE 清 0；MPP 置 11。两种 mtvec 模式下，异常的跳转地址都是 mtvec 的 BASE。
- **IRQ_ACCEPT**：只有 mstatus.MIE=1，且某个中断的 mie 位和 mip 位都为 1 时，单元才报告可接受的中断。多个同时满足时，按 MEI > MSI > MTI 选出原因。接受中断、进入陷阱时：mcause 为 0x8000000B、0x80000003 或 0x80000007；mtval 为 0；mepc 取核给出的 pc。同一周期若也有异常请求，中断优先，异常被丢弃。mip 的三位反映中断输入线，写 mip 合法但被忽略。
- **MTVEC_VECTOR**：mtvec 为向量模式（MODE=1）时，中断跳到 BASE+4×cause：MEI 到 BASE+44，MSI 到 BASE+12，MTI 到 BASE+28；异常仍跳到 BASE。直接模式下，一切陷阱都跳到 BASE。
- **MRET**：MRET 时：MIE 取 MPIE；MPIE 置 1；MPP 置 11；给出的返回地址是 mepc。
- **COUNTERS**：mcycle/mcycleh 是 64 位计数器，每个 en=1 的周期加 1。minstret/minstreth 也是 64 位，在 en=1 且核报告一条指令退休时加 1。两者的低 32 位都正确向高 32 位进位，高低两半都可以写。cycle/cycleh/instret/instreth（0xC00/0xC80/0xC02/0xC82）是只读影子，读到的值与对应的机器计数器相同。
- **EN_HOLD**：en=0 的周期里，存储的状态一律不变（包括 mcycle 和 minstret）；CSR 写、异常、中断接受和 MRET 请求都不生效。en=1 时的行为就是标准行为。
- **FV_TRAP_MIE**：在 csr_m 上做形式无界证明（prove），每拍的 en 和输入都任意。要证明：任何陷阱（异常或中断）进入后，MIE 一定为 0，MPIE 等于陷阱前的 MIE；请求周期给出的跳转地址等于 mtvec 规定的地址。
- **FV_MRET_MIE**：在 csr_m 上做形式无界证明（prove）。从陷阱进入到 MRET 之间，如果没有写 mstatus，也没有新的陷阱，那么 MRET 之后 MIE 等于陷阱前的值，返回地址等于 mepc。陷阱后紧接一拍就是 MRET 的情况也包括在内。
- **FV_MEPC_ALIGN**：在 csr_m 上做形式无界证明（prove）：mepc 的最低位恒读 0，其余位保存最近一次生效的 CSR 写入值或陷阱 pc 的对应位。
- **FV_IRQ**：在 csr_m 上做形式无界证明（prove）。可接受中断的标志为 1，当且仅当 MIE=1 且 (mie & mip) 非 0；标志为 1 时，给出的原因是 MEI > MSI > MTI 中优先级最高的那个。MIE、mie、mip 都由包装模块根据输入推算，不采用设计的读出值。
- **FV_NO_WRITE**：在 csr_m 上做形式无界证明（prove）。前提是同一周期没有异常、中断接受或 MRET 请求。在此前提下，rs1=x0 或 uimm=0 的 CSRRS/CSRRC，以及被判为非法的访问，都不改变任何存储的 CSR 状态；mcycle 和 minstret 照常计数，mip 跟随中断线。同一证明还要证明：en=1 时合法的写入确实按语义生效。
- **LINT**：RTL 经 slang 和 Verilator 检查没有错误。
- **LINT_WARN**：RTL 在 Verilator -Wall 下没有警告。

</details>

## 文件

- `rtl/`：1 个本单编写的文件。
- `tests/`：3 个测试和参考模型文件。
- `bench/`：1 个文件。
- 没有收录：7 个生成的数据文件或超过 256 KB 的文件（例如上板向量）。
- `evidence/summary.json`：本页数字的机器可读版本。

有效时间只算订单有作业在跑或模型会话在工作的分钟数，等回答、排队和故障的时间不算。
