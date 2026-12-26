`timescale 1ns/1ps
// sort8: 8 x 16-bit stable sorter on the LongsPeak softreg shell.
// Register map, bus rules (R-1..R-7) and start/done rules (S-1..S-6): spec/architecture.md.
// Sorting core: IP library vulcan_sort_network (N=8, KEY_W=16, PAY_W=3, KEY_ORDER=0, DESCENDING=0, STABLE=1),
// copied unchanged into rtl/. Runtime signed/descending by a key transform:
//   k = x ^ (SIGNED ? 16'h8000 : 0); DESC: k = ~k; sorted ascending unsigned, stable; payload = input lane.
// Output value recovered by the inverse transform of the network's key: x = (DESC ? ~k : k) ^ (SIGNED ? 16'h8000 : 0).
//
// Timing (start accepted at edge t):
//   t     : a_v/a_key (transformed keys), cur_mode captured; busy<=1, done<=0
//   t+1   : network input register (in_q)
//   t+2..t+7 : the network's 6 stage registers
//   t+8   : the network's output buffer (m_valid in the cycle after)
//   t+9   : r_v/r_val/r_pos (decoded result register)
//   t+10  : OUT0/OUT1/POS updated, busy<=0, done<=1, SORT_COUNT+1   => D = 10
module sort8 (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [63:0] ROLE_ID = 64'h534F_5254_3800_0001;   // "SORT8", version 1

    localparam logic [17:0] A_ID     = 18'd0;
    localparam logic [17:0] A_STATUS = 18'd1;
    localparam logic [17:0] A_CTRL   = 18'd2;
    localparam logic [17:0] A_MODE   = 18'd3;
    localparam logic [17:0] A_IN0    = 18'd4;
    localparam logic [17:0] A_IN1    = 18'd5;
    localparam logic [17:0] A_COUNT  = 18'd6;
    localparam logic [17:0] A_OUT0   = 18'd8;
    localparam logic [17:0] A_OUT1   = 18'd9;
    localparam logic [17:0] A_POS    = 18'd10;

    wire rst = ~rst_n;

    // ---------------------------------------------------------------- host registers
    logic [1:0]   mode_q;          // [0] SIGNED, [1] DESC
    logic [127:0] in_q;            // lane i in [16i+15:16i]
    logic         busy_q, done_q;
    logic [31:0]  count_q;
    logic [127:0] out_q;           // output j in [16j+15:16j]
    logic [23:0]  pos_q;           // output j's lane in [3j+2:3j]

    wire wr_ctrl = reg_write & (reg_addr == A_CTRL);
    wire accept  = wr_ctrl & reg_wdata[0] & ~busy_q;   // S-1, S-5

    // ---------------------------------------------------------------- stage A: key transform
    logic         a_v;
    logic [127:0] a_key;
    logic [1:0]   cur_mode;        // the accepted sort's mode, held while busy
    wire  [15:0]  flip_in = (mode_q[0] ? 16'h8000 : 16'h0000);

    always_ff @(posedge clk) begin
        if (rst) a_v <= 1'b0;
        else     a_v <= accept;
        if (accept) cur_mode <= mode_q;
    end

    genvar gi;
    generate
        for (gi = 0; gi < 8; gi = gi + 1) begin : g_key
            wire [15:0] k0 = in_q[16*gi +: 16] ^ flip_in;
            always_ff @(posedge clk) if (accept) a_key[16*gi +: 16] <= mode_q[1] ? ~k0 : k0;
        end
    endgenerate

    // payload: the input lane number
    localparam logic [23:0] LANES = {3'd7, 3'd6, 3'd5, 3'd4, 3'd3, 3'd2, 3'd1, 3'd0};

    // ---------------------------------------------------------------- sorting network
    logic         n_valid;
    logic [127:0] n_key;
    logic [23:0]  n_pay;
    logic [7:0]   n_keep;
    logic         n_last, n_ready_unused;

    vulcan_sort_network #(
        .N(8), .KEY_W(16), .PAY_W(3), .KEY_ORDER(0), .DESCENDING(0), .STABLE(1)
    ) u_net (
        .clk     (clk),
        .rst     (rst),
        .s_valid (a_v),
        .s_ready (n_ready_unused),
        .s_key   (a_key),
        .s_pay   (LANES),
        .s_keep  (8'hFF),
        .s_last  (1'b0),
        .m_valid (n_valid),
        .m_ready (1'b1),
        .m_key   (n_key),
        .m_pay   (n_pay),
        .m_keep  (n_keep),
        .m_last  (n_last)
    );
    wire unused_net = &{1'b0, n_ready_unused, n_keep, n_last};

    // ---------------------------------------------------------------- stage R: inverse transform
    logic         r_v;
    logic [127:0] r_val;
    logic [23:0]  r_pos;
    wire  [15:0]  flip_out = (cur_mode[0] ? 16'h8000 : 16'h0000);

    always_ff @(posedge clk) begin
        if (rst) r_v <= 1'b0;
        else     r_v <= n_valid;
        if (n_valid) r_pos <= n_pay;
    end
    generate
        for (gi = 0; gi < 8; gi = gi + 1) begin : g_dec
            wire [15:0] k = n_key[16*gi +: 16];
            always_ff @(posedge clk) if (n_valid) r_val[16*gi +: 16] <= (cur_mode[1] ? ~k : k) ^ flip_out;
        end
    endgenerate

    // ---------------------------------------------------------------- host register updates
    always_ff @(posedge clk) begin
        if (rst) begin
            mode_q  <= 2'b00;
            in_q    <= '0;
            busy_q  <= 1'b0;
            done_q  <= 1'b0;
            count_q <= 32'd0;
            out_q   <= '0;
            pos_q   <= '0;
        end else begin
            if (reg_write) begin
                if (reg_addr == A_MODE) mode_q <= reg_wdata[1:0];
                if (reg_addr == A_IN0)  in_q[63:0]   <= reg_wdata;
                if (reg_addr == A_IN1)  in_q[127:64] <= reg_wdata;
            end
            if (accept) begin
                busy_q <= 1'b1;
                done_q <= 1'b0;
            end else if (r_v) begin
                busy_q  <= 1'b0;
                done_q  <= 1'b1;
                count_q <= count_q + 32'd1;
                out_q   <= r_val;
                pos_q   <= r_pos;
            end
        end
    end

    // ---------------------------------------------------------------- read port: fixed 1-cycle latency
    logic [63:0] rd_d;
    always_comb begin
        rd_d = 64'd0;
        case (reg_addr)
            A_ID:     rd_d = ROLE_ID;
            A_STATUS: rd_d = {62'd0, done_q, busy_q};
            A_MODE:   rd_d = {62'd0, mode_q};
            A_IN0:    rd_d = in_q[63:0];
            A_IN1:    rd_d = in_q[127:64];
            A_COUNT:  rd_d = {32'd0, count_q};
            A_OUT0:   rd_d = out_q[63:0];
            A_OUT1:   rd_d = out_q[127:64];
            A_POS:    rd_d = {32'd0,
                              1'b0, pos_q[23:21], 1'b0, pos_q[20:18], 1'b0, pos_q[17:15], 1'b0, pos_q[14:12],
                              1'b0, pos_q[11:9],  1'b0, pos_q[8:6],   1'b0, pos_q[5:3],   1'b0, pos_q[2:0]};
            default:  rd_d = 64'd0;   // CTRL and every undefined index read 0
        endcase
    end

    logic        rv_q;
    logic [63:0] rdata_q;
    always_ff @(posedge clk) begin
        if (rst) rv_q <= 1'b0;
        else     rv_q <= reg_read;
        if (reg_read) rdata_q <= rd_d;
    end
    assign reg_rvalid = rv_q & rst_n;     // R-7: no rvalid in any cycle rst_n is low
    assign reg_rdata  = rdata_q;
endmodule
