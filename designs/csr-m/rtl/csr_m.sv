// csr_m: RISC-V 机器模式 CSR 文件和陷阱单元（订单 20261225-2944f0）。
// 依据：RISC-V Privileged Architecture 20211203（1.12）第 3 章和 Zicsr；本单的约定见 spec/architecture.md。
// 参考了 ip:vulcan/ip/rv32_mcsr 的结构（读多路器、写值 wv、计数器写一半的做法），并按 spec 改为：
// 同步复位、中断接受优先于异常、mip 组合直通、mtvec 向量模式、en 使能、csr_illegal 受 csr_valid 门控。
//
// 时序：单时钟 clk；rst_n 低有效同步复位（不看 en）；没有内部流水线，全部输出是本拍存储状态和本拍输入的组合函数。
// 优先级（同一拍只执行最高的一个）：中断接受(irq_take && irq_pending) > 异常 > MRET > CSR 写；只在 en=1 时生效。
// 计数器：mcycle 每个 en=1 拍加 1，minstret 在 en=1 且 instret_inc=1 时加 1；生效的 CSR 写某一半时该计数器本拍不自增。
module csr_m #(
    parameter [31:0] MVENDORID   = 32'h0,
    parameter [31:0] MARCHID     = 32'h0,
    parameter [31:0] MIMPID      = 32'h0,
    parameter [31:0] MHARTID     = 32'h0,
    parameter [31:0] MTVEC_RESET = 32'h0    // 复位时 mtvec.BASE = MTVEC_RESET[31:2]，MODE = MTVEC_RESET[0]；bit1 不用
) (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        en,
    // CSR 访问口
    input  wire        csr_valid,
    input  wire [11:0] csr_addr,
    input  wire [1:0]  csr_op,        // funct3[1:0]：01 RW，10 RS，11 RC，00 非法
    input  wire        csr_src_zero,  // 寄存器形式 rs1=x0，或立即数形式 uimm=0
    input  wire [31:0] csr_operand,   // rs1 的值，或零扩展的 uimm
    output wire [31:0] csr_rdata,
    output wire        csr_illegal,
    // 异常
    input  wire        exc_valid,
    input  wire [3:0]  exc_cause,
    input  wire [31:0] exc_pc,
    input  wire [31:0] exc_tval,
    // 中断
    output wire        irq_pending,   // 可接受中断的标志
    output wire [3:0]  irq_cause,     // 3 / 7 / 11；标志为 0 时读 0
    input  wire        irq_take,      // 核接受中断
    input  wire [31:0] irq_pc,        // 中断进入时写进 mepc 的 pc
    // MRET
    input  wire        mret_valid,
    // 跳转/返回地址
    output wire [31:0] redirect_pc,
    // 状态
    output wire        mstatus_mie,
    // 中断线（与 clk 同步的电平）
    input  wire        meip,
    input  wire        mtip,
    input  wire        msip,
    // 计数
    input  wire        instret_inc
);
    localparam [31:0] MISA = 32'h4000_1104;   // MXL=1，I、M、C

    // ------------------------------------------------------------ 存储状态
    logic        st_mie, st_mpie;              // mstatus.MIE(3)、MPIE(7)
    logic        ie_ms, ie_mt, ie_me;          // mie.MSIE(3)、MTIE(7)、MEIE(11)
    logic [29:0] tvec_base;                    // mtvec[31:2]
    logic        tvec_mode;                    // mtvec[0]：0 直接，1 向量
    logic [31:0] scratch;                      // mscratch
    logic [31:0] epc;                          // mepc；bit0 每次写入都清 0，恒为 0
    logic        cause_int;                    // mcause[31]
    logic [3:0]  cause_code;                   // mcause[3:0]
    logic [31:0] tval;                         // mtval
    logic [63:0] mcycle, minstret;

    // ------------------------------------------------------------ 组合读出
    wire [31:0] mstatus_val = {19'd0, 2'b11, 3'd0, st_mpie, 3'd0, st_mie, 3'd0};
    wire [31:0] mie_val     = {20'd0, ie_me, 3'd0, ie_mt, 3'd0, ie_ms, 3'd0};
    wire [31:0] mip_val     = {20'd0, meip, 3'd0, mtip, 3'd0, msip, 3'd0};   // 直通当前周期的中断线
    wire [31:0] mtvec_val   = {tvec_base, 1'b0, tvec_mode};
    wire [31:0] mcause_val  = {cause_int, 27'd0, cause_code};

    // 已实现地址：spec 第 3 节的 23 个
    logic implemented;
    always_comb begin
        case (csr_addr)
            12'h300, 12'h301, 12'h304, 12'h305, 12'h310,
            12'h340, 12'h341, 12'h342, 12'h343, 12'h344,
            12'hB00, 12'hB80, 12'hB02, 12'hB82,
            12'hC00, 12'hC80, 12'hC02, 12'hC82,
            12'hF11, 12'hF12, 12'hF13, 12'hF14, 12'hF15: implemented = 1'b1;
            default:                                       implemented = 1'b0;
        endcase
    end

    logic [31:0] rd;
    always_comb begin
        case (csr_addr)
            12'h300:          rd = mstatus_val;
            12'h301:          rd = MISA;
            12'h304:          rd = mie_val;
            12'h305:          rd = mtvec_val;
            12'h340:          rd = scratch;
            12'h341:          rd = epc;
            12'h342:          rd = mcause_val;
            12'h343:          rd = tval;
            12'h344:          rd = mip_val;
            12'hB00, 12'hC00: rd = mcycle[31:0];
            12'hB80, 12'hC80: rd = mcycle[63:32];
            12'hB02, 12'hC02: rd = minstret[31:0];
            12'hB82, 12'hC82: rd = minstret[63:32];
            12'hF11:          rd = MVENDORID;
            12'hF12:          rd = MARCHID;
            12'hF13:          rd = MIMPID;
            12'hF14:          rd = MHARTID;
            default:          rd = 32'd0;   // mstatush、mconfigptr 和未实现地址读 0
        endcase
    end
    assign csr_rdata = rd;

    // ------------------------------------------------------------ 非法判定和写入值
    wire writes = (csr_op == 2'b01) || !csr_src_zero;
    assign csr_illegal = csr_valid && ((csr_op == 2'b00) || !implemented ||
                                       (writes && (csr_addr[11:10] == 2'b11)));

    logic [31:0] wv;
    always_comb begin
        case (csr_op)
            2'b10:   wv = rd | csr_operand;
            2'b11:   wv = rd & ~csr_operand;
            default: wv = csr_operand;
        endcase
    end

    // ------------------------------------------------------------ 中断（写前的存储状态）
    wire pe_me = ie_me && meip;
    wire pe_ms = ie_ms && msip;
    wire pe_mt = ie_mt && mtip;
    assign irq_pending = st_mie && (pe_me || pe_ms || pe_mt);
    assign irq_cause   = !irq_pending ? 4'd0 :
                         pe_me        ? 4'd11 :
                         pe_ms        ? 4'd3 :
                                        4'd7;
    assign mstatus_mie = st_mie;

    // ------------------------------------------------------------ 请求的优先级（spec 第 5 节）
    wire irq_ok   = irq_take && irq_pending;
    wire do_irq   = en && irq_ok;
    wire do_exc   = en && exc_valid && !irq_ok;
    wire do_trap  = do_irq || do_exc;
    wire do_mret  = en && mret_valid && !irq_ok && !exc_valid;
    wire do_write = en && csr_valid && !csr_illegal && writes && !irq_ok && !exc_valid && !mret_valid;

    // ------------------------------------------------------------ redirect_pc（spec 5.3，不看 en）
    wire [29:0] vec_base = tvec_base + {26'd0, irq_cause};
    assign redirect_pc = irq_ok     ? (tvec_mode ? {vec_base, 2'b00} : {tvec_base, 2'b00}) :
                         exc_valid  ? {tvec_base, 2'b00} :
                         mret_valid ? epc :
                                      {tvec_base, 2'b00};

    // ------------------------------------------------------------ 状态更新
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            st_mie     <= 1'b0;
            st_mpie    <= 1'b0;
            ie_ms      <= 1'b0;
            ie_mt      <= 1'b0;
            ie_me      <= 1'b0;
            tvec_base  <= MTVEC_RESET[31:2];
            tvec_mode  <= MTVEC_RESET[0];
            scratch    <= 32'd0;
            epc        <= 32'd0;
            cause_int  <= 1'b0;
            cause_code <= 4'd0;
            tval       <= 32'd0;
        end else if (do_trap) begin
            st_mpie    <= st_mie;
            st_mie     <= 1'b0;
            epc        <= (do_irq ? irq_pc : exc_pc) & 32'hFFFF_FFFE;
            cause_int  <= do_irq;
            cause_code <= do_irq ? irq_cause : exc_cause;
            tval       <= do_irq ? 32'd0 : exc_tval;
        end else if (do_mret) begin
            st_mie     <= st_mpie;
            st_mpie    <= 1'b1;
        end else if (do_write) begin
            case (csr_addr)
                12'h300: begin
                    st_mie  <= wv[3];
                    st_mpie <= wv[7];
                end
                12'h304: begin
                    ie_ms <= wv[3];
                    ie_mt <= wv[7];
                    ie_me <= wv[11];
                end
                12'h305: begin
                    tvec_base <= wv[31:2];
                    tvec_mode <= wv[0];
                end
                12'h340: scratch <= wv;
                12'h341: epc     <= wv & 32'hFFFF_FFFE;
                12'h342: begin
                    cause_int  <= wv[31];
                    cause_code <= wv[3:0];
                end
                12'h343: tval    <= wv;
                default: ;      // misa、mstatush、mip 写入合法但被忽略；计数器在下面
            endcase
        end
    end

    // 计数器：生效的 CSR 写某一半时，该计数器本拍不自增，被写的一半取 wv，另一半保持
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            mcycle   <= 64'd0;
            minstret <= 64'd0;
        end else begin
            if (do_write && csr_addr == 12'hB00)      mcycle[31:0]  <= wv;
            else if (do_write && csr_addr == 12'hB80) mcycle[63:32] <= wv;
            else if (en)                              mcycle        <= mcycle + 64'd1;

            if (do_write && csr_addr == 12'hB02)      minstret[31:0]  <= wv;
            else if (do_write && csr_addr == 12'hB82) minstret[63:32] <= wv;
            else if (en && instret_inc)               minstret        <= minstret + 64'd1;
        end
    end
endmodule
