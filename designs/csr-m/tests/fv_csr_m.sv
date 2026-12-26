// csr_m 的形式包装模块（Verifier）。
// - 只实例化 csr_m（默认参数），只在复位上加 assume（第 0 拍 rst_n=0）；en 和其他输入每拍任意。
// - 性质只引用 csr_m 的端口和这里由输入驱动的影子模型（按 spec/architecture.md 第 3-7 节编写），
//   不引用 csr_m 内部信号。
// - 每条性质由一个宏选中：FV_TRAP_MIE、FV_MRET_MIE、FV_MEPC_ALIGN、FV_IRQ、FV_NO_WRITE；
//   COVER_* 是不挂需求的 cover。
module fv_csr_m (
    input wire        clk,
    input wire        rst_n,
    input wire        en,
    input wire        csr_valid,
    input wire [11:0] csr_addr,
    input wire [1:0]  csr_op,
    input wire        csr_src_zero,
    input wire [31:0] csr_operand,
    input wire        exc_valid,
    input wire [3:0]  exc_cause,
    input wire [31:0] exc_pc,
    input wire [31:0] exc_tval,
    input wire        irq_take,
    input wire [31:0] irq_pc,
    input wire        mret_valid,
    input wire        meip,
    input wire        mtip,
    input wire        msip,
    input wire        instret_inc
);
    wire [31:0] csr_rdata;
    wire        csr_illegal;
    wire        irq_pending;
    wire [3:0]  irq_cause;
    wire [31:0] redirect_pc;
    wire        mstatus_mie;

    csr_m dut (
        .clk(clk), .rst_n(rst_n), .en(en),
        .csr_valid(csr_valid), .csr_addr(csr_addr), .csr_op(csr_op),
        .csr_src_zero(csr_src_zero), .csr_operand(csr_operand),
        .csr_rdata(csr_rdata), .csr_illegal(csr_illegal),
        .exc_valid(exc_valid), .exc_cause(exc_cause), .exc_pc(exc_pc), .exc_tval(exc_tval),
        .irq_pending(irq_pending), .irq_cause(irq_cause), .irq_take(irq_take), .irq_pc(irq_pc),
        .mret_valid(mret_valid), .redirect_pc(redirect_pc), .mstatus_mie(mstatus_mie),
        .meip(meip), .mtip(mtip), .msip(msip), .instret_inc(instret_inc)
    );

    // ---------------- 复位假设（唯一的 assume） ----------------
    reg f_past = 1'b0;
    always @(posedge clk) f_past <= 1'b1;
    initial assume (!rst_n);

    // ---------------- 影子模型（只由输入驱动） ----------------
    reg        s_mie, s_mpie;            // mstatus.MIE / MPIE
    reg        s_msie, s_mtie, s_meie;   // mie
    reg [29:0] s_base;                   // mtvec.BASE
    reg        s_mode;                   // mtvec.MODE
    reg [31:0] s_mscratch;
    reg [30:0] s_epc;                    // mepc[31:1]
    reg        s_cint;
    reg [3:0]  s_ccode;
    reg [31:0] s_mtval;
`ifdef FV_NO_WRITE
    reg [63:0] s_mcycle, s_minstret;
`else
    wire [63:0] s_mcycle = 64'd0, s_minstret = 64'd0;   // 只有 FV_NO_WRITE 需要计数器的影子
`endif

    wire [31:0] s_mstatus_v = {19'b0, 2'b11, 3'b0, s_mpie, 3'b0, s_mie, 3'b0};
    wire [31:0] s_mie_v     = {20'b0, s_meie, 3'b0, s_mtie, 3'b0, s_msie, 3'b0};
    wire [31:0] s_mtvec_v   = {s_base, 1'b0, s_mode};
    wire [31:0] s_mepc_v    = {s_epc, 1'b0};
    wire [31:0] s_mcause_v  = {s_cint, 27'b0, s_ccode};
    wire [31:0] s_mip_v     = {20'b0, meip, 3'b0, mtip, 3'b0, msip, 3'b0};
    wire [31:0] s_tbase     = {s_base, 2'b00};

    reg [31:0] s_rdata;
    reg        s_impl;
    always @* begin
        s_impl  = 1'b1;
        s_rdata = 32'd0;
        case (csr_addr)
            12'h300: s_rdata = s_mstatus_v;
            12'h301: s_rdata = 32'h4000_1104;
            12'h304: s_rdata = s_mie_v;
            12'h305: s_rdata = s_mtvec_v;
            12'h310: s_rdata = 32'd0;
            12'h340: s_rdata = s_mscratch;
            12'h341: s_rdata = s_mepc_v;
            12'h342: s_rdata = s_mcause_v;
            12'h343: s_rdata = s_mtval;
            12'h344: s_rdata = s_mip_v;
            12'hB00, 12'hC00: s_rdata = s_mcycle[31:0];
            12'hB80, 12'hC80: s_rdata = s_mcycle[63:32];
            12'hB02, 12'hC02: s_rdata = s_minstret[31:0];
            12'hB82, 12'hC82: s_rdata = s_minstret[63:32];
            12'hF11, 12'hF12, 12'hF13, 12'hF14, 12'hF15: s_rdata = 32'd0;   // 参数默认 0
            default: s_impl = 1'b0;
        endcase
    end

    wire s_writes  = (csr_op == 2'b01) || !csr_src_zero;
    wire s_illegal = csr_valid && ((csr_op == 2'b00) || !s_impl || (s_writes && csr_addr[11:10] == 2'b11));
    wire [31:0] s_wv = (csr_op == 2'b01) ? csr_operand :
                       (csr_op == 2'b10) ? (s_rdata | csr_operand) : (s_rdata & ~csr_operand);

    wire s_pe = s_meie & meip;
    wire s_ps = s_msie & msip;
    wire s_pt = s_mtie & mtip;
    wire s_pending = s_mie & (s_pe | s_ps | s_pt);
    wire [3:0] s_cause = !s_pending ? 4'd0 : s_pe ? 4'd11 : s_ps ? 4'd3 : 4'd7;
    wire s_irq_ok = irq_take && s_pending;

    // 第 5 节的“生效的”事件
    wire s_act   = rst_n && en;
    wire s_irq   = s_act && s_irq_ok;
    wire s_exc   = s_act && exc_valid && !s_irq_ok;
    wire s_trap  = s_irq || s_exc;
    wire s_mret  = s_act && mret_valid && !s_irq_ok && !exc_valid;
    wire s_wr    = s_act && csr_valid && !s_illegal && s_writes && !s_irq_ok && !exc_valid && !mret_valid;
    wire s_wr_mstatus = s_wr && (csr_addr == 12'h300);

    // 第 5.3 节：陷阱请求的跳转地址
    wire [31:0] s_trap_target = (s_irq_ok && s_mode) ? (s_tbase + {26'd0, s_cause, 2'b00}) : s_tbase;

    always @(posedge clk) begin
        if (!rst_n) begin
            s_mie <= 1'b0; s_mpie <= 1'b0;
            s_msie <= 1'b0; s_mtie <= 1'b0; s_meie <= 1'b0;
            s_base <= 30'd0; s_mode <= 1'b0;
            s_mscratch <= 32'd0; s_epc <= 31'd0; s_cint <= 1'b0; s_ccode <= 4'd0; s_mtval <= 32'd0;
        end else if (en) begin
            if (s_trap) begin
                s_mpie <= s_mie;
                s_mie  <= 1'b0;
                if (s_irq) begin
                    s_epc <= irq_pc[31:1]; s_cint <= 1'b1; s_ccode <= s_cause; s_mtval <= 32'd0;
                end else begin
                    s_epc <= exc_pc[31:1]; s_cint <= 1'b0; s_ccode <= exc_cause; s_mtval <= exc_tval;
                end
            end else if (s_mret) begin
                s_mie  <= s_mpie;
                s_mpie <= 1'b1;
            end else if (s_wr) begin
                case (csr_addr)
                    12'h300: begin s_mie <= s_wv[3]; s_mpie <= s_wv[7]; end
                    12'h304: begin s_msie <= s_wv[3]; s_mtie <= s_wv[7]; s_meie <= s_wv[11]; end
                    12'h305: begin s_base <= s_wv[31:2]; s_mode <= s_wv[0]; end
                    12'h340: s_mscratch <= s_wv;
                    12'h341: s_epc <= s_wv[31:1];
                    12'h342: begin s_cint <= s_wv[31]; s_ccode <= s_wv[3:0]; end
                    12'h343: s_mtval <= s_wv;
                    default: ;
                endcase
            end
        end
    end

`ifdef FV_NO_WRITE
    always @(posedge clk) begin
        if (!rst_n) begin
            s_mcycle <= 64'd0; s_minstret <= 64'd0;
        end else if (en) begin
            if (s_wr && csr_addr == 12'hB00)      s_mcycle[31:0]  <= s_wv;
            else if (s_wr && csr_addr == 12'hB80) s_mcycle[63:32] <= s_wv;
            else                                  s_mcycle <= s_mcycle + 64'd1;
            if (s_wr && csr_addr == 12'hB02)      s_minstret[31:0]  <= s_wv;
            else if (s_wr && csr_addr == 12'hB82) s_minstret[63:32] <= s_wv;
            else if (instret_inc)                 s_minstret <= s_minstret + 64'd1;
        end
    end
`endif

    // ---------------- 观察用的寄存器（上一拍的事件） ----------------
    reg f_trap_q, f_mie_before_q;   // 上一拍有生效的陷阱；陷阱前的 MIE
    reg f_prem_q;                   // 上一拍满足 FV_NO_WRITE 的前提
    always @(posedge clk) begin
        f_trap_q       <= s_trap;
        f_mie_before_q <= s_mie;
        f_prem_q       <= !exc_valid && !s_irq_ok && !mret_valid;
    end

    // FV_MRET_MIE：陷阱进入后武装，记下陷阱前的 MIE；写 mstatus 或复位解除；新的陷阱重新武装；
    // 武装期间的第一次生效 MRET 之后一拍检查 MIE。
    reg f_armed, f_saved, f_chk, f_exp;
    always @(posedge clk) begin
        f_chk <= 1'b0;
        if (!rst_n) begin
            f_armed <= 1'b0;
        end else if (s_trap) begin
            f_armed <= 1'b1;
            f_saved <= s_mie;
        end else if (s_mret) begin
            if (f_armed) begin
                f_chk <= 1'b1;
                f_exp <= f_saved;
            end
            f_armed <= 1'b0;
        end else if (s_wr_mstatus) begin
            f_armed <= 1'b0;
        end
    end

    // ---------------- 性质 ----------------
    always @* begin
        if (f_past) begin
`ifdef FV_TRAP_MIE
            // 陷阱进入后：MIE=0，MPIE=陷阱前的 MIE（mstatus 整字：MPP=11，其余 0）
            if (f_trap_q) begin
                assert (mstatus_mie == 1'b0);
                if (csr_addr == 12'h300)
                    assert (csr_rdata == {19'b0, 2'b11, 3'b0, f_mie_before_q, 3'b0, 1'b0, 3'b0});
            end
            // 生效陷阱的请求周期：跳转地址等于 mtvec 规定的地址
            if (s_trap)
                assert (redirect_pc == s_trap_target);
`endif
`ifdef FV_MRET_MIE
            if (f_chk) begin
                assert (mstatus_mie == f_exp);
                if (csr_addr == 12'h300)
                    assert (csr_rdata[3] == f_exp);
            end
            if (s_mret && f_armed)
                assert (redirect_pc == s_mepc_v);
`endif
`ifdef FV_MEPC_ALIGN
            if (csr_addr == 12'h341)
                assert (csr_rdata == s_mepc_v);
            if (mret_valid && !s_irq_ok && !exc_valid)
                assert (redirect_pc == s_mepc_v);
`endif
`ifdef FV_IRQ
            assert (irq_pending == s_pending);
            if (s_pending)
                assert (irq_cause == s_cause);
`endif
`ifdef FV_NO_WRITE
            // 上一拍没有异常、中断接受、MRET 请求：本拍每个 CSR 的读出都等于影子模型
            // （影子在 x0/uimm=0 的 CSRRS/CSRRC 和非法访问时不变，计数器照常计数，合法写入按语义生效）
            if (f_prem_q)
                assert (csr_rdata == s_rdata);
            if (csr_addr == 12'h344)
                assert (csr_rdata == s_mip_v);
            assert (csr_illegal == s_illegal);
`endif
        end
    end

    // ---------------- cover（不挂需求） ----------------
`ifdef COVER
    always @* begin
        if (f_past) begin
            cover (f_trap_q && f_mie_before_q && csr_addr == 12'h300 && csr_rdata[7]);
            cover (f_chk && f_exp && mstatus_mie);
            cover (s_irq && s_mode && s_cause == 4'd11);
            cover (s_trap && f_trap_q);
        end
    end
`endif
endmodule
