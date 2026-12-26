`timescale 1ns/1ps
// rvc_expand：RV32C 压缩指令展开器的 softreg shell 顶层（订单 20261225-ebb40e，spec/architecture.md §1-§4）。
// 寄存器（64 位，按序号，18 位全译码）：
//   0 ID       只读  常数 0x5256_4345_5850_0001
//   1 INSN     读写  写入取 reg_wdata[15:0]；读回 {48'b0, insn16}；复位 0
//   2 RESULT   只读  {insn16, 15'b0, illegal, insn32}；复位后 0x0000_0001_0000_0000
//   3 WR_COUNT 只读  对 INSN 的已生效写入次数，64 位 +1 回绕；复位 0
//   其余       读 0，写入无效
// 读延迟 1 拍：沿 k 采样到 reg_read，沿 k 之后的一个周期 reg_rvalid=1，数据取沿 k 之前的状态。
// reg_rvalid、reg_rdata 都受 rst_n 门控；reg_rvalid 为低时 reg_rdata 为 0。
module rvc_expand (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        reg_read,
    input  wire        reg_write,
    input  wire [17:0] reg_addr,
    input  wire [63:0] reg_wdata,
    output wire [63:0] reg_rdata,
    output wire        reg_rvalid
);
    localparam logic [63:0] ID_VALUE = 64'h5256_4345_5850_0001;
    localparam logic [17:0] A_ID = 18'd0, A_INSN = 18'd1, A_RESULT = 18'd2, A_WR_COUNT = 18'd3;

    logic [15:0] insn_q;
    logic [63:0] wr_count_q;
    logic [63:0] rdata_q;
    logic        rvalid_q;

    // 组合展开：RV32C，无 F/D
    logic [31:0] insn32;
    logic        illegal;
    vulcan_rvc_expand #(.XLEN(32), .F_EXT(0), .D_EXT(0)) u_expand (
        .insn16 (insn_q),
        .insn32 (insn32),
        .illegal(illegal)
    );

    wire [63:0] result = {insn_q, 15'd0, illegal, insn32};

    // 读数多路器：取本沿之前的状态（同拍读写时读返回旧值）
    logic [63:0] rd_mux;
    always_comb begin
        case (reg_addr)
            A_ID:       rd_mux = ID_VALUE;
            A_INSN:     rd_mux = {48'd0, insn_q};
            A_RESULT:   rd_mux = result;
            A_WR_COUNT: rd_mux = wr_count_q;
            default:    rd_mux = 64'd0;
        endcase
    end

    wire wr_insn = reg_write && (reg_addr == A_INSN);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            insn_q     <= 16'd0;
            wr_count_q <= 64'd0;
            rdata_q    <= 64'd0;
            rvalid_q   <= 1'b0;
        end else begin
            if (wr_insn) begin
                insn_q     <= reg_wdata[15:0];
                wr_count_q <= wr_count_q + 64'd1;   // 64 位回绕，没有饱和
            end
            rvalid_q <= reg_read;
            rdata_q  <= reg_read ? rd_mux : 64'd0;
        end
    end

    assign reg_rvalid = rvalid_q & rst_n;
    assign reg_rdata  = rst_n ? rdata_q : 64'd0;
endmodule
