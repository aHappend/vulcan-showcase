// packbits_engine: the byte-serial PackBits encoder (spec §5) and decoder (spec §6).
//
// Input:  IN_BUF (64-bit words, little-endian bytes) read through in_raddr / in_q (RAM latency 1).
//         A byte stream over it: cur_word holds the word of byte p, in_q the next word (prefetch).
// Output: one byte write a cycle to OUT_BUF (wr_v / wr_pos / wr_data, registered here; the RAM
//         lanes write it on the next edge).
// Handshake: start (one cycle, only while idle) latches the operation; fin is high for exactly
//         one cycle, in state S_FIN2, two cycles after the last write request, so the last RAM
//         write is on the edge before the edge that sees fin (spec §4: last write <= d-1).
module packbits_engine (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        start,
    input  logic        start_dec,
    input  logic [13:0] start_len,   // 0..8192 (checked by the top)
    input  logic [12:0] start_omax,  // 0..4096 (checked by the top)
    output logic [9:0]  in_raddr,
    input  logic [63:0] in_q,
    output logic        wr_v,
    output logic [12:0] wr_pos,
    output logic [7:0]  wr_data,
    output logic        fin,
    output logic [12:0] res_len,
    output logic        res_trunc,
    output logic        res_over
);
    typedef enum logic [4:0] {
        S_IDLE   = 5'd0,
        S_INIT1  = 5'd1,
        S_INIT2  = 5'd2,
        E_READ   = 5'd3,
        E_RUN1   = 5'd4,
        E_RUN2   = 5'd5,
        E_RUN3   = 5'd6,
        E_APP    = 5'd7,
        E_LIT7F  = 5'd8,
        E_NEXT   = 5'd9,
        E_FLUSHF = 5'd10,
        D_CTRL   = 5'd11,
        D_CHECK  = 5'd12,
        D_LIT    = 5'd13,
        D_REPB   = 5'd14,
        D_REPW   = 5'd15,
        S_FIN1   = 5'd16,
        S_FIN2   = 5'd17
    } st_t;

    localparam logic [1:0] AFT_NEW   = 2'd0;  // after the run: start a new run with nb
    localparam logic [1:0] AFT_ZERO  = 2'd1;  // after a 128-byte run chunk: no run open
    localparam logic [1:0] AFT_FINAL = 2'd2;  // end of input: flush the literal and finish

    st_t         st;
    logic        dec;
    logic [13:0] len;
    logic [12:0] omax;

    // byte stream
    logic [13:0] p;
    logic [63:0] cur_word;
    logic [7:0]  b;
    logic        at_end;
    logic        cons;

    // encoder
    logic [7:0]  rb, nb, rc;
    logic [7:0]  lit_cnt;
    logic [12:0] lit_hdr;
    logic [12:0] wp;        // next output position (encoder and decoder)
    logic [1:0]  app_cnt;
    logic [1:0]  aft;

    // decoder
    logic [7:0]  n;         // bytes of the segment still to write (1..128)
    logic [7:0]  need;      // input bytes the segment needs after its control byte
    logic        is_lit;
    logic [7:0]  rbyte;

    always_comb begin
        case (p[2:0])
            3'd0: b = cur_word[7:0];
            3'd1: b = cur_word[15:8];
            3'd2: b = cur_word[23:16];
            3'd3: b = cur_word[31:24];
            3'd4: b = cur_word[39:32];
            3'd5: b = cur_word[47:40];
            3'd6: b = cur_word[55:48];
            default: b = cur_word[63:56];
        endcase
    end

    assign at_end = (p == len);
    assign cons   = ((st == E_READ || st == D_CTRL) && !at_end) || st == D_LIT || st == D_REPB;
    assign fin    = (st == S_FIN2);

    // byte stream: p, cur_word (word p>>3) and the prefetch address (word p>>3 + 1)
    always_ff @(posedge clk) begin
        if (start) begin
            p        <= 14'd0;
            in_raddr <= 10'd0;
        end else if (st == S_INIT1) begin
            in_raddr <= 10'd1;
        end else if (st == S_INIT2) begin
            cur_word <= in_q;                     // word 0
        end else if (cons) begin
            p <= p + 14'd1;
            if (p[2:0] == 3'd7) begin
                cur_word <= in_q;                 // the next word, prefetched
                in_raddr <= in_raddr + 10'd1;
            end
        end
    end

    // decoder checks (D_CHECK)
    logic [13:0] o_plus_n;
    logic        over_c, trunc_c;
    assign o_plus_n = {1'b0, wp} + {6'd0, n};
    assign over_c   = o_plus_n > {1'b0, omax};
    assign trunc_c  = (len - p) < {6'd0, need};

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            st        <= S_IDLE;
            wr_v      <= 1'b0;
            res_len   <= 13'd0;
            res_trunc <= 1'b0;
            res_over  <= 1'b0;
        end else begin
            wr_v <= 1'b0;
            case (st)
                S_IDLE: begin
                    if (start) begin
                        st        <= S_INIT1;
                        dec       <= start_dec;
                        len       <= start_len;
                        omax      <= start_omax;
                        wp        <= 13'd0;
                        rc        <= 8'd0;
                        lit_cnt   <= 8'd0;
                        res_len   <= 13'd0;
                        res_trunc <= 1'b0;
                        res_over  <= 1'b0;
                    end
                end
                S_INIT1: st <= S_INIT2;
                S_INIT2: st <= dec ? D_CTRL : E_READ;

                // ---------------- encoder ----------------
                E_READ: begin
                    if (at_end) begin
                        aft <= AFT_FINAL;
                        if (rc >= 8'd3) st <= E_RUN1;
                        else if (rc != 8'd0) begin
                            app_cnt <= rc[1:0];
                            st      <= E_APP;
                        end else st <= E_FLUSHF;
                    end else if (rc == 8'd0) begin
                        rb <= b;
                        rc <= 8'd1;
                    end else if (b == rb) begin
                        rc <= rc + 8'd1;
                        if (rc == 8'd127) begin          // run chunk of 128: emit it now
                            aft <= AFT_ZERO;
                            st  <= E_RUN1;
                        end
                    end else begin                       // the run of rb ends
                        nb  <= b;
                        aft <= AFT_NEW;
                        if (rc >= 8'd3) st <= E_RUN1;
                        else begin
                            app_cnt <= rc[1:0];
                            st      <= E_APP;
                        end
                    end
                end
                E_RUN1: begin                            // close the open literal (backfill)
                    if (lit_cnt != 8'd0) begin
                        wr_v    <= 1'b1;
                        wr_pos  <= lit_hdr;
                        wr_data <= lit_cnt - 8'd1;
                        lit_cnt <= 8'd0;
                    end
                    st <= E_RUN2;
                end
                E_RUN2: begin                            // run control byte 1 - rc
                    wr_v    <= 1'b1;
                    wr_pos  <= wp;
                    wr_data <= 8'd1 - rc;
                    wp      <= wp + 13'd1;
                    st      <= E_RUN3;
                end
                E_RUN3: begin
                    wr_v    <= 1'b1;
                    wr_pos  <= wp;
                    wr_data <= rb;
                    wp      <= wp + 13'd1;
                    st      <= E_NEXT;
                end
                E_APP: begin                             // one byte of rb into the literal
                    if (lit_cnt == 8'd0) begin
                        lit_hdr <= wp;                   // reserve the control byte
                        wr_pos  <= wp + 13'd1;
                        wp      <= wp + 13'd2;
                    end else begin
                        wr_pos  <= wp;
                        wp      <= wp + 13'd1;
                    end
                    wr_v    <= 1'b1;
                    wr_data <= rb;
                    lit_cnt <= lit_cnt + 8'd1;
                    app_cnt <= app_cnt - 2'd1;
                    if (lit_cnt == 8'd127) st <= E_LIT7F;
                    else if (app_cnt == 2'd1) st <= E_NEXT;
                end
                E_LIT7F: begin                           // a literal of 128 is cut
                    wr_v    <= 1'b1;
                    wr_pos  <= lit_hdr;
                    wr_data <= 8'h7F;
                    lit_cnt <= 8'd0;
                    st      <= (app_cnt == 2'd0) ? E_NEXT : E_APP;
                end
                E_NEXT: begin
                    case (aft)
                        AFT_NEW: begin
                            rb <= nb;
                            rc <= 8'd1;
                            st <= E_READ;
                        end
                        AFT_ZERO: begin
                            rc <= 8'd0;
                            st <= E_READ;
                        end
                        default: begin
                            rc <= 8'd0;
                            st <= E_FLUSHF;
                        end
                    endcase
                end
                E_FLUSHF: begin
                    if (lit_cnt != 8'd0) begin
                        wr_v    <= 1'b1;
                        wr_pos  <= lit_hdr;
                        wr_data <= lit_cnt - 8'd1;
                        lit_cnt <= 8'd0;
                    end
                    res_len <= wp;
                    st      <= S_FIN1;
                end

                // ---------------- decoder ----------------
                D_CTRL: begin
                    if (at_end) begin
                        res_len <= wp;
                        st      <= S_FIN1;
                    end else if (b == 8'h80) begin
                        // -128: skip
                    end else if (!b[7]) begin
                        is_lit <= 1'b1;
                        n      <= b + 8'd1;
                        need   <= b + 8'd1;
                        st     <= D_CHECK;
                    end else begin
                        is_lit <= 1'b0;
                        n      <= 8'd1 - b;              // 257 - b mod 256: 2..128
                        need   <= 8'd1;
                        st     <= D_CHECK;
                    end
                end
                D_CHECK: begin                           // p is past the control byte
                    if (over_c) begin
                        res_over <= 1'b1;
                        res_len  <= wp;
                        st       <= S_FIN1;
                    end else if (trunc_c) begin
                        res_trunc <= 1'b1;
                        res_len   <= wp;
                        st        <= S_FIN1;
                    end else begin
                        st <= is_lit ? D_LIT : D_REPB;
                    end
                end
                D_LIT: begin
                    wr_v    <= 1'b1;
                    wr_pos  <= wp;
                    wr_data <= b;
                    wp      <= wp + 13'd1;
                    n       <= n - 8'd1;
                    if (n == 8'd1) st <= D_CTRL;
                end
                D_REPB: begin
                    rbyte <= b;
                    st    <= D_REPW;
                end
                D_REPW: begin
                    wr_v    <= 1'b1;
                    wr_pos  <= wp;
                    wr_data <= rbyte;
                    wp      <= wp + 13'd1;
                    n       <= n - 8'd1;
                    if (n == 8'd1) st <= D_CTRL;
                end

                S_FIN1: st <= S_FIN2;                    // the last write request reaches the RAM
                S_FIN2: st <= S_IDLE;                    // fin: the top completes on this edge
                default: st <= S_IDLE;
            endcase
        end
    end
endmodule
