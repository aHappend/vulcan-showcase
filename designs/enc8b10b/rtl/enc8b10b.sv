// enc8b10b: IEEE 802.3 clause 36 8b/10b encoder + decoder behind the softreg register bus (spec/architecture.md).
//
// Datapath (no buffer, no back-pressure in front of or between the coders: one byte / code group per clock):
//   edge W  : TX_BYTE  -> encode at enc_rd, enc_rd updated, code group into the stage register s1
//             RX_CODE  -> code group into s1 (encoder untouched)
//   edge W+1: s1 decoded at dec_rd; dec_rd, the 64-entry result FIFO (push), the error counters and TOTAL updated
//   so a read sampled at edge W+2 sees the result: L = 2.
// Reads: registered, reg_rvalid exactly one cycle after the read's edge, data = the state before that edge.
// Same-edge conflicts: the later access wins (RD write over the decoder's RD update; CLEAR bitwise over push/count).
// The code tables are the IP library's vulcan_codec_8b10b_pkg (copied unchanged), called by package scope.
`timescale 1ns/1ps
module enc8b10b (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    /* verilator lint_off UNUSEDSIGNAL */  // only bits [9:0] of a write are meaningful
    input  logic [63:0] reg_wdata,
    /* verilator lint_on UNUSEDSIGNAL */
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    // ---------------------------------------------------------------- register indexes (§4)
    localparam logic [17:0] A_ID       = 18'd0;
    localparam logic [17:0] A_TX_BYTE  = 18'd1;
    localparam logic [17:0] A_RX_CODE  = 18'd2;
    localparam logic [17:0] A_RD       = 18'd3;
    localparam logic [17:0] A_STATUS   = 18'd4;
    localparam logic [17:0] A_POP      = 18'd5;
    localparam logic [17:0] A_CLEAR    = 18'd6;
    localparam logic [17:0] A_CNT_CERR = 18'd7;
    localparam logic [17:0] A_CNT_DERR = 18'd8;
    localparam logic [17:0] A_CNT_KERR = 18'd9;
    localparam logic [17:0] A_TOTAL    = 18'd10;

    localparam logic [63:0] ID_VALUE = 64'h454E_4338_4231_3042;  // "ENC8B10B"
    localparam int          DEPTH    = 64;
    localparam logic [31:0] CNT_MAX  = 32'hFFFF_FFFF;

    // ---------------------------------------------------------------- access decode
    logic wr_tx, wr_rx, wr_rd, wr_clr, rd_pop;
    assign wr_tx  = reg_write && reg_addr == A_TX_BYTE;
    assign wr_rx  = reg_write && reg_addr == A_RX_CODE;
    assign wr_rd  = reg_write && reg_addr == A_RD;
    assign wr_clr = reg_write && reg_addr == A_CLEAR;
    assign rd_pop = reg_read  && reg_addr == A_POP;

    // ---------------------------------------------------------------- state
    logic        enc_rd, dec_rd;
    // stage register between the encoder and the decoder
    logic        s1_valid, s1_src, s1_kerr, s1_erd;
    logic [9:0]  s1_code;
    // result FIFO: 25-bit entries (§5 bits [24:0]); storage not reset (never read while empty)
    logic [24:0] mem [DEPTH];
    logic [5:0]  wr_ptr, rd_ptr;
    logic [6:0]  level;
    logic        ovf;
    // counters
    logic [31:0] cnt_cerr, cnt_derr, cnt_kerr;
    logic [63:0] total;

    // ---------------------------------------------------------------- encoder (edge W)
    logic        tx_k_flag, tx_k_ok, tx_kerr;
    logic [7:0]  tx_byte;
    logic [10:0] enc_out;  // {rd after, code}
    assign tx_byte   = reg_wdata[7:0];
    assign tx_k_flag = reg_wdata[8];
    assign tx_k_ok   = vulcan_codec_8b10b_pkg::k_valid(tx_byte);
    assign tx_kerr   = tx_k_flag && !tx_k_ok;
    // an illegal K sends the byte's data code group
    assign enc_out   = vulcan_codec_8b10b_pkg::encode(tx_byte, tx_k_flag && tx_k_ok, enc_rd);

    // ---------------------------------------------------------------- decoder (edge W+1)
    logic [12:0] dec_out;  // {cerr, derr, known after (unused), rd after, k, byte}
    logic        d_cerr, d_derr, d_rd, d_k;
    logic [7:0]  d_byte;
    /* verilator lint_off UNUSEDSIGNAL */
    logic        d_known;  // the decoder's RD is always known here (known = 1)
    /* verilator lint_on UNUSEDSIGNAL */
    assign dec_out = vulcan_codec_8b10b_pkg::decode(s1_code, dec_rd, 1'b1);
    assign {d_cerr, d_derr, d_known, d_rd, d_k, d_byte} = dec_out;

    logic [24:0] entry;
    assign entry = {s1_src, d_rd, s1_erd, s1_kerr, d_derr, d_cerr, d_k, d_byte, s1_code};

    // ---------------------------------------------------------------- FIFO control
    logic clr_buf, clr_cerr, clr_derr, clr_kerr;
    assign clr_buf  = wr_clr && reg_wdata[0];
    assign clr_cerr = wr_clr && reg_wdata[1];
    assign clr_derr = wr_clr && reg_wdata[2];
    assign clr_kerr = wr_clr && reg_wdata[3];

    logic full, empty, push_ok, pop_ok;
    assign full    = level == 7'(DEPTH);
    assign empty   = level == 7'd0;
    assign push_ok = s1_valid && !full;   // full judged on the level before the edge, whatever a POP does
    assign pop_ok  = rd_pop && !empty;    // an empty FIFO pops nothing; a same-edge push stays

    // ---------------------------------------------------------------- read mux (state before the read's edge)
    logic [63:0] rd_mux;
    always_comb begin
        case (reg_addr)
            A_ID:       rd_mux = ID_VALUE;
            A_RD:       rd_mux = {62'd0, dec_rd, enc_rd};
            A_STATUS:   rd_mux = {55'd0, ovf, 1'b0, level};
            A_POP:      rd_mux = empty ? 64'd0 : {32'd0, 1'b1, 6'd0, mem[rd_ptr]};
            A_CNT_CERR: rd_mux = {32'd0, cnt_cerr};
            A_CNT_DERR: rd_mux = {32'd0, cnt_derr};
            A_CNT_KERR: rd_mux = {32'd0, cnt_kerr};
            A_TOTAL:    rd_mux = total;
            default:    rd_mux = 64'd0;  // TX_BYTE, RX_CODE, CLEAR and unmapped indexes read 0
        endcase
    end

    // ---------------------------------------------------------------- sequential
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            enc_rd     <= 1'b0;
            dec_rd     <= 1'b0;
            s1_valid   <= 1'b0;
            s1_src     <= 1'b0;
            s1_kerr    <= 1'b0;
            s1_erd     <= 1'b0;
            s1_code    <= 10'd0;
            wr_ptr     <= 6'd0;
            rd_ptr     <= 6'd0;
            level      <= 7'd0;
            ovf        <= 1'b0;
            cnt_cerr   <= 32'd0;
            cnt_derr   <= 32'd0;
            cnt_kerr   <= 32'd0;
            total      <= 64'd0;
            reg_rvalid <= 1'b0;
            reg_rdata  <= 64'd0;
        end else begin
            // ---- edge W: encoder / stage register
            s1_valid <= wr_tx || wr_rx;
            if (wr_tx) begin
                s1_code <= enc_out[9:0];
                s1_erd  <= enc_out[10];
                s1_kerr <= tx_kerr;
                s1_src  <= 1'b0;
            end else if (wr_rx) begin
                s1_code <= reg_wdata[9:0];
                s1_erd  <= 1'b0;
                s1_kerr <= 1'b0;
                s1_src  <= 1'b1;
            end

            // encoder RD: TX_BYTE and an RD write never share an edge (one write per cycle)
            if (wr_rd && reg_wdata[8]) enc_rd <= reg_wdata[0];
            else if (wr_tx)            enc_rd <= enc_out[10];

            // ---- edge W+1: decoder RD; a same-edge RD write wins
            if (wr_rd && reg_wdata[9]) dec_rd <= reg_wdata[1];
            else if (s1_valid)         dec_rd <= d_rd;

            // ---- result FIFO; CLEAR[0] wins over the same-edge push and POP
            if (clr_buf) begin
                wr_ptr <= 6'd0;
                rd_ptr <= 6'd0;
                level  <= 7'd0;
                ovf    <= 1'b0;
            end else begin
                if (push_ok) wr_ptr <= wr_ptr + 6'd1;
                if (pop_ok)  rd_ptr <= rd_ptr + 6'd1;
                level <= level + 7'(push_ok) - 7'(pop_ok);
                if (s1_valid && full) ovf <= 1'b1;
            end

            // ---- error counters, saturating; a set CLEAR bit wins and the event is not counted
            if (clr_cerr)                                     cnt_cerr <= 32'd0;
            else if (s1_valid && d_cerr && cnt_cerr != CNT_MAX) cnt_cerr <= cnt_cerr + 32'd1;
            if (clr_derr)                                     cnt_derr <= 32'd0;
            else if (s1_valid && d_derr && cnt_derr != CNT_MAX) cnt_derr <= cnt_derr + 32'd1;
            if (clr_kerr)                                     cnt_kerr <= 32'd0;
            else if (s1_valid && s1_kerr && cnt_kerr != CNT_MAX) cnt_kerr <= cnt_kerr + 32'd1;

            // ---- TOTAL: every group through the decoder, dropped ones too; never cleared
            if (s1_valid) total <= total + 64'd1;

            // ---- read port: one-cycle latency
            reg_rvalid <= reg_read;
            if (reg_read) reg_rdata <= rd_mux;
        end
    end

    // FIFO storage: written on an accepted push, no reset
    always_ff @(posedge clk) begin
        if (rst_n && push_ok && !clr_buf) mem[wr_ptr] <= entry;
    end
endmodule
