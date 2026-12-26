// cobs: COBS (Cheshire and Baker) encoder and decoder behind the softreg register bus of the LongsPeak card.
// spec/architecture.md is the contract of this module; the rule numbers (E-, D-, R-, W-) below are its.
// One clock clk, rst_n active low, synchronous. Reuses the IP library's vulcan_cobs_encoder and
// vulcan_cobs_decoder as they are (reset rst = !rst_n), and adds the role's own checks around the decoder:
// the 1024-byte limit and the empty frame (D-4), the slots of RESBUF and their overflow (D-6).
module cobs (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [63:0] ID_VALUE = 64'h434F_4253_0001_0000;

    localparam logic [1:0] S_IDLE  = 2'd0;
    localparam logic [1:0] S_ENC   = 2'd1;
    localparam logic [1:0] S_DEC   = 2'd2;
    localparam logic [1:0] S_DRAIN = 2'd3;

    localparam logic [1:0] E_TRUNC = 2'd1;
    localparam logic [1:0] E_LONG  = 2'd2;
    localparam logic [1:0] E_EMPTY = 2'd3;

    wire rst = !rst_n;

    // ------------------------------------------------------------------------------------------------------------
    // address decode (all 18 bits)
    // ------------------------------------------------------------------------------------------------------------
    wire a_id      = reg_addr == 18'h00000;
    wire a_status  = reg_addr == 18'h00001;
    wire a_mode    = reg_addr == 18'h00002;
    wire a_sclr    = reg_addr == 18'h00003;
    wire a_commit  = reg_addr == 18'h00004;
    wire a_go      = reg_addr == 18'h00005;
    wire a_resclr  = reg_addr == 18'h00006;
    wire a_enclen  = reg_addr == 18'h00008;
    wire a_rescnt  = reg_addr == 18'h00009;
    wire a_reslen  = reg_addr >= 18'h0000A && reg_addr <= 18'h0000D;
    wire a_cnt     = reg_addr >= 18'h00010 && reg_addr <= 18'h00018;
    wire a_tx      = reg_addr[17:7]  == 11'h020;    // 0x01000 .. 0x0107F
    wire a_din     = reg_addr[17:10] == 8'h08;      // 0x02000 .. 0x023FF
    wire a_encdata = reg_addr[17:8]  == 10'h040;    // 0x04000 .. 0x040FF
    wire a_resdata = reg_addr[17:9]  == 9'h028;     // 0x05000 .. 0x051FF
    wire a_wait    = reg_addr[17];                  // 0x20000 .. 0x3FFFF

    // ------------------------------------------------------------------------------------------------------------
    // state
    // ------------------------------------------------------------------------------------------------------------
    logic [1:0]  st;
    logic [1:0]  dcnt;
    logic        drain_enc;
    wire         busy = st != S_IDLE;

    logic        loop;
    logic        rej_s, err_s, ovf_s;
    logic [1:0]  last_err;
    logic        in_frame;
    logic [11:0] enc_len;
    logic [2:0]  res_count;
    logic [3:0][10:0] res_len;
    logic [10:0] plen;          // bytes of the frame being decoded so far, saturating at 1025
    logic        dec_frst;      // decoder framing reset (D-8), one edge after the accepted write

    logic [63:0] enc_count, good_count, err_count, err_trunc, err_long, err_empty, ovf_count, rej_count, dec_bytes;

    // ------------------------------------------------------------------------------------------------------------
    // writes and R-3 rejection
    // ------------------------------------------------------------------------------------------------------------
    wire guarded   = a_tx || a_din || a_mode || a_commit || a_go || a_resclr;
    wire commit_ok = reg_wdata >= 64'd1 && reg_wdata <= 64'd1024;
    wire go_ok     = !loop && reg_wdata >= 64'd1 && reg_wdata <= 64'd8192;
    wire idle_wr   = reg_write && !busy;
    wire wr_rej    = reg_write && ((busy && guarded) || (!busy && ((a_commit && !commit_ok) || (a_go && !go_ok))));
    wire acc_commit = idle_wr && a_commit && commit_ok;
    wire acc_go     = idle_wr && a_go && go_ok;
    wire acc_tx     = idle_wr && a_tx;
    wire acc_din    = idle_wr && a_din;
    wire acc_mode   = idle_wr && a_mode;
    wire acc_resclr = idle_wr && a_resclr;
    wire do_sclr    = reg_write && a_sclr;
    wire frm_reset  = acc_mode || acc_resclr;

    // ------------------------------------------------------------------------------------------------------------
    // TXBUF -> encoder
    // ------------------------------------------------------------------------------------------------------------
    logic [6:0]  tx_raddr;
    logic [63:0] tx_q;
    cobs_sdp_ram #(.AW(7), .DW(64)) u_txbuf (
        .clk(clk), .we(acc_tx), .waddr(reg_addr[6:0]), .wdata(reg_wdata), .raddr(tx_raddr), .q(tx_q)
    );

    logic       txf_valid, txf_last, txf_busy, enc_s_ready;
    logic [7:0] txf_data;
    cobs_feeder #(.AW(7), .LW(11)) u_txfeed (
        .clk(clk), .rst(rst), .start(acc_commit), .len(reg_wdata[10:0]),
        .valid(txf_valid), .ready(enc_s_ready), .data(txf_data), .last(txf_last), .busy(txf_busy),
        .raddr(tx_raddr), .q(tx_q)
    );

    logic       enc_m_valid, enc_m_ready;
    logic [7:0] enc_m_data;
    vulcan_cobs_encoder u_enc (
        .clk(clk), .rst(rst),
        .s_valid(txf_valid), .s_ready(enc_s_ready), .s_data(txf_data), .s_last(txf_last), .s_empty(1'b0),
        .m_valid(enc_m_valid), .m_ready(enc_m_ready), .m_data(enc_m_data)
    );

    // ------------------------------------------------------------------------------------------------------------
    // DINBUF -> decoder (direct mode)
    // ------------------------------------------------------------------------------------------------------------
    logic [9:0]  din_raddr;
    logic [63:0] din_q;
    cobs_sdp_ram #(.AW(10), .DW(64)) u_dinbuf (
        .clk(clk), .we(acc_din), .waddr(reg_addr[9:0]), .wdata(reg_wdata), .raddr(din_raddr), .q(din_q)
    );

    logic       dinf_valid, dinf_last, dinf_busy, dinf_ready;
    logic [7:0] dinf_data;
    cobs_feeder #(.AW(10), .LW(14)) u_dinfeed (
        .clk(clk), .rst(rst), .start(acc_go), .len(reg_wdata[13:0]),
        .valid(dinf_valid), .ready(dinf_ready), .data(dinf_data), .last(dinf_last), .busy(dinf_busy),
        .raddr(din_raddr), .q(din_q)
    );

    // decoder input: the encoder's output in loop mode (E-4), DINBUF's bytes in direct mode
    logic       dec_s_valid, dec_s_ready;
    logic [7:0] dec_s_data;
    assign dec_s_valid = loop ? enc_m_valid : dinf_valid;
    assign dec_s_data  = loop ? enc_m_data  : dinf_data;
    assign dinf_ready  = !loop && dec_s_ready;
    assign enc_m_ready = loop ? dec_s_ready : 1'b1;

    logic       dec_m_valid, dec_m_last, dec_m_empty, dec_m_err;
    logic [7:0] dec_m_data;
    vulcan_cobs_decoder u_dec (
        .clk(clk), .rst(rst || dec_frst),
        .s_valid(dec_s_valid), .s_ready(dec_s_ready), .s_data(dec_s_data),
        .m_valid(dec_m_valid), .m_ready(1'b1), .m_data(dec_m_data), .m_last(dec_m_last),
        .m_empty(dec_m_empty), .m_err(dec_m_err)
    );

    wire enc_out  = enc_m_valid && enc_m_ready;        // an encoded byte, written to ENCBUF (E-2)
    wire enc_done = enc_out && enc_m_data == 8'd0;     // the delimiter: the only 00 the encoder sends
    wire dec_take = dec_s_valid && dec_s_ready;
    wire dinf_done = dinf_valid && dinf_ready && dinf_last;

    // ------------------------------------------------------------------------------------------------------------
    // ENCBUF: each encoded byte rewrites its whole word, combined with the bytes of the word before it (encw)
    // ------------------------------------------------------------------------------------------------------------
    logic [7:0][7:0] encw, encw_next;
    always_comb begin
        encw_next = encw;
        encw_next[enc_len[2:0]] = enc_m_data;
    end
    logic [63:0] enc_q;
    cobs_sdp_ram #(.AW(8), .DW(64)) u_encbuf (
        .clk(clk), .we(enc_out), .waddr(enc_len[10:3]), .wdata(encw_next), .raddr(reg_addr[7:0]), .q(enc_q)
    );

    // ------------------------------------------------------------------------------------------------------------
    // decoder output: the role's checks (D-3, D-4) and the slots (D-6)
    // ------------------------------------------------------------------------------------------------------------
    wire        dbyte  = dec_m_valid && !dec_m_empty;          // this beat carries a byte of the frame
    wire        dlast  = dec_m_valid && dec_m_last;            // the frame's last beat (its delimiter came)
    wire [10:0] dtotal = plen + {10'd0, dbyte};                // the frame's length at its last beat (plen <= 1025)
    wire        d_over = plen[10] && (plen != 11'd1024 || dbyte);  // more than 1024 bytes
    wire        d_trunc = dlast && dec_m_err;
    wire        d_long  = dlast && !dec_m_err && d_over;
    wire        d_empty = dlast && !dec_m_err && !d_over && dtotal == 11'd0;
    wire        d_good  = dlast && !dec_m_err && !d_over && dtotal != 11'd0;
    wire        d_bad   = d_trunc || d_long || d_empty;
    // a byte is written only below position 1024 and only into a slot that exists: an over-long frame stops in its
    // own slot, and nothing is written while all 4 slots are full
    wire        res_we  = dbyte && !plen[10] && !res_count[2];

    logic [7:0][7:0] resw, resw_next;
    always_comb begin
        resw_next = resw;
        resw_next[plen[2:0]] = dec_m_data;
    end
    wire [8:0] res_waddr = {res_count[1:0], plen[9:3]};
    logic [63:0] res_q;
    cobs_sdp_ram #(.AW(9), .DW(64)) u_resbuf (
        .clk(clk), .we(res_we), .waddr(res_waddr), .wdata(resw_next), .raddr(reg_addr[8:0]), .q(res_q)
    );

    // ------------------------------------------------------------------------------------------------------------
    // engine, counters, status
    // ------------------------------------------------------------------------------------------------------------
    always_ff @(posedge clk) begin
        if (rst) begin
            st         <= S_IDLE;
            dcnt       <= 2'd0;
            drain_enc  <= 1'b0;
            loop       <= 1'b0;
            rej_s      <= 1'b0;
            err_s      <= 1'b0;
            ovf_s      <= 1'b0;
            last_err   <= 2'd0;
            in_frame   <= 1'b0;
            enc_len    <= '0;
            res_count  <= '0;
            res_len    <= '0;
            plen       <= '0;
            dec_frst   <= 1'b0;
            encw       <= '0;
            resw       <= '0;
            enc_count  <= '0;
            good_count <= '0;
            err_count  <= '0;
            err_trunc  <= '0;
            err_long   <= '0;
            err_empty  <= '0;
            ovf_count  <= '0;
            rej_count  <= '0;
            dec_bytes  <= '0;
        end else begin
            dec_frst <= frm_reset;

            // engine (E-1, E-5, D-1, D-7)
            case (st)
                S_IDLE: begin
                    if (acc_commit) begin
                        st        <= S_ENC;
                        drain_enc <= 1'b1;
                    end else if (acc_go) begin
                        st        <= S_DEC;
                        drain_enc <= 1'b0;
                    end
                end
                S_ENC: if (enc_done) begin
                    st   <= S_DRAIN;
                    dcnt <= 2'd0;
                end
                S_DEC: if (dinf_done) begin
                    st   <= S_DRAIN;
                    dcnt <= 2'd0;
                end
                default: begin
                    // the last input byte was taken by the decoder at the edge that entered S_DRAIN; its beat is
                    // counted at the next edge; busy clears one edge after that
                    dcnt <= dcnt + 2'd1;
                    if (dcnt == 2'd1) begin
                        st <= S_IDLE;
                        if (drain_enc) enc_count <= enc_count + 64'd1;
                    end
                end
            endcase

            // MODE (D-8)
            if (acc_mode) loop <= reg_wdata[0];

            // rejection (R-3) and STICKY_CLEAR; an event at the same edge as a clear wins
            if (do_sclr) begin
                rej_s    <= 1'b0;
                err_s    <= 1'b0;
                ovf_s    <= 1'b0;
                last_err <= 2'd0;
            end
            if (wr_rej) begin
                rej_s     <= 1'b1;
                rej_count <= rej_count + 64'd1;
            end

            // encoder output (E-1, E-2)
            if (acc_commit) begin
                enc_len <= '0;
            end else if (enc_out) begin
                enc_len <= enc_len + 12'd1;
                encw    <= encw_next;
            end

            // decoder input
            if (dec_take) begin
                dec_bytes <= dec_bytes + 64'd1;
                in_frame  <= dec_s_data != 8'd0;
            end

            // decoder output (D-3 .. D-6)
            if (dbyte) resw <= resw_next;
            if (dec_m_valid) begin
                if (dec_m_last) plen <= '0;
                else if (plen != 11'd1025) plen <= plen + 11'd1;
            end
            if (d_bad) begin
                err_s     <= 1'b1;
                err_count <= err_count + 64'd1;
            end
            if (d_trunc) begin
                err_trunc <= err_trunc + 64'd1;
                last_err  <= E_TRUNC;
            end
            if (d_long) begin
                err_long <= err_long + 64'd1;
                last_err <= E_LONG;
            end
            if (d_empty) begin
                err_empty <= err_empty + 64'd1;
                last_err  <= E_EMPTY;
            end
            if (d_good) begin
                if (!res_count[2]) begin
                    res_len[res_count[1:0]] <= dtotal;
                    res_count  <= res_count + 3'd1;
                    good_count <= good_count + 64'd1;
                end else begin
                    ovf_count <= ovf_count + 64'd1;
                    ovf_s     <= 1'b1;
                end
            end

            // framing reset (D-8): only accepted when idle, so no beat meets it
            if (frm_reset) begin
                plen     <= '0;
                in_frame <= 1'b0;
            end
            if (acc_resclr) res_count <= '0;
        end
    end

    wire [63:0] status = {46'd0, last_err, 5'd0, res_count, 1'b0, res_count == 3'd4, in_frame,
                          ovf_s, err_s, rej_s, loop, busy};

    // ------------------------------------------------------------------------------------------------------------
    // reads (R-1, R-5): at the read's edge t the registers are captured (and the RAMs read at reg_addr);
    // at t+1 the RAM word is masked and registered with rvalid, so the host samples rvalid at t+2
    // ------------------------------------------------------------------------------------------------------------
    wire [1:0] rlk = reg_addr[1:0] + 2'd2;      // RES_LEN[k] at 0xA + k: 0xA..0xD -> 0..3
    logic [63:0] rmux;
    always_comb begin
        rmux = 64'd0;
        if (a_id)     rmux = ID_VALUE;
        if (a_status) rmux = status;
        if (a_mode)   rmux = {63'd0, loop};
        if (a_enclen) rmux = {52'd0, enc_len};
        if (a_rescnt) rmux = {61'd0, res_count};
        if (a_reslen && {1'b0, rlk} < res_count)
                      rmux = {53'd0, res_len[rlk]};
        if (a_cnt) begin
            case (reg_addr[3:0])
                4'h0: rmux = enc_count;
                4'h1: rmux = good_count;
                4'h2: rmux = err_count;
                4'h3: rmux = err_trunc;
                4'h4: rmux = err_long;
                4'h5: rmux = err_empty;
                4'h6: rmux = ovf_count;
                4'h7: rmux = rej_count;
                default: rmux = dec_bytes;
            endcase
        end
    end

    // the valid length a RAM window's word is masked to, as of the read's edge
    wire [1:0]  rk      = reg_addr[8:7];
    wire [11:0] res_vl  = ({1'b0, rk} < res_count) ? {1'b0, res_len[rk]} : 12'd0;

    logic        p1, p1_ram;
    logic [63:0] p1_val;
    logic [11:0] p1_len;
    logic [7:0]  p1_w;
    logic        p1_byp;        // the word read was written at the read's edge: take the written word
    logic [63:0] p1_bypd, p1_q;
    logic        p1_isenc;
    logic        p2;
    logic [63:0] rdata_q;

    logic        wpend;
    logic [9:0]  wcnt;
    wire         wfire = wpend && wcnt != 10'd0 && (!busy || wcnt == 10'd959);

    always_ff @(posedge clk) begin
        if (rst) begin
            p1      <= 1'b0;
            p2      <= 1'b0;
            wpend   <= 1'b0;
            wcnt    <= '0;
        end else begin
            p1 <= reg_read && !a_wait;
            p2 <= p1;
            // WAIT (W-1): wcnt is the number of edges since the read's; answer in the cycle after edge t+k-1
            // (sampled at t+k) once busy reads 0 there, k >= 2, or at k = 960
            if (reg_read && a_wait) begin
                wpend <= 1'b1;
                wcnt  <= '0;
            end else if (wpend) begin
                if (wfire) wpend <= 1'b0;
                else       wcnt  <= wcnt + 10'd1;
            end
        end
    end

    always_ff @(posedge clk) begin
        p1_ram   <= a_encdata || a_resdata;
        p1_isenc <= a_encdata;
        p1_val   <= rmux;
        p1_len   <= a_encdata ? enc_len : res_vl;
        p1_w     <= a_encdata ? reg_addr[7:0] : {1'b0, reg_addr[6:0]};
        p1_byp   <= a_encdata ? (enc_out && enc_len[10:3] == reg_addr[7:0])
                              : (res_we && res_waddr == reg_addr[8:0]);
        p1_bypd  <= a_encdata ? encw_next : resw_next;
    end

    always_comb p1_q = p1_byp ? p1_bypd : (p1_isenc ? enc_q : res_q);

    logic [63:0] masked;
    genvar gi;
    generate
        for (gi = 0; gi < 8; gi = gi + 1) begin : g_mask
            localparam logic [2:0] BI = gi;
            assign masked[8*gi +: 8] = ({1'b0, p1_w, BI} < p1_len) ? p1_q[8*gi +: 8] : 8'd0;
        end
    endgenerate

    always_ff @(posedge clk) rdata_q <= p1_ram ? masked : p1_val;

    // R-4: no rvalid while rst_n is low; reads in flight are dropped by the reset above
    assign reg_rvalid = rst_n && (p2 || wfire);
    assign reg_rdata  = wfire ? status : rdata_q;

    wire unused = &{1'b0, txf_busy, dinf_busy, reg_wdata[63:14]};
endmodule
