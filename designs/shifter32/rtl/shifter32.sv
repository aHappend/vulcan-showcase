// shifter32: softreg role 顶层（spec/architecture.md §1、§3、§4、§5）
// 寄存器：0 OP_A[31:0]、1 OP_B[31:0]、2 SHAMT[4:0]、3 OPCODE[2:0]（读写，复位 0），
//         4 RESULT（只读，u_core 输出寄存器）、7 ID（只读常数 0x53483332），其余索引读 0、写无效。
// 读：沿 j 采样到 reg_read，reg_rvalid 在沿 j+2 更新为 1，恰好一拍，所有地址相同。
//   流水：沿 j  采样地址译码到 s1；
//         沿 j+1 用 s1 的选择从寄存器取值到 s2（此时寄存器 Q 是沿 j 之后的值，沿 j 不可能有写，
//               所以等于沿 j 之前全部写入后的值；沿 j+1 的写与采样同沿，采到的是旧值）；
//         沿 j+2 rvalid <= 1，rdata <= RESULT ? u_core.result : s2 的值。
//   RESULT：u_core 输入寄存器在沿 j 采样顶层寄存器（反映沿 <= j-1 的写），输出寄存器在沿 j+1 采样结果，
//   沿 j+2 由 rdata 采样，所以读值正好是沿 j 之前全部写入后的结果；沿 j+1 起的写最早在沿 j+3 才到 result。
module shifter32 (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [63:0] reg_wdata,   // 只用低 32 位，高位按 spec 丢弃
    /* verilator lint_on UNUSEDSIGNAL */
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

    localparam logic [17:0] IDX_OP_A   = 18'd0;
    localparam logic [17:0] IDX_OP_B   = 18'd1;
    localparam logic [17:0] IDX_SHAMT  = 18'd2;
    localparam logic [17:0] IDX_OPCODE = 18'd3;
    localparam logic [17:0] IDX_RESULT = 18'd4;
    localparam logic [17:0] IDX_ID     = 18'd7;
    localparam logic [31:0] ID_VALUE   = 32'h5348_3332;  // "SH32"

    // 读选择编码
    localparam logic [2:0] SEL_ZERO   = 3'd0;
    localparam logic [2:0] SEL_OP_A   = 3'd1;
    localparam logic [2:0] SEL_OP_B   = 3'd2;
    localparam logic [2:0] SEL_SHAMT  = 3'd3;
    localparam logic [2:0] SEL_OPCODE = 3'd4;
    localparam logic [2:0] SEL_RESULT = 3'd5;
    localparam logic [2:0] SEL_ID     = 3'd6;

    // ---------------- 可写寄存器 ----------------
    logic [31:0] op_a, op_b;
    logic [4:0]  shamt;
    logic [2:0]  opcode;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            op_a   <= 32'h0;
            op_b   <= 32'h0;
            shamt  <= 5'h0;
            opcode <= 3'h0;
        end else if (reg_write) begin
            if (reg_addr == IDX_OP_A)   op_a   <= reg_wdata[31:0];
            if (reg_addr == IDX_OP_B)   op_b   <= reg_wdata[31:0];
            if (reg_addr == IDX_SHAMT)  shamt  <= reg_wdata[4:0];
            if (reg_addr == IDX_OPCODE) opcode <= reg_wdata[2:0];
        end
    end

    // ---------------- 移位核 ----------------
    logic [31:0] core_result;

    shifter32_core u_core (
        .clk    (clk),
        .a      (op_a),
        .b      (op_b),
        .shamt  (shamt),
        .op     (opcode),
        .result (core_result)
    );

    // ---------------- 读通路（固定 2 拍） ----------------
    logic [2:0]  rd_sel;
    always_comb begin
        case (reg_addr)
            IDX_OP_A:   rd_sel = SEL_OP_A;
            IDX_OP_B:   rd_sel = SEL_OP_B;
            IDX_SHAMT:  rd_sel = SEL_SHAMT;
            IDX_OPCODE: rd_sel = SEL_OPCODE;
            IDX_RESULT: rd_sel = SEL_RESULT;
            IDX_ID:     rd_sel = SEL_ID;
            default:    rd_sel = SEL_ZERO;
        endcase
    end

    logic        s1_valid, s2_valid;
    logic [2:0]  s1_sel;
    logic        s2_is_result;
    logic [31:0] s2_data;
    logic [31:0] s1_value;

    always_comb begin
        case (s1_sel)
            SEL_OP_A:   s1_value = op_a;
            SEL_OP_B:   s1_value = op_b;
            SEL_SHAMT:  s1_value = {27'h0, shamt};
            SEL_OPCODE: s1_value = {29'h0, opcode};
            SEL_ID:     s1_value = ID_VALUE;
            default:    s1_value = 32'h0;   // 未定义地址；RESULT 在下一级取
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s1_valid     <= 1'b0;
            s1_sel       <= SEL_ZERO;
            s2_valid     <= 1'b0;
            s2_is_result <= 1'b0;
            s2_data      <= 32'h0;
            reg_rvalid   <= 1'b0;
            reg_rdata    <= 64'h0;
        end else begin
            // 沿 j
            s1_valid     <= reg_read;
            s1_sel       <= rd_sel;
            // 沿 j+1
            s2_valid     <= s1_valid;
            s2_is_result <= (s1_sel == SEL_RESULT);
            s2_data      <= s1_value;
            // 沿 j+2
            reg_rvalid   <= s2_valid;
            reg_rdata    <= {32'h0, s2_is_result ? core_result : s2_data};
        end
    end

endmodule
