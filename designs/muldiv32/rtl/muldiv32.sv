`timescale 1ns/1ps
// muldiv32: RISC-V M 扩展乘除法单元，softreg shell 的 role（spec/architecture.md R-1..R-14）。
//   寄存器（64 位，reg_addr 是寄存器索引，18 位全部译码）：
//     0 ID          只读  0x4D554C4449563332 ("MULDIV32")
//     1 OPA         读写  [31:0] rs1，[63:32] 读 0                     复位 0
//     2 OPB         读写  [31:0] rs2，[63:32] 读 0                     复位 0
//     3 CMD         写 [2:0] 启动（忙时拒绝，OPS_REFUSED+1）；读 [2:0] 最后被接受的操作码  复位 0
//     4 STATUS      只读  bit0 BUSY，bit1 DONE                          复位 0
//     5 RESULT      只读  [31:0] 最后完成的结果                          复位 0
//     6 OPS_DONE    只读  64 位完成计数                                  复位 0
//     7 OPS_REFUSED 只读  64 位忙时被拒的 CMD 写计数                     复位 0
//     8..0x3FFFF    读 0，写无效
//   读应答固定 1 拍（reg_rvalid 在采样到 reg_read 的沿之后的那一拍为 1），读出沿之前的状态；
//   无应答时 reg_rdata = 0。外层寄存器同步复位（rst_n 低有效）；rv_muldiv 内部异步复位，接同一 rst_n。
//   延迟（CMD 被接受的沿 t0 到 DONE=1 的沿 tc）：乘法 6 拍；除法 5 + s 拍（s = 被除数绝对值的有效位数，0..32），
//   最坏 37 拍。
module muldiv32 (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [63:0] ID_VALUE = 64'h4D55_4C44_4956_3332;

    localparam logic [17:0] A_ID          = 18'd0;
    localparam logic [17:0] A_OPA         = 18'd1;
    localparam logic [17:0] A_OPB         = 18'd2;
    localparam logic [17:0] A_CMD         = 18'd3;
    localparam logic [17:0] A_STATUS      = 18'd4;
    localparam logic [17:0] A_RESULT      = 18'd5;
    localparam logic [17:0] A_OPS_DONE    = 18'd6;
    localparam logic [17:0] A_OPS_REFUSED = 18'd7;

    logic [31:0] opa, opb, result;
    logic [2:0]  cmd_op;
    logic        busy, done;
    logic [63:0] ops_done, ops_refused;

    // 运算单元
    logic        u_busy, u_done;
    logic [31:0] u_result;
    wire         cmd_wr  = reg_write && reg_addr == A_CMD;
    wire         start   = cmd_wr && !busy;        // R-8：只看沿之前的 BUSY
    wire         refuse  = cmd_wr && busy;         // R-9
    wire         finish  = busy && u_done;         // R-11：内部 done 脉冲的那一拍

    vulcan_rv_muldiv #(
        .XLEN(32),
        .MUL_DSP(1),
        .W_OPS(0),
        .MUL_LIMB(26)
    ) u_md (
        .clk(clk),
        .rst_n(rst_n),
        .flush(1'b0),
        .start(start),
        .op(reg_wdata[2:0]),
        .word_op(1'b0),
        .a(opa),
        .b(opb),
        .busy(u_busy),
        .done(u_done),
        .result(u_result),
        .consume(1'b1)                              // done 只高一拍，外层在那一拍取走结果
    );

    // 寄存器堆与运算控制
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            opa         <= 32'd0;
            opb         <= 32'd0;
            cmd_op      <= 3'd0;
            busy        <= 1'b0;
            done        <= 1'b0;
            result      <= 32'd0;
            ops_done    <= 64'd0;
            ops_refused <= 64'd0;
        end else begin
            if (reg_write && reg_addr == A_OPA) opa <= reg_wdata[31:0];
            if (reg_write && reg_addr == A_OPB) opb <= reg_wdata[31:0];
            if (start) begin
                cmd_op <= reg_wdata[2:0];
                busy   <= 1'b1;
                done   <= 1'b0;
            end
            if (refuse) ops_refused <= ops_refused + 64'd1;
            if (finish) begin
                result   <= u_result;
                busy     <= 1'b0;
                done     <= 1'b1;
                ops_done <= ops_done + 64'd1;
            end
        end
    end

    // 读：一拍应答，读沿之前的值
    logic [63:0] rd_mux;
    always_comb begin
        unique case (reg_addr)
            A_ID:          rd_mux = ID_VALUE;
            A_OPA:         rd_mux = {32'd0, opa};
            A_OPB:         rd_mux = {32'd0, opb};
            A_CMD:         rd_mux = {61'd0, cmd_op};
            A_STATUS:      rd_mux = {62'd0, done, busy};
            A_RESULT:      rd_mux = {32'd0, result};
            A_OPS_DONE:    rd_mux = ops_done;
            A_OPS_REFUSED: rd_mux = ops_refused;
            default:       rd_mux = 64'd0;
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rvalid <= 1'b0;
            reg_rdata  <= 64'd0;
        end else begin
            reg_rvalid <= reg_read;
            reg_rdata  <= reg_read ? rd_mux : 64'd0;
        end
    end

    // u_busy 不用：外层的 busy 是 STATUS 的唯一来源；reg_wdata[63:32] 按映射被忽略
    /* verilator lint_off UNUSEDSIGNAL */
    wire unused_ok = &{1'b0, u_busy, reg_wdata[63:32]};
    /* verilator lint_on UNUSEDSIGNAL */
endmodule
