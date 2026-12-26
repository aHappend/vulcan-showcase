// secded64: (72,64) systematic extended-Hamming SECDED unit on the softreg shell (spec/architecture.md).
// One encode slot and three independent decode slots behind a 64-bit register bus.
//
// Code (spec 2): Hamming positions 1..71; check bit c_j at position 2^j (j = 0..6); data bit d_i at the (i+1)-th
// non-power-of-two position (d0->3, d1->5, d2->6, d3->7, d4->9, ..., d63->71); c_j = XOR of the data bits whose
// position has bit j set; c7 = XOR of d0..d63 and c0..c6. check[6:0] = c6..c0, check[7] = c7;
// codeword cw[63:0] = data, cw[71:64] = check.
// Decode (spec 3): s = r[70:64] ^ c(r[63:0]), p = ^r[71:0]; the reported position is the codeword index 0..71
// (data bit i -> i, c_j -> 64 + j, c7 -> 71), 0x7F when there is none.
//
// Timing (notes/design.md): the source registers (ENC_DATA, DEC_DATA[k], DEC_CHECK[k]) feed the codecs, whose results
// are registered every cycle (one pipeline stage); a read is answered exactly 1 cycle after reg_read (registered
// rdata / rvalid). A write in cycle t shows in the results from cycle t+2.

// Hamming position of data bit i (the (i+1)-th position 1.. that is not a power of two).
/* verilator lint_off DECLFILENAME */
package secded64_pkg;
    function automatic int dpos(input int i);
        int p;
        p = i + 1;
        for (int t = 0; t < 8; t++)
            if ((1 << t) <= p) p = p + 1;
        return p;
    endfunction
endpackage
/* verilator lint_on DECLFILENAME */


// Check bits c0..c6 of a 64-bit data word (combinational).
module secded64_hamming (
    input  logic [63:0] d,
    output logic [6:0]  c
);
    genvar j, i;
    generate
        for (j = 0; j < 7; j = j + 1) begin : g_c
            logic [63:0] t;                                  // data bits in check group j
            for (i = 0; i < 64; i = i + 1) begin : g_t
                if (((secded64_pkg::dpos(i) >> j) & 1) == 1) begin : g_in
                    assign t[i] = d[i];
                end else begin : g_out
                    assign t[i] = 1'b0;
                end
            end
            assign c[j] = ^t;
        end
    endgenerate
endmodule


// Encoder: check byte {c7, c6..c0} of a data word (combinational).
module secded64_enc (
    input  logic [63:0] d,
    output logic [7:0]  check
);
    logic [6:0] c;
    secded64_hamming u_h (.d(d), .c(c));
    assign check = {^{d, c}, c};
endmodule


// Decoder: corrected data, codeword-index position and status of a received 72-bit codeword (combinational).
module secded64_dec (
    input  logic [63:0] rd,       // r[63:0]
    input  logic [7:0]  rc,       // r[71:64]
    output logic [63:0] q,        // corrected data
    output logic [6:0]  pos,      // codeword index 0..71, or 0x7F
    output logic [1:0]  status    // 0 clean, 1 corrected, 2 double (or uncorrectable) error
);
    logic [6:0] c;
    secded64_hamming u_h (.d(rd), .c(c));
    wire  [6:0] s = rc[6:0] ^ c;
    wire        p = ^{rd, rc};

    // s names data bit i
    logic [63:0] hit_d;
    logic [6:0]  term_d [64];
    // s names check bit c_j
    logic [6:0]  hit_c;
    logic [6:0]  term_c [7];
    genvar i, j;
    generate
        for (i = 0; i < 64; i = i + 1) begin : g_d
            localparam logic [6:0] POS = 7'(secded64_pkg::dpos(i));   // 3..71 fits in 7 bits
            localparam logic [6:0] IDX = 7'(i);
            assign hit_d[i]  = (s == POS);
            assign term_d[i] = hit_d[i] ? IDX : 7'd0;
        end
        for (j = 0; j < 7; j = j + 1) begin : g_cj
            localparam logic [6:0] POS = 7'(1 << j);
            localparam logic [6:0] IDX = 7'(64 + j);
            assign hit_c[j]  = (s == POS);
            assign term_c[j] = hit_c[j] ? IDX : 7'd0;
        end
    endgenerate

    logic [6:0] idx_d, idx_c;
    always_comb begin
        idx_d = 7'd0;
        for (int k = 0; k < 64; k++) idx_d = idx_d | term_d[k];
        idx_c = 7'd0;
        for (int k = 0; k < 7; k++) idx_c = idx_c | term_c[k];
    end

    assign q = rd ^ (p ? hit_d : 64'd0);

    always_comb begin
        if (!p) begin
            status = (s == 7'd0) ? 2'd0 : 2'd2;
            pos    = 7'h7F;
        end else if (s == 7'd0) begin                        // c7 itself
            status = 2'd1;
            pos    = 7'd71;
        end else if (|hit_c) begin
            status = 2'd1;
            pos    = idx_c;
        end else if (|hit_d) begin
            status = 2'd1;
            pos    = idx_d;
        end else begin                                       // s >= 72 with odd parity: >= 3 errors
            status = 2'd2;
            pos    = 7'h7F;
        end
    end
endmodule


// Top: the softreg role.
module secded64 (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [63:0] ID_VALUE = 64'h5345_4344_4544_3634;   // "SECDED64"

    // ---- source registers
    logic [63:0] wr_count_q;
    logic [63:0] enc_data_q;
    logic [63:0] dec_data_q  [3];
    logic [7:0]  dec_check_q [3];

    // ---- result registers (one stage after the source registers)
    logic [7:0]  enc_check_q;
    logic [63:0] dec_out_q   [3];
    logic [6:0]  dec_pos_q   [3];
    logic [1:0]  dec_stat_q  [3];

    // ---- codecs
    logic [7:0]  enc_check;
    logic [63:0] dec_out  [3];
    logic [6:0]  dec_pos  [3];
    logic [1:0]  dec_stat [3];

    secded64_enc u_enc (.d(enc_data_q), .check(enc_check));
    genvar k;
    generate
        for (k = 0; k < 3; k = k + 1) begin : g_slot
            secded64_dec u_dec (.rd(dec_data_q[k]), .rc(dec_check_q[k]),
                                .q(dec_out[k]), .pos(dec_pos[k]), .status(dec_stat[k]));
        end
    endgenerate

    // ---- writes and result stage
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            wr_count_q  <= 64'd0;
            enc_data_q  <= 64'd0;
            enc_check_q <= 8'h00;
            for (int s = 0; s < 3; s++) begin
                dec_data_q[s]  <= 64'd0;
                dec_check_q[s] <= 8'h00;
                dec_out_q[s]   <= 64'd0;
                dec_pos_q[s]   <= 7'h7F;
                dec_stat_q[s]  <= 2'd0;
            end
        end else begin
            if (reg_write) begin
                wr_count_q <= wr_count_q + 64'd1;
                case (reg_addr)
                    18'd4:  enc_data_q     <= reg_wdata;
                    18'd8:  dec_data_q[0]  <= reg_wdata;
                    18'd9:  dec_check_q[0] <= reg_wdata[7:0];
                    18'd12: dec_data_q[1]  <= reg_wdata;
                    18'd13: dec_check_q[1] <= reg_wdata[7:0];
                    18'd16: dec_data_q[2]  <= reg_wdata;
                    18'd17: dec_check_q[2] <= reg_wdata[7:0];
                    default: ;
                endcase
            end
            enc_check_q <= enc_check;
            for (int s = 0; s < 3; s++) begin
                dec_out_q[s]  <= dec_out[s];
                dec_pos_q[s]  <= dec_pos[s];
                dec_stat_q[s] <= dec_stat[s];
            end
        end
    end

    // ---- reads: answered one cycle after reg_read
    logic [63:0] rd_mux;
    always_comb begin
        case (reg_addr)
            18'd0:   rd_mux = ID_VALUE;
            18'd1:   rd_mux = wr_count_q;
            18'd2:   rd_mux = {58'd0, dec_stat_q[2], dec_stat_q[1], dec_stat_q[0]};
            18'd4:   rd_mux = enc_data_q;
            18'd5:   rd_mux = {56'd0, enc_check_q};
            18'd8:   rd_mux = dec_data_q[0];
            18'd9:   rd_mux = {56'd0, dec_check_q[0]};
            18'd10:  rd_mux = dec_out_q[0];
            18'd11:  rd_mux = {54'd0, dec_stat_q[0], 1'b0, dec_pos_q[0]};
            18'd12:  rd_mux = dec_data_q[1];
            18'd13:  rd_mux = {56'd0, dec_check_q[1]};
            18'd14:  rd_mux = dec_out_q[1];
            18'd15:  rd_mux = {54'd0, dec_stat_q[1], 1'b0, dec_pos_q[1]};
            18'd16:  rd_mux = dec_data_q[2];
            18'd17:  rd_mux = {56'd0, dec_check_q[2]};
            18'd18:  rd_mux = dec_out_q[2];
            18'd19:  rd_mux = {54'd0, dec_stat_q[2], 1'b0, dec_pos_q[2]};
            default: rd_mux = 64'd0;
        endcase
    end

    logic        rvalid_q;
    logic [63:0] rdata_q;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            rvalid_q <= 1'b0;
            rdata_q  <= 64'd0;
        end else begin
            rvalid_q <= reg_read;
            rdata_q  <= reg_read ? rd_mux : 64'd0;
        end
    end

    assign reg_rvalid = rvalid_q & rst_n;
    assign reg_rdata  = rdata_q;
endmodule
