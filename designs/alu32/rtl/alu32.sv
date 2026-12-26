// alu32：RV32I 整数 ALU，挂在 LongsPeak softreg 寄存器总线上（spec/architecture.md）。
// 一个时钟域 clk；rst_n 低有效、同步。全部寄存器在复位沿取与 OP_A=OP_B=OPCODE=0 一致的值（A-1）。
//
// 流水线（详见 notes/design.md）：
//   第 0 级：OP_A、OP_B、OPCODE（总线写）。
//   第 1 级：每拍无条件采样 第 0 级的 ADD、SUB（含进位）、SLL、SRL/SRA、EQ，以及 a、b、op 的快照；
//            同拍寄存读请求（rd_valid_q）和译码后的读选择（rd_sel_q）。
//   第 2 级：按 op 快照选择 ALU 结果（XOR/OR/AND、SLT/SLTU 在这里算），按读选择写进 reg_rdata；
//            reg_rvalid <= rd_valid_q。
// 读应答延迟 L = 1：在沿 r 接受的读，在沿 r+1 之后的那一个周期 reg_rvalid=1。
module alu32 (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    // ---------------------------------------------------------------- 常数
    localparam logic [17:0] IDX_OP_A   = 18'd0;
    localparam logic [17:0] IDX_OP_B   = 18'd1;
    localparam logic [17:0] IDX_OPCODE = 18'd2;
    localparam logic [17:0] IDX_RESULT = 18'd3;
    localparam logic [17:0] IDX_ID     = 18'd4;
    localparam logic [63:0] ID_VALUE   = 64'h414C_5533_3200_0001;

    localparam logic [3:0] OP_ADD  = 4'h0;
    localparam logic [3:0] OP_SLL  = 4'h1;
    localparam logic [3:0] OP_SLT  = 4'h2;
    localparam logic [3:0] OP_SLTU = 4'h3;
    localparam logic [3:0] OP_XOR  = 4'h4;
    localparam logic [3:0] OP_SRL  = 4'h5;
    localparam logic [3:0] OP_OR   = 4'h6;
    localparam logic [3:0] OP_AND  = 4'h7;
    localparam logic [3:0] OP_SUB  = 4'h8;
    localparam logic [3:0] OP_SRA  = 4'hD;

    // ---------------------------------------------------------------- 第 0 级：存储寄存器
    logic [31:0] op_a;
    logic [31:0] op_b;
    logic [3:0]  opcode;
    // OP_B[4:0] 的取反副本，只给 SRL/SRA 移位器作选择信号：把 OP_B 低位的扇出（约 100）分成两半。
    // 存取反值是为了让它的 D 与 OP_B[4:0] 不同，否则 Yosys 的 opt_merge 会把两份合成一份。
    logic [4:0]  shamt_n;

    // 18 位地址全译码
    logic hit_a, hit_b, hit_op, hit_res, hit_id;
    assign hit_a   = (reg_addr == IDX_OP_A);
    assign hit_b   = (reg_addr == IDX_OP_B);
    assign hit_op  = (reg_addr == IDX_OPCODE);
    assign hit_res = (reg_addr == IDX_RESULT);
    assign hit_id  = (reg_addr == IDX_ID);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            op_a   <= 32'd0;
            op_b   <= 32'd0;
            opcode <= 4'd0;
            shamt_n <= 5'h1F;        // = ~OP_B[4:0]，与 OP_B=0 一致
        end else if (reg_write) begin
            if (hit_a)  op_a   <= reg_wdata[31:0];
            if (hit_b)  op_b   <= reg_wdata[31:0];
            if (hit_b)  shamt_n <= ~reg_wdata[4:0];
            if (hit_op) opcode <= reg_wdata[3:0];
        end
    end

    // 写数据的高位按约定忽略
    logic unused_wdata;
    assign unused_wdata = &{1'b0, reg_wdata[63:32]};

    // ---------------------------------------------------------------- 第 1 级的组合逻辑（由第 0 级算出）
    logic [31:0] add_d, sub_d;
    logic        add_cout_unused;
    logic        sub_cout_d;

    alu32_ks_add u_add (
        .a   (op_a),
        .b   (op_b),
        .cin (1'b0),
        .sum (add_d),
        .cout(add_cout_unused)
    );

    // a - b = a + ~b + 1；无符号 a < b 当且仅当没有进位输出
    alu32_ks_add u_sub (
        .a   (op_a),
        .b   (~op_b),
        .cin (1'b1),
        .sum (sub_d),
        .cout(sub_cout_d)
    );

    // 移位：移位量取 OP_B[4:0]；5 级对数移位器
    // SLL 的选择信号直接取 OP_B[4:0]，SRL/SRA 的取自取反副本 shamt_n：两份各带一个移位器的扇出
    logic [4:0]  sh_l, sh_r;
    logic        sr_fill;
    logic [31:0] sll_d, sr_d;
    assign sh_l    = op_b[4:0];
    assign sh_r    = ~shamt_n;               // 恒等于 OP_B[4:0]
    assign sr_fill = opcode[3] & op_a[31];   // SRA（0xD）补符号位，SRL（0x5）补 0

    always_comb begin
        sll_d = op_a;
        if (sh_l[0]) sll_d = {sll_d[30:0], 1'b0};
        if (sh_l[1]) sll_d = {sll_d[29:0], 2'b0};
        if (sh_l[2]) sll_d = {sll_d[27:0], 4'b0};
        if (sh_l[3]) sll_d = {sll_d[23:0], 8'b0};
        if (sh_l[4]) sll_d = {sll_d[15:0], 16'b0};
    end

    always_comb begin
        sr_d = op_a;
        if (sh_r[0]) sr_d = {sr_fill,        sr_d[31:1]};
        if (sh_r[1]) sr_d = {{2{sr_fill}},  sr_d[31:2]};
        if (sh_r[2]) sr_d = {{4{sr_fill}},  sr_d[31:4]};
        if (sh_r[3]) sr_d = {{8{sr_fill}},  sr_d[31:8]};
        if (sh_r[4]) sr_d = {{16{sr_fill}}, sr_d[31:16]};
    end

    logic eq_d;
    assign eq_d = (op_a == op_b);

    // ---------------------------------------------------------------- 第 1 级寄存器
    logic [31:0] add_q, sub_q, sll_q, sr_q, a_q, b_q;
    logic        sub_cout_q, eq_q;
    logic [3:0]  op_q;

    // 读请求与读选择（独热）；只在 rst_n=1 时接受读
    logic       rd_valid_q;
    logic       sel_a_q, sel_b_q, sel_op_q, sel_res_q, sel_id_q;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            // 与 OP_A=OP_B=OPCODE=0 一致的值
            add_q      <= 32'd0;
            sub_q      <= 32'd0;
            sub_cout_q <= 1'b1;      // 0 + ~0 + 1 有进位输出
            sll_q      <= 32'd0;
            sr_q       <= 32'd0;
            a_q        <= 32'd0;
            b_q        <= 32'd0;
            eq_q       <= 1'b1;
            op_q       <= 4'd0;
            rd_valid_q <= 1'b0;
            sel_a_q    <= 1'b0;
            sel_b_q    <= 1'b0;
            sel_op_q   <= 1'b0;
            sel_res_q  <= 1'b0;
            sel_id_q   <= 1'b0;
        end else begin
            add_q      <= add_d;
            sub_q      <= sub_d;
            sub_cout_q <= sub_cout_d;
            sll_q      <= sll_d;
            sr_q       <= sr_d;
            a_q        <= op_a;
            b_q        <= op_b;
            eq_q       <= eq_d;
            op_q       <= opcode;
            rd_valid_q <= reg_read;
            sel_a_q    <= reg_read & hit_a;
            sel_b_q    <= reg_read & hit_b;
            sel_op_q   <= reg_read & hit_op;
            sel_res_q  <= reg_read & hit_res;
            sel_id_q   <= reg_read & hit_id;
        end
    end

    // ---------------------------------------------------------------- 第 2 级的组合逻辑
    logic lt, ltu;
    // 有符号：符号不同时 a 为负即小于；符号相同时看差的符号位（不会溢出）
    assign lt  = (a_q[31] != b_q[31]) ? a_q[31] : sub_q[31];
    assign ltu = ~sub_cout_q;

    logic [31:0] res32;
    always_comb begin
        case (op_q)
            OP_ADD:  res32 = add_q;
            OP_SUB:  res32 = sub_q;
            OP_SLL:  res32 = sll_q;
            OP_SRL:  res32 = sr_q;
            OP_SRA:  res32 = sr_q;
            OP_SLT:  res32 = {31'd0, lt};
            OP_SLTU: res32 = {31'd0, ltu};
            OP_XOR:  res32 = a_q ^ b_q;
            OP_OR:   res32 = a_q | b_q;
            OP_AND:  res32 = a_q & b_q;
            default: res32 = 32'd0;
        endcase
    end

    logic [63:0] result64;
    assign result64 = {29'd0, ltu, lt, eq_q, res32};

    logic [63:0] rdata_d;
    assign rdata_d = ({64{sel_a_q}}   & {32'd0, a_q})
                   | ({64{sel_b_q}}   & {32'd0, b_q})
                   | ({64{sel_op_q}}  & {60'd0, op_q})
                   | ({64{sel_res_q}} & result64)
                   | ({64{sel_id_q}}  & ID_VALUE);

    // ---------------------------------------------------------------- 第 2 级寄存器：读出
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rdata  <= 64'd0;
            reg_rvalid <= 1'b0;
        end else begin
            reg_rdata  <= rdata_d;
            reg_rvalid <= rd_valid_q;
        end
    end

    logic unused_add_cout;
    assign unused_add_cout = add_cout_unused;
endmodule
