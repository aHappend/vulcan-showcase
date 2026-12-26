// crc32_stream: softreg shell 上的 CRC-32（IEEE 802.3，反射多项式 0xEDB88320，
// 初值 0xFFFFFFFF，输出取反，与 zlib.crc32 一致）流式单元。
//
// 寄存器（18 位编号全位译码）：
//   0 START       只写  开始新帧：s=0xFFFFFFFF，COUNT=0，p=8；读出 0
//   1 DATA        只写  吸收低 p 字节（byte k = wdata[8k+7:8k]，byte 0 先算），COUNT+=p，p:=8；读出 0
//   2 LAST_BYTES  只写  整 64 位值 v，1..8 时 p:=v，否则忽略；读出 0
//   3 CRC         只读  [31:0] = ~s，[63:32] = 0
//   4 COUNT       只读  当前帧已吸收字节数（64 位）
//   其余          读出 0，写入忽略
//
// 流水（spec/architecture.md §4）：
//   沿 t   ：接受读写，打入第 1 级（有效位受 rst_n 清零），同时完成地址译码。
//   沿 t+1 ：写作用到状态（s、COUNT、p）；读按沿 t+1 之前的状态（= 沿 <= t-1 的写之后）选出，
//            打入 reg_rdata / reg_rvalid。
//   沿 t+2 ：shell 采到 reg_rvalid=1 与 reg_rdata（读延迟 2）。
// 复位为同步：rst_n=0 的沿清第 1 级有效位、状态和 reg_rvalid，在途读不再应答。
module crc32_stream (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);

    localparam logic [31:0] POLY     = 32'hEDB88320;
    localparam logic [31:0] CRC_INIT = 32'hFFFFFFFF;

    // ---------------- 第 1 级：接受与译码 ----------------
    logic        s1_wr_start, s1_wr_data, s1_wr_lb;
    logic        s1_lb_ok;
    logic [3:0]  s1_lb_val;
    logic [63:0] s1_wdata;
    logic        s1_rd;
    logic        s1_rd_crc, s1_rd_count;

    logic a_start, a_data, a_lb, a_crc, a_count;
    assign a_start = (reg_addr == 18'd0);
    assign a_data  = (reg_addr == 18'd1);
    assign a_lb    = (reg_addr == 18'd2);
    assign a_crc   = (reg_addr == 18'd3);
    assign a_count = (reg_addr == 18'd4);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s1_wr_start <= 1'b0;
            s1_wr_data  <= 1'b0;
            s1_wr_lb    <= 1'b0;
            s1_rd       <= 1'b0;
            s1_rd_crc   <= 1'b0;
            s1_rd_count <= 1'b0;
        end else begin
            s1_wr_start <= reg_write & a_start;
            s1_wr_data  <= reg_write & a_data;
            s1_wr_lb    <= reg_write & a_lb;
            s1_rd       <= reg_read;
            s1_rd_crc   <= reg_read & a_crc;
            s1_rd_count <= reg_read & a_count;
        end
    end

    // 数据通路寄存器不需要复位（有效位已清）
    always_ff @(posedge clk) begin
        s1_wdata  <= reg_wdata;
        s1_lb_val <= reg_wdata[3:0];
        s1_lb_ok  <= (reg_wdata[63:4] == 60'd0) && (reg_wdata[3:0] >= 4'd1) && (reg_wdata[3:0] <= 4'd8);
    end

    // ---------------- 状态 ----------------
    logic [31:0] crc_s;     // 内部状态（未取反）
    logic [63:0] count_q;
    logic [3:0]  p_q;       // 待用 LAST_BYTES，1..8

    // 吸收一个字节
    function automatic logic [31:0] crc_byte(input logic [31:0] s, input logic [7:0] b);
        logic [31:0] c;
        c = s ^ {24'd0, b};
        for (int i = 0; i < 8; i++) begin
            c = c[0] ? ((c >> 1) ^ POLY) : (c >> 1);
        end
        return c;
    endfunction

    // 吸收 1..8 字节的链式结果：chain[k] = 吸收 byte 0..k-1 之后的状态
    logic [31:0] chain [0:8];
    always_comb begin
        chain[0] = crc_s;
        for (int k = 0; k < 8; k++) begin
            chain[k+1] = crc_byte(chain[k], s1_wdata[8*k +: 8]);
        end
    end

    logic [31:0] crc_next;
    always_comb begin
        unique case (p_q)
            4'd1:    crc_next = chain[1];
            4'd2:    crc_next = chain[2];
            4'd3:    crc_next = chain[3];
            4'd4:    crc_next = chain[4];
            4'd5:    crc_next = chain[5];
            4'd6:    crc_next = chain[6];
            4'd7:    crc_next = chain[7];
            default: crc_next = chain[8];
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            crc_s   <= CRC_INIT;
            count_q <= 64'd0;
            p_q     <= 4'd8;
        end else if (s1_wr_start) begin
            crc_s   <= CRC_INIT;
            count_q <= 64'd0;
            p_q     <= 4'd8;
        end else if (s1_wr_data) begin
            crc_s   <= crc_next;
            count_q <= count_q + {60'd0, p_q};
            p_q     <= 4'd8;
        end else if (s1_wr_lb && s1_lb_ok) begin
            p_q     <= s1_lb_val;
        end
    end

    // ---------------- 第 2 级：读出 ----------------
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rvalid <= 1'b0;
            reg_rdata  <= 64'd0;
        end else begin
            reg_rvalid <= s1_rd;
            if (s1_rd_crc)
                reg_rdata <= {32'd0, ~crc_s};
            else if (s1_rd_count)
                reg_rdata <= count_q;
            else
                reg_rdata <= 64'd0;
        end
    end

endmodule
