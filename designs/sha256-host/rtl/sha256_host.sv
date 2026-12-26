// sha256_host: SHA-256 (FIPS 180-4) hash unit on the softreg register bus.
// spec/architecture.md (R-1 .. R-25) and notes/design.md describe it; one round per clock, padding in hardware.
//
// Micro-architecture (notes/design.md has the details):
//   ib[0..7]   input block buffer (64-bit message words, little-endian bytes as written)
//   w[0..15]   message schedule window (copied from ib, with padding, when a block starts)
//   s[0..7]    working variables a..h;  H[0..7] chaining value;  dg[0..7] the published digest
//   KW, P, Q   precomputed K[t]+W[t], h+K+W and d+h+K+W (one and two clocks ahead)
// A block: 2 preparation clocks, 64 rounds, 1 clock adding into H (67 clocks); the next block starts on that
// last clock. While a block compresses, ib takes up to 6 words of the next block (R-14).

// The 32-bit carry-propagate adders are sha256_add32 (rtl/sha256_add32.sv, Kogge-Stone).

module sha256_host (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    // ------------------------------------------------------------------ constants
    localparam logic [63:0] ID_VALUE = 64'h5348_4132_3536_0001;

    localparam logic [17:0] A_ID = 18'd0, A_STATUS = 18'd1, A_DATA = 18'd2, A_END = 18'd3, A_CTRL = 18'd4,
                            A_MSGC = 18'd5, A_WORDC = 18'd6, A_ERRC = 18'd7, A_DIG0 = 18'd8, A_DIG1 = 18'd9,
                            A_DIG2 = 18'd10, A_DIG3 = 18'd11, A_LASTLEN = 18'd12;

    localparam logic [1:0] E_IDLE = 2'd0, E_RUN = 2'd1, E_FIN = 2'd2;

    function automatic logic [31:0] iv(input int i);
        logic [31:0] v;
        case (i)
            0: v = 32'h6a09e667; 1: v = 32'hbb67ae85; 2: v = 32'h3c6ef372; 3: v = 32'ha54ff53a;
            4: v = 32'h510e527f; 5: v = 32'h9b05688c; 6: v = 32'h1f83d9ab; default: v = 32'h5be0cd19;
        endcase
        iv = v;
    endfunction

    function automatic logic [31:0] kc(input logic [5:0] i);
        logic [31:0] k;
        case (i)
            6'd0: k = 32'h428a2f98; 6'd1: k = 32'h71374491; 6'd2: k = 32'hb5c0fbcf; 6'd3: k = 32'he9b5dba5;
            6'd4: k = 32'h3956c25b; 6'd5: k = 32'h59f111f1; 6'd6: k = 32'h923f82a4; 6'd7: k = 32'hab1c5ed5;
            6'd8: k = 32'hd807aa98; 6'd9: k = 32'h12835b01; 6'd10: k = 32'h243185be; 6'd11: k = 32'h550c7dc3;
            6'd12: k = 32'h72be5d74; 6'd13: k = 32'h80deb1fe; 6'd14: k = 32'h9bdc06a7; 6'd15: k = 32'hc19bf174;
            6'd16: k = 32'he49b69c1; 6'd17: k = 32'hefbe4786; 6'd18: k = 32'h0fc19dc6; 6'd19: k = 32'h240ca1cc;
            6'd20: k = 32'h2de92c6f; 6'd21: k = 32'h4a7484aa; 6'd22: k = 32'h5cb0a9dc; 6'd23: k = 32'h76f988da;
            6'd24: k = 32'h983e5152; 6'd25: k = 32'ha831c66d; 6'd26: k = 32'hb00327c8; 6'd27: k = 32'hbf597fc7;
            6'd28: k = 32'hc6e00bf3; 6'd29: k = 32'hd5a79147; 6'd30: k = 32'h06ca6351; 6'd31: k = 32'h14292967;
            6'd32: k = 32'h27b70a85; 6'd33: k = 32'h2e1b2138; 6'd34: k = 32'h4d2c6dfc; 6'd35: k = 32'h53380d13;
            6'd36: k = 32'h650a7354; 6'd37: k = 32'h766a0abb; 6'd38: k = 32'h81c2c92e; 6'd39: k = 32'h92722c85;
            6'd40: k = 32'ha2bfe8a1; 6'd41: k = 32'ha81a664b; 6'd42: k = 32'hc24b8b70; 6'd43: k = 32'hc76c51a3;
            6'd44: k = 32'hd192e819; 6'd45: k = 32'hd6990624; 6'd46: k = 32'hf40e3585; 6'd47: k = 32'h106aa070;
            6'd48: k = 32'h19a4c116; 6'd49: k = 32'h1e376c08; 6'd50: k = 32'h2748774c; 6'd51: k = 32'h34b0bcb5;
            6'd52: k = 32'h391c0cb3; 6'd53: k = 32'h4ed8aa4a; 6'd54: k = 32'h5b9cca4f; 6'd55: k = 32'h682e6ff3;
            6'd56: k = 32'h748f82ee; 6'd57: k = 32'h78a5636f; 6'd58: k = 32'h84c87814; 6'd59: k = 32'h8cc70208;
            6'd60: k = 32'h90befffa; 6'd61: k = 32'ha4506ceb; 6'd62: k = 32'hbef9a3f7; default: k = 32'hc67178f2;
        endcase
        kc = k;
    endfunction

    function automatic logic [31:0] bsig0(input logic [31:0] x);
        bsig0 = {x[1:0], x[31:2]} ^ {x[12:0], x[31:13]} ^ {x[21:0], x[31:22]};
    endfunction
    function automatic logic [31:0] bsig1(input logic [31:0] x);
        bsig1 = {x[5:0], x[31:6]} ^ {x[10:0], x[31:11]} ^ {x[24:0], x[31:25]};
    endfunction
    function automatic logic [31:0] ssig0(input logic [31:0] x);
        ssig0 = {x[6:0], x[31:7]} ^ {x[17:0], x[31:18]} ^ {3'b000, x[31:3]};
    endfunction
    function automatic logic [31:0] ssig1(input logic [31:0] x);
        ssig1 = {x[16:0], x[31:17]} ^ {x[18:0], x[31:19]} ^ {10'd0, x[31:10]};
    endfunction
    // carry-save 3:2 compressor: {sum, carry} with sum + carry == x + y + z (mod 2^32)
    function automatic logic [63:0] csa(input logic [31:0] x, input logic [31:0] y, input logic [31:0] z);
        logic [31:0] s, c;
        s = x ^ y ^ z;
        c = {(x[30:0] & y[30:0]) | (x[30:0] & z[30:0]) | (y[30:0] & z[30:0]), 1'b0};
        csa = {s, c};
    endfunction
    // x + 1 (mod 2^64): carry i is the AND of bits 0..i-1, made by a 6-level prefix (a tree, not a chain)
    function automatic logic [63:0] inc64(input logic [63:0] x);
        logic [63:0] c, cn;
        c = {x[62:0], 1'b1};
        for (int l = 0; l < 6; l++) begin
            cn = c;
            for (int i = (1 << l); i < 64; i++) cn[i] = c[i] & c[i - (1 << l)];
            c = cn;
        end
        inc64 = x ^ c;
    endfunction
    function automatic logic [31:0] bswap32(input logic [31:0] x);
        bswap32 = {x[7:0], x[15:8], x[23:16], x[31:24]};
    endfunction

    // ------------------------------------------------------------------ state
    // control (reset)
    logic        busy_q, closing_q, abort_q, done_q;
    logic [3:0]  k_q;          // words in ib (0..8; 0..6 while a block compresses)
    logic [58:0] wc_q;         // DATA words accepted for the current message
    logic [58:0] wcm1_q;       // wc_q - 1 (when wc_q >= 1)
    logic [58:0] wcp1_q;       // wc_q + 1 (so an accepted word only selects, no carry chain behind the bus)
    logic [60:0] len_q;        // LAST_LEN
    logic [6:0]  p_q;          // the 0x80 pad byte's place in the final ib block (0..64)
    logic        fin_pend_q;   // the final ib block (with padding) waits for the engine
    logic        xb_pend_q;    // the extra length block waits for the engine
    logic        c_last_q;     // the running block is the message's last: its FIN publishes the digest
    logic [1:0]  st_q;         // engine state
    logic [6:0]  cnt_q;        // engine clock in the block: 0, 1 prepare; 2..65 rounds 0..63
    logic        err_rej_q, err_len_q, err_end_q;
    logic [63:0] msg_cnt_q, err_cnt_q;
    logic [31:0] dg_q [8];     // published digest H0..H7
    // datapath (no reset: each is written before it is used)
    logic [63:0] ib_q [8];
    logic [31:0] w_q [16];
    logic [31:0] s_q [8];      // a..h
    logic [31:0] h_q [8];      // chaining value
    logic [31:0] kk_q;         // K[t] of the clock (t = cnt)
    logic [31:0] kw_q, hkw_q, dhkw_q;

    // ------------------------------------------------------------------ bus decode
    wire wr_data = reg_write && (reg_addr == A_DATA);
    wire wr_end  = reg_write && (reg_addr == A_END);
    wire wr_ctrl = reg_write && (reg_addr == A_CTRL);

    wire eng_free = (st_q == E_IDLE) || (st_q == E_FIN);

    // FREE: DATA writes guaranteed from this snapshot on (R-6)
    logic [3:0] free;
    always_comb begin
        if (closing_q)       free = 4'd0;
        else if (eng_free)   free = 4'd14 - k_q;                  // k <= 8: fill ib, the 9th starts it, 5 more
        else if (k_q >= 4'd6) free = 4'd0;
        else                 free = 4'd6 - k_q;                   // at most 6 words of the next block
    end
    wire writable = (free != 4'd0);

    wire first     = !busy_q;                       // the write would be a new message's first
    wire acc_data  = wr_data && writable;
    wire rej_data  = wr_data && !writable;
    wire acc_end   = wr_end && !closing_q;
    wire rej_end   = wr_end && closing_q;

    // ceil(L / 8) == W, compared without an adder on the bus's path: L[2:0] == 0: L[60:3] == W; else
    // L[60:3] == W - 1 (wcm1_q = W - 1 kept beside wc_q); a message's first write (W = 0): L == 0
    wire [58:0] l_hi    = {1'b0, reg_wdata[60:3]};
    wire        l_lo0   = (reg_wdata[2:0] == 3'd0);
    wire        cnt_ok  = first ? (l_hi == 59'd0 && l_lo0) : (l_lo0 ? (l_hi == wc_q) : (l_hi == wcm1_q));
    wire        end_ok  = acc_end && cnt_ok;
    wire        end_bad = acc_end && !cnt_ok;
    wire [3:0]  nb      = (reg_wdata[2:0] == 3'd0) ? 4'd8 : {1'b0, reg_wdata[2:0]};
    wire [6:0]  p_new   = (k_q == 4'd0) ? 7'd0 : {k_q[2:0] - 3'd1, 3'b000} + {3'b000, nb};

    wire msg_start = (acc_data || acc_end) && first;

    // engine starts
    wire xneed      = (p_q >= 7'd56);               // the final block cannot hold the length
    wire start_data = acc_data && k_q[3] && eng_free;  // the 9th word: ib's 8 are not the message's last
    wire start_fin  = eng_free && fin_pend_q;
    wire start_xb   = eng_free && !fin_pend_q && xb_pend_q;
    wire start      = start_data || start_fin || start_xb;
    wire start_last = start_xb || (start_fin && !xneed);

    // ------------------------------------------------------------------ block source (W0..W15 with padding)
    logic [6:0]  pl;          // bytes of ib taken
    logic        pad80, lenin;
    always_comb begin
        if (!closing_q) begin
            pl = 7'd64; pad80 = 1'b0; lenin = 1'b0;                     // a data block
        end else if (fin_pend_q) begin
            pl = p_q; pad80 = 1'b1; lenin = !xneed;                     // the final ib block
        end else begin
            pl = 7'd0; pad80 = (p_q == 7'd64); lenin = 1'b1;            // the extra length block
        end
    end
    wire [63:0] bitlen = {len_q, 3'b000};
    logic [7:0]  bb [64];
    logic [31:0] blkw [16];
    always_comb begin
        for (int j = 0; j < 64; j++) begin
            if (7'(j) < pl)                      bb[j] = ib_q[j / 8][8 * (j % 8) +: 8];
            else if (7'(j) == pl && pad80)       bb[j] = 8'h80;
            else                                 bb[j] = 8'h00;
            if (lenin && j >= 56)                bb[j] = bitlen[8 * (63 - j) +: 8];
        end
        for (int i = 0; i < 16; i++) blkw[i] = {bb[4 * i], bb[4 * i + 1], bb[4 * i + 2], bb[4 * i + 3]};
    end

    // ------------------------------------------------------------------ round and schedule
    // Every 32-bit carry-propagate addition is a sha256_add32 (Kogge-Stone); the multi-operand sums are
    // carry-save first. Adders: 0 e', 1 a', 2 W[t+16], 3 next h+K+W, 4 next d+h+K+W, 5 K+W, 6..13 H+s.
    localparam int NADD = 14;
    logic [31:0] add_x [NADD];
    logic [31:0] add_y [NADD];
    logic [31:0] add_s [NADD];
    always_comb begin
        logic [31:0] s1, ch, s0, mj;
        logic [63:0] c1, c2, c3, ce, cw1, cw2, cq;
        s1 = bsig1(s_q[4]);
        ch = (s_q[4] & s_q[5]) ^ (~s_q[4] & s_q[6]);
        s0 = bsig0(s_q[0]);
        mj = (s_q[0] & s_q[1]) ^ (s_q[0] & s_q[2]) ^ (s_q[1] & s_q[2]);
        // e' = (d + h + K + W) + S1(e) + Ch(e, f, g)
        ce = csa(dhkw_q, s1, ch);
        add_x[0] = ce[63:32]; add_y[0] = ce[31:0];
        // a' = (h + K + W) + S1(e) + Ch(e, f, g) + S0(a) + Maj(a, b, c)
        c1 = csa(hkw_q, s1, ch);
        c2 = csa(c1[63:32], c1[31:0], s0);
        c3 = csa(c2[63:32], c2[31:0], mj);
        add_x[1] = c3[63:32]; add_y[1] = c3[31:0];
        // W[t+16] = s1(W[t+14]) + W[t+9] + s0(W[t+1]) + W[t]
        cw1 = csa(ssig1(w_q[14]), w_q[9], ssig0(w_q[1]));
        cw2 = csa(cw1[63:32], cw1[31:0], w_q[0]);
        add_x[2] = cw2[63:32]; add_y[2] = cw2[31:0];
        // next round's h + K + W and d + h + K + W (in the second preparation clock the state has not moved:
        // h and d are the next round's; in a round, g and c become them)
        if (cnt_q == 7'd1) begin
            add_x[3] = s_q[7];
            cq = csa(s_q[3], s_q[7], kw_q);
        end else begin
            add_x[3] = s_q[6];
            cq = csa(s_q[2], s_q[6], kw_q);
        end
        add_y[3] = kw_q;
        add_x[4] = cq[63:32]; add_y[4] = cq[31:0];
        // K[t] + W[t] (K[t] registered a clock before)
        add_x[5] = kk_q; add_y[5] = w_q[0];
        // the chaining value's addition
        for (int i = 0; i < 8; i++) begin
            add_x[6 + i] = h_q[i]; add_y[6 + i] = s_q[i];
        end
    end
    genvar ga;
    generate
        for (ga = 0; ga < NADD; ga = ga + 1) begin : g_add
            sha256_add32 u_add (.a(add_x[ga]), .b(add_y[ga]), .s(add_s[ga]));
        end
    endgenerate
    wire [31:0] e_new = add_s[0];
    wire [31:0] a_new = add_s[1];
    wire [31:0] w_new = add_s[2];
    wire [31:0] pn    = add_s[3];
    wire [31:0] qn    = add_s[4];
    wire [31:0] kwn   = add_s[5];
    logic [31:0] hn [8];
    always_comb for (int i = 0; i < 8; i++) hn[i] = add_s[6 + i];

    // ------------------------------------------------------------------ datapath registers
    always_ff @(posedge clk) begin
        if (acc_data) ib_q[k_q[2:0]] <= reg_wdata;       // k = 8 writes slot 0 (the 9th word)
        if (msg_start) begin
            for (int i = 0; i < 8; i++) h_q[i] <= iv(i);
        end
        if (st_q == E_FIN) begin
            for (int i = 0; i < 8; i++) h_q[i] <= hn[i];
        end
        // While no block runs, w and a..h follow the next block's source and initial state every clock, so the
        // edge that starts a block (a bus write may start it) loads them with no enable from the bus.
        if (eng_free) begin
            for (int i = 0; i < 16; i++) w_q[i] <= blkw[i];
            for (int i = 0; i < 8; i++) s_q[i] <= (st_q == E_FIN) ? hn[i] : h_q[i];
            kk_q <= kc(6'd0);
        end else begin   // E_RUN
            for (int i = 0; i < 15; i++) w_q[i] <= w_q[i + 1];
            w_q[15] <= w_new;
            kk_q  <= kc(cnt_q[5:0] + 6'd1);
            kw_q  <= kwn;
            hkw_q <= pn;
            dhkw_q   <= qn;
            if (cnt_q >= 7'd2) begin
                s_q[0] <= a_new; s_q[1] <= s_q[0]; s_q[2] <= s_q[1]; s_q[3] <= s_q[2];
                s_q[4] <= e_new; s_q[5] <= s_q[4]; s_q[6] <= s_q[5]; s_q[7] <= s_q[6];
            end
        end
    end

    // ------------------------------------------------------------------ control registers
    wire err_clr = wr_ctrl && reg_wdata[0];
    /* verilator lint_off UNUSEDSIGNAL */
    wire [63:0] wc_inc = inc64({5'd0, wcp1_q});   // bits 63:59 unused (the counts are 59 bits)
    /* verilator lint_on UNUSEDSIGNAL */
    wire fin_last = (st_q == E_FIN) && c_last_q;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            busy_q <= 1'b0; closing_q <= 1'b0; abort_q <= 1'b0; done_q <= 1'b0;
            k_q <= 4'd0; wc_q <= '0; wcm1_q <= '0; wcp1_q <= 59'd1; len_q <= '0; p_q <= 7'd0;
            fin_pend_q <= 1'b0; xb_pend_q <= 1'b0; c_last_q <= 1'b0;
            st_q <= E_IDLE; cnt_q <= 7'd0;
            err_rej_q <= 1'b0; err_len_q <= 1'b0; err_end_q <= 1'b0;
            msg_cnt_q <= '0; err_cnt_q <= '0;
            for (int i = 0; i < 8; i++) dg_q[i] <= '0;
        end else begin
            // engine
            case (st_q)
                E_RUN: begin
                    cnt_q <= cnt_q + 7'd1;
                    if (cnt_q == 7'd65) st_q <= E_FIN;
                end
                default: begin   // E_IDLE, E_FIN
                    if (start) begin
                        st_q <= E_RUN; cnt_q <= 7'd0;
                    end else st_q <= E_IDLE;
                end
            endcase
            if (start) c_last_q <= start_last;
            if (start_fin) begin fin_pend_q <= 1'b0; xb_pend_q <= xneed; end
            if (start_xb) xb_pend_q <= 1'b0;

            // the message's last block done: publish (R-16)
            if (fin_last) begin
                for (int i = 0; i < 8; i++) dg_q[i] <= hn[i];
                done_q <= 1'b1; busy_q <= 1'b0; closing_q <= 1'b0; k_q <= 4'd0;
                msg_cnt_q <= inc64(msg_cnt_q);
            end
            // an aborted message (count mismatch) ends once no block runs (R-22)
            if (abort_q && eng_free) begin
                abort_q <= 1'b0; closing_q <= 1'b0; busy_q <= 1'b0;
            end

            // host writes
            if (acc_data) begin
                k_q  <= start_data ? 4'd1 : k_q + 4'd1;
                wc_q   <= first ? 59'd1 : wcp1_q;
                wcp1_q <= first ? 59'd2 : wc_inc[58:0];
                wcm1_q <= first ? 59'd0 : wc_q;
                if (first) begin busy_q <= 1'b1; done_q <= 1'b0; end
            end
            if (acc_end) begin
                len_q <= reg_wdata[60:0];
                closing_q <= 1'b1;
                if (first) begin busy_q <= 1'b1; done_q <= 1'b0; wc_q <= '0; wcp1_q <= 59'd1; end
                if (end_ok) begin
                    fin_pend_q <= 1'b1; p_q <= p_new;
                end else begin
                    abort_q <= 1'b1; k_q <= 4'd0;
                end
            end

            // sticky errors (a new event wins over a clear, R-24)
            err_rej_q <= rej_data | (err_rej_q & ~err_clr);
            err_len_q <= end_bad  | (err_len_q & ~err_clr);
            err_end_q <= rej_end  | (err_end_q & ~err_clr);
            if (rej_data || end_bad || rej_end) err_cnt_q <= inc64(err_cnt_q);
        end
    end

    // ------------------------------------------------------------------ read port: one clock (R-2), snapshot (R-3)
    wire [63:0] status = {52'd0, free, closing_q, err_end_q, err_len_q, err_rej_q,
                          err_rej_q | err_len_q | err_end_q, done_q, busy_q, writable};
    logic [63:0] rmux;
    always_comb begin
        case (reg_addr)
            A_ID:      rmux = ID_VALUE;
            A_STATUS:  rmux = status;
            A_MSGC:    rmux = msg_cnt_q;
            A_WORDC:   rmux = {5'd0, wc_q};
            A_ERRC:    rmux = err_cnt_q;
            A_DIG0:    rmux = {bswap32(dg_q[1]), bswap32(dg_q[0])};
            A_DIG1:    rmux = {bswap32(dg_q[3]), bswap32(dg_q[2])};
            A_DIG2:    rmux = {bswap32(dg_q[5]), bswap32(dg_q[4])};
            A_DIG3:    rmux = {bswap32(dg_q[7]), bswap32(dg_q[6])};
            A_LASTLEN: rmux = {3'd0, len_q};
            default:   rmux = 64'd0;
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rvalid <= 1'b0; reg_rdata <= 64'd0;
        end else begin
            reg_rvalid <= reg_read;
            if (reg_read) reg_rdata <= rmux;
        end
    end
endmodule
