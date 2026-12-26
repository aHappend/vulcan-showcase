`timescale 1ns/1ps
// rv32_exu: RV32IM 执行单元（订单 20261225-58a312），softreg shell 顶层。
// 主机经寄存器总线写 X 寄存器、写 INSTR 发出一条指令，读 STATUS / COUNT / RESULT / X 寄存器。
// 合法指令只有 spec/architecture.md §5 的 27 条（OP、OP-IMM、M 扩展）；其余字一律非法。
// 拍级规则见 spec §1-§4 与 notes/design.md：
//   单拍类（19 条基本指令与一切非法字）L = 1；MUL* L = 7；DIV/DIVU/REM/REMU L = 6 + s
//   （s = 被除数“幅度”的有效位数，0..32；DIV/REM 取 |rs1|，DIVU/REMU 取 rs1 本身）。
// 外层逻辑同步复位（rst_n 低有效）；复用的 vulcan_rv_muldiv 原样，内部异步复位，接同一个 rst_n。
module rv32_exu (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        reg_read,
    input  wire        reg_write,
    input  wire [17:0] reg_addr,
    input  wire [63:0] reg_wdata,
    output reg  [63:0] reg_rdata,
    output reg         reg_rvalid
);
    // ---------------- 寄存器索引 ----------------
    localparam logic [17:0] A_INSTR  = 18'd32;
    localparam logic [17:0] A_STATUS = 18'd33;
    localparam logic [17:0] A_COUNT  = 18'd34;
    localparam logic [17:0] A_ILLCNT = 18'd35;
    localparam logic [17:0] A_RESULT = 18'd36;
    localparam logic [17:0] A_ID     = 18'd37;
    localparam logic [31:0] ID_VALUE = 32'h5256_3332;   // "RV32"

    localparam logic [6:0] OPC_OP     = 7'b0110011;
    localparam logic [6:0] OPC_OP_IMM = 7'b0010011;

    // ---------------- 状态 ----------------
    reg         busy;        // STATUS.bit0
    reg         done;        // STATUS.bit1
    reg         illegal;     // STATUS.bit2
    reg         issue;       // 接受沿之后的第一拍为 1（乘除单元的 start 在这一拍）
    reg  [31:0] count;       // COUNT
    reg  [31:0] ill_count;   // ILLEGAL_COUNT
    reg  [31:0] instr;       // INSTR
    reg  [31:0] result;      // RESULT
    (* ramstyle = "logic" *) reg [31:0] xr [1:31];  // x1..x31，触发器，不复位

    // ---------------- 主机访问译码（完整 18 位） ----------------
    wire is_x_addr  = reg_addr[17:5] == 13'd0;        // 0..31
    wire wr_x       = rst_n && reg_write && !busy && is_x_addr && reg_addr[4:0] != 5'd0;
    wire accept     = rst_n && reg_write && !busy && reg_addr == A_INSTR;

    // ---------------- 译码（只按 §5 的 27 条） ----------------
    wire [6:0] opcode = instr[6:0];
    wire [4:0] rd     = instr[11:7];
    wire [2:0] funct3 = instr[14:12];
    wire [4:0] rs1    = instr[19:15];
    wire [4:0] rs2    = instr[24:20];
    wire [6:0] funct7 = instr[31:25];

    wire is_op     = opcode == OPC_OP;
    wire is_op_imm = opcode == OPC_OP_IMM;
    wire f7_zero   = funct7 == 7'b0000000;
    wire f7_alt    = funct7 == 7'b0100000;
    wire f7_mul    = funct7 == 7'b0000001;

    wire legal_op  = is_op && (f7_zero || f7_mul || (f7_alt && (funct3 == 3'b000 || funct3 == 3'b101)));
    wire legal_imm = is_op_imm && (funct3 == 3'b001 ? f7_zero :
                                   funct3 == 3'b101 ? (f7_zero || f7_alt) : 1'b1);
    wire legal     = legal_op || legal_imm;
    wire is_md     = is_op && f7_mul;                 // M 扩展（legal_op 的子集）

    // ---------------- 源操作数（执行读口，组合） ----------------
    wire [31:0] rs1_val = rs1 == 5'd0 ? 32'd0 : xr[rs1];
    wire [31:0] rs2_val = rs2 == 5'd0 ? 32'd0 : xr[rs2];
    wire [31:0] imm     = {{20{instr[31]}}, instr[31:20]};
    wire [31:0] op_a    = rs1_val;
    wire [31:0] op_b    = is_op ? rs2_val : imm;

    // ---------------- ALU（组合，单拍） ----------------
    wire        alt_sub = is_op && f7_alt;             // SUB（funct3=000）
    wire        alt_sra = instr[30];                   // SRA / SRAI（funct3=101，合法时 instr[30] 即 funct7[5]）
    wire [4:0]  shamt   = op_b[4:0];                   // OP：rs2[4:0]；OP-IMM：imm[4:0] = instr[24:20]
    wire [31:0] add_res = alt_sub ? (op_a - op_b) : (op_a + op_b);
    wire        lt_s    = $signed(op_a) < $signed(op_b);
    wire        lt_u    = op_a < op_b;
    wire [31:0] sra_res = 32'($signed(op_a) >>> shamt);
    wire [31:0] srl_res = op_a >> shamt;
    reg  [31:0] alu_res;
    always_comb begin
        case (funct3)
            3'b000:  alu_res = add_res;
            3'b001:  alu_res = op_a << shamt;
            3'b010:  alu_res = {31'd0, lt_s};
            3'b011:  alu_res = {31'd0, lt_u};
            3'b100:  alu_res = op_a ^ op_b;
            3'b101:  alu_res = alt_sra ? sra_res : srl_res;
            3'b110:  alu_res = op_a | op_b;
            default: alu_res = op_a & op_b;
        endcase
    end

    // ---------------- 乘除单元（库 IP，原样） ----------------
    wire        md_busy, md_done;
    wire [31:0] md_result;
    wire        md_start = issue && is_md;           // 只在接受沿之后的第一拍
    vulcan_rv_muldiv #(
        .XLEN(32), .MUL_DSP(1), .W_OPS(0), .MUL_LIMB(26)
    ) u_muldiv (
        .clk(clk), .rst_n(rst_n), .flush(1'b0),
        .start(md_start), .op(funct3), .word_op(1'b0),
        .a(rs1_val), .b(rs2_val),
        .busy(md_busy), .done(md_done), .result(md_result),
        .consume(1'b1)
    );

    // ---------------- 完成判定 ----------------
    // 单拍类：接受沿之后的第一拍（issue）即完成；乘除：u_muldiv 的 done（一拍脉冲，consume 恒 1）那一拍完成。
    wire        fin_single = busy && issue && !is_md;           // 合法 ALU 或非法字（非法字 is_md 必为 0）
    wire        fin_md     = busy && !issue && is_md && md_done;
    wire        finish     = fin_single || fin_md;
    wire [31:0] wb_value   = is_md ? md_result : alu_res;
    wire        wb_x       = rst_n && finish && legal && rd != 5'd0;

    // ---------------- X 寄存器写（主机写与写回互斥：前者要求 busy=0，后者只在 busy=1） ----------------
    wire        x_we    = wr_x || wb_x;
    wire [4:0]  x_waddr = wb_x ? rd : reg_addr[4:0];
    wire [31:0] x_wdata = wb_x ? wb_value : reg_wdata[31:0];
    always_ff @(posedge clk) begin
        if (x_we) xr[x_waddr] <= x_wdata;
    end

    // ---------------- 控制 / 状态（同步复位） ----------------
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            busy      <= 1'b0;
            done      <= 1'b0;
            illegal   <= 1'b0;
            issue     <= 1'b0;
            count     <= 32'd0;
            ill_count <= 32'd0;
            instr     <= 32'd0;
            result    <= 32'd0;
        end else begin
            issue <= 1'b0;
            if (accept) begin
                busy    <= 1'b1;
                done    <= 1'b0;
                illegal <= 1'b0;
                issue   <= 1'b1;
                instr   <= reg_wdata[31:0];
            end else if (finish) begin
                busy    <= 1'b0;
                done    <= 1'b1;
                illegal <= !legal;
                count   <= count + 32'd1;
                if (legal) result    <= wb_value;
                else       ill_count <= ill_count + 32'd1;
            end
        end
    end

    // ---------------- 主机读口（独立的 32 选 1，固定 1 拍应答） ----------------
    wire [31:0] host_x = reg_addr[4:0] == 5'd0 ? 32'd0 : xr[reg_addr[4:0]];
    reg  [31:0] rd_mux;
    always_comb begin
        if (is_x_addr) rd_mux = host_x;
        else begin
            case (reg_addr)
                A_INSTR:  rd_mux = instr;
                A_STATUS: rd_mux = {29'd0, illegal, done, busy};
                A_COUNT:  rd_mux = count;
                A_ILLCNT: rd_mux = ill_count;
                A_RESULT: rd_mux = result;
                A_ID:     rd_mux = ID_VALUE;
                default:  rd_mux = 32'd0;
            endcase
        end
    end
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rvalid <= 1'b0;
            reg_rdata  <= 64'd0;
        end else begin
            reg_rvalid <= reg_read;
            if (reg_read) reg_rdata <= {32'd0, rd_mux};
        end
    end

    // md_busy 不参与控制（完成判定用 md_done）
    /* verilator lint_off UNUSEDSIGNAL */
    wire unused_ok = md_busy;
    /* verilator lint_on UNUSEDSIGNAL */
endmodule
