`timescale 1ns/1ps
// vulcan_rv_muldiv: RISC-V M-extension unit, one operation at a time behind a start / busy / done / consume handshake.
//   op (funct3): 0 MUL, 1 MULH, 2 MULHSU, 3 MULHU, 4 DIV, 5 DIVU, 6 REM, 7 REMU (operands a = rs1, b = rs2).
//   W_OPS = 1 (default at XLEN 64): word_op selects the word forms MULW / DIVW / DIVUW / REMW / REMUW (operands = their
//   low XLEN / 2 bits, the XLEN / 2-bit result sign-extended); word_op is ignored for op 1..3 and whenever W_OPS = 0.
//   Results as the RISC-V unprivileged ISA (chapter M) states them: x / 0 -> quotient all ones, remainder = the
//   dividend; most negative / -1 -> quotient = the most negative value, remainder 0 (word forms at XLEN / 2 bits).
// One result register serves every variant.
//   MUL_DSP = 1: MUL* on a pipelined limb multiplier (MUL_LIMB-bit limbs, 26: 27x27 DSP blocks; a smaller limb only
//                for reduced-width simulation, so that XLEN 8 has the limb structure of XLEN 32 / 64): the result 6 cycles after
//                acceptance; DIV / REM on a radix-2 restoring divider started at the dividend magnitude's first
//                significant bit (the result 5 + s cycles after acceptance, s = significant bits of the dividend's
//                magnitude, 0 .. XLEN).
//   MUL_DSP = 0: one iterative unit for everything (XLEN shift-add / restoring steps): the result XLEN + 2 cycles after
//                acceptance, no DSP block.
// Handshake: an operation is accepted in a cycle with start && !flush && !busy && (!done || consume) (op, word_op, a and
// b are sampled then); busy is high from the next cycle until the result is ready; then done is high and result holds
// the value until consume (or flush) clears done; a start in the consume cycle is accepted. flush (synchronous) clears
// busy and done and abandons the operation in flight. Every output is a register.
module vulcan_rv_muldiv #(
    parameter integer XLEN = 64,
    parameter integer MUL_DSP = 1,
    parameter integer W_OPS = (XLEN == 64) ? 1 : 0,
    parameter integer MUL_LIMB = 26
) (
    input wire clk,
    input wire rst_n,
    input wire flush,
    input wire start,
    input wire [2:0] op,
    input wire word_op,
    input wire [XLEN-1:0] a,
    input wire [XLEN-1:0] b,
    output reg busy,
    output reg done,
    output reg [XLEN-1:0] result,
    input wire consume
);
    initial begin
        if (XLEN != 8 && XLEN != 16 && XLEN != 32 && XLEN != 64)
            $fatal(1, "PARAMETER ERROR: XLEN must be 8, 16, 32 or 64 (32 and 64 qualified)");
        if (MUL_DSP != 0 && MUL_DSP != 1) $fatal(1, "PARAMETER ERROR: MUL_DSP must be 0 or 1");
        if (W_OPS != 0 && W_OPS != 1) $fatal(1, "PARAMETER ERROR: W_OPS must be 0 or 1");
        if (W_OPS != 0 && XLEN < 16) $fatal(1, "PARAMETER ERROR: W_OPS needs XLEN >= 16");
        if (MUL_LIMB < 2 || MUL_LIMB > 26) $fatal(1, "PARAMETER ERROR: MUL_LIMB must be 2 .. 26 (26 qualified)");
    end
    wire accept = start && !flush && !busy && (!done || consume);
    wire word = W_OPS != 0 && word_op && (op == 3'd0 || op[2]);
    wire fin;
    wire [XLEN-1:0] fin_value;
    generate
        if (MUL_DSP == 0) begin : g_iter
            vulcan_rv_muldiv_iter #(.XLEN(XLEN)) u_iter (
                .clk(clk), .rst_n(rst_n), .flush(flush), .go(accept), .op(op), .word(word), .a(a), .b(b),
                .fin(fin), .value(fin_value)
            );
        end else begin : g_dsp
            wire m_fin, d_fin;
            wire [XLEN-1:0] m_value, d_value;
            vulcan_rv_mul_dsp #(.XLEN(XLEN), .LIMB(MUL_LIMB)) u_mul (
                .clk(clk), .rst_n(rst_n), .flush(flush), .go(accept && !op[2]), .op(op[1:0]), .word(word),
                .a(a), .b(b), .fin(m_fin), .value(m_value)
            );
            vulcan_rv_div #(.XLEN(XLEN)) u_div (
                .clk(clk), .rst_n(rst_n), .flush(flush), .go(accept && op[2]), .op(op[1:0]), .word(word),
                .a(a), .b(b), .fin(d_fin), .value(d_value)
            );
            assign fin = m_fin || d_fin;
            assign fin_value = d_fin ? d_value : m_value;
        end
    endgenerate
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            busy <= 1'b0;
            done <= 1'b0;
            result <= {XLEN{1'b0}};
        end else if (flush) begin
            busy <= 1'b0;
            done <= 1'b0;
        end else begin
            if (consume) done <= 1'b0;
            if (accept) busy <= 1'b1;
            if (fin) begin
                busy <= 1'b0;
                done <= 1'b1;
                result <= fin_value;
            end
        end
    end
endmodule

// vulcan_rv_mul_dsp: MUL / MULH / MULHSU / MULHU (op[1:0]) and MULW (word) of vulcan_rv_muldiv (MUL_DSP = 1).
// The unsigned product of the raw operands from N x N limb products (LIMB-bit limbs); the signed high words follow:
//   high(s x s) = high(u x u) - (a < 0 ? b : 0) - (b < 0 ? a : 0),  high(s x u) = high(u x u) - (a < 0 ? b : 0).
// Stage 1: operands; 2: the limb products; 3: rows (a limb of a times b); 4: the low half with its carries and the
// high half's sum; 5: the high half; then `value` (the selection and signed correction) beside fin (= stage 5 valid).
module vulcan_rv_mul_dsp #(
    parameter integer XLEN = 64,
    parameter integer LIMB = 26
) (
    input wire clk,
    input wire rst_n,
    input wire flush,
    input wire go,
    input wire [1:0] op,
    input wire word,
    input wire [XLEN-1:0] a,
    input wire [XLEN-1:0] b,
    output wire fin,
    output wire [XLEN-1:0] value
);
    localparam integer L = LIMB;                     // limb width (26: unsigned 26 x 26 in a 27 x 27 DSP block)
    localparam integer N = (XLEN + L - 1) / L;       // limbs per operand
    localparam integer RW = L * (N + 1) + 2;         // row width
    localparam integer CW = $clog2(N + 1) + 1;       // carry out of the low half
    localparam integer W = XLEN / 2;
    reg [XLEN-1:0] a1, b1;
    reg [1:0] op1, op2, op3, op4, op5;
    reg w1, w2, w3, w4, w5;
    reg [4:0] v;                                     // stage valid bits
    wire [L*N-1:0] ax = {{(L*N-XLEN){1'b0}}, a1};
    wire [L*N-1:0] bx = {{(L*N-XLEN){1'b0}}, b1};
    reg [2*L-1:0] p [0:N*N-1];
    (* altera_attribute = "-name AUTO_SHIFT_REGISTER_RECOGNITION OFF" *)
    reg [XLEN-1:0] ca2, cb2, ca3, cb3, ca4, cb4, ca5, cb5;   // correction terms (a < 0 ? b : 0 etc.)
    reg [RW-1:0] r [0:N-1];
    reg [XLEN-1:0] lo4, hi_src4, lo5, hi5;
    reg [CW-1:0] c4;
    reg [RW-1:0] row [0:N-1];
    reg [2*XLEN-1:0] sh;
    reg [XLEN+CW-1:0] lo_sum;
    reg [XLEN-1:0] hi_sum;
    integer i, k;
    always @* begin
        for (i = 0; i < N; i = i + 1) begin
            row[i] = {RW{1'b0}};
            for (k = 0; k < N; k = k + 1)
                row[i] = row[i] + ({{(RW-2*L){1'b0}}, p[N*i + k]} << (L * k));
        end
    end
    always @* begin
        lo_sum = {(XLEN+CW){1'b0}};
        hi_sum = {XLEN{1'b0}};
        for (i = 0; i < N; i = i + 1) begin
            sh = (2*XLEN)'({{(2*XLEN){1'b0}}, r[i]} << (L * i));
            lo_sum = lo_sum + {{CW{1'b0}}, sh[XLEN-1:0]};
            hi_sum = hi_sum + sh[2*XLEN-1:XLEN];
        end
    end
    always @(posedge clk) begin
        // 1
        if (go) begin
            a1 <= a;
            b1 <= b;
            op1 <= op;
            w1 <= word;
        end
        // 2
        for (i = 0; i < N; i = i + 1)
            for (k = 0; k < N; k = k + 1)
                p[N*i + k] <= ax[L*i +: L] * bx[L*k +: L];
        op2 <= op1; w2 <= w1;
        ca2 <= (op1 == 2'd1 || op1 == 2'd2) && a1[XLEN-1] ? b1 : {XLEN{1'b0}};
        cb2 <= op1 == 2'd1 && b1[XLEN-1] ? a1 : {XLEN{1'b0}};
        // 3: row i = limb i of a times b
        for (i = 0; i < N; i = i + 1) r[i] <= row[i];
        op3 <= op2; w3 <= w2; ca3 <= ca2; cb3 <= cb2;
        // 4: the low half and its carries, the high half's sum
        {c4, lo4} <= lo_sum;
        hi_src4 <= hi_sum;
        op4 <= op3; w4 <= w3; ca4 <= ca3; cb4 <= cb3;
        // 5: the high half
        lo5 <= lo4;
        hi5 <= hi_src4 + {{(XLEN-CW){1'b0}}, c4};
        op5 <= op4; w5 <= w4; ca5 <= ca4; cb5 <= cb4;
    end
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) v <= 5'b0;
        else if (flush) v <= 5'b0;
        else v <= {v[3:0], go};
    end
    assign fin = v[4];
    assign value = op5 != 2'd0 ? hi5 - ca5 - cb5 :
                   w5 ? {{(XLEN-W){lo5[W-1]}}, lo5[W-1:0]} : lo5;
endmodule

// vulcan_rv_div: DIV / DIVU / REM / REMU (op[1:0] = 0 / 1 / 2 / 3) and their word forms for vulcan_rv_muldiv
// (MUL_DSP = 1). Restoring radix-2 division of the magnitudes, started at the dividend's first significant bit (the
// leading zeros of the dividend magnitude are skipped: the quotient starts pre-shifted). Signs, division by zero
// (quotient all ones, remainder = dividend) and overflow (most negative / -1) follow from the magnitude algorithm.
module vulcan_rv_div #(
    parameter integer XLEN = 64
) (
    input wire clk,
    input wire rst_n,
    input wire flush,
    input wire go,
    input wire [1:0] op,
    input wire word,
    input wire [XLEN-1:0] a,
    input wire [XLEN-1:0] b,
    output wire fin,
    output wire [XLEN-1:0] value
);
    localparam integer CW = $clog2(XLEN) + 1;        // counts 0 .. XLEN
    localparam integer W = XLEN / 2;
    localparam [2:0] IDLE = 3'd0, PREP = 3'd1, NORM = 3'd2, SHIFT = 3'd3, ITER = 3'd4, FIN = 3'd5;
    reg [2:0] state;
    reg [XLEN-1:0] ra, rb;
    reg [1:0] rop;
    reg rword;
    reg [XLEN-1:0] amag, bmag;
    reg neg_q, neg_r, zero_div;
    reg [CW-1:0] lz, cnt;
    reg [XLEN-1:0] quot;
    reg [XLEN-1:0] rem;
    wire signed_op = !rop[0];
    wire [XLEN-1:0] aw = rword ? (signed_op ? {{(XLEN-W){ra[W-1]}}, ra[W-1:0]} : {{(XLEN-W){1'b0}}, ra[W-1:0]}) : ra;
    wire [XLEN-1:0] bw = rword ? (signed_op ? {{(XLEN-W){rb[W-1]}}, rb[W-1:0]} : {{(XLEN-W){1'b0}}, rb[W-1:0]}) : rb;
    wire aneg = signed_op && aw[XLEN-1], bneg = signed_op && bw[XLEN-1];
    // leading zeros of the dividend magnitude (XLEN when it is zero)
    reg [CW-1:0] lzc;
    integer i;
    always @* begin
        lzc = CW'(XLEN);
        for (i = 0; i < XLEN; i = i + 1)
            if (amag[i]) lzc = CW'(XLEN - 1 - i);
    end
    wire [XLEN:0] shifted = {rem, quot[XLEN-1]};
    wire take = shifted >= {1'b0, bmag};
    wire [XLEN-1:0] q_fin = zero_div ? {XLEN{1'b1}} : (neg_q ? ~quot + 1'b1 : quot);
    wire [XLEN-1:0] r_fin = neg_r ? ~rem + 1'b1 : rem;
    wire [XLEN-1:0] full = rop[1] ? r_fin : q_fin;
    assign fin = state == FIN;
    assign value = rword ? {{(XLEN-W){full[W-1]}}, full[W-1:0]} : full;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            state <= IDLE;
            ra <= {XLEN{1'b0}}; rb <= {XLEN{1'b0}}; rop <= 2'b0; rword <= 1'b0;
            amag <= {XLEN{1'b0}}; bmag <= {XLEN{1'b0}}; neg_q <= 1'b0; neg_r <= 1'b0; zero_div <= 1'b0;
            lz <= {CW{1'b0}}; cnt <= {CW{1'b0}}; quot <= {XLEN{1'b0}}; rem <= {XLEN{1'b0}};
        end else if (flush) begin
            state <= IDLE;
        end else begin
            case (state)
                IDLE: if (go) begin
                    ra <= a; rb <= b; rop <= op; rword <= word;
                    state <= PREP;
                end
                PREP: begin
                    amag <= aneg ? ~aw + 1'b1 : aw;
                    bmag <= bneg ? ~bw + 1'b1 : bw;
                    neg_q <= aneg ^ bneg;
                    neg_r <= aneg;
                    zero_div <= bw == {XLEN{1'b0}};
                    state <= NORM;
                end
                NORM: begin
                    lz <= lzc;
                    state <= SHIFT;
                end
                SHIFT: begin
                    quot <= lz == CW'(XLEN) ? {XLEN{1'b0}} : amag << lz;
                    rem <= {XLEN{1'b0}};
                    cnt <= lz;
                    state <= lz == CW'(XLEN) ? FIN : ITER;
                end
                ITER: begin
                    rem <= take ? XLEN'(shifted - {1'b0, bmag}) : XLEN'(shifted);
                    quot <= {quot[XLEN-2:0], take};
                    cnt <= cnt + 1'b1;
                    if (cnt == CW'(XLEN - 1)) state <= FIN;
                end
                FIN: state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule

// vulcan_rv_muldiv_iter: every M operation of vulcan_rv_muldiv on one iterative unit (MUL_DSP = 0): XLEN shift-add
// steps on the operand magnitudes (the product negated at the end for a negative result) or XLEN restoring division
// steps; fin XLEN + 1 cycles after go.
module vulcan_rv_muldiv_iter #(
    parameter integer XLEN = 64
) (
    input wire clk,
    input wire rst_n,
    input wire flush,
    input wire go,
    input wire [2:0] op,
    input wire word,
    input wire [XLEN-1:0] a,
    input wire [XLEN-1:0] b,
    output wire fin,
    output wire [XLEN-1:0] value
);
    localparam integer CW = $clog2(XLEN) + 1;        // counts 0 .. XLEN
    localparam integer W = XLEN / 2;
    reg run;
    reg [2:0] saved_op;
    reg saved_word, negate_product, negate_quotient, negate_remainder;
    reg zero_divisor;
    reg [CW-1:0] count;
    reg [XLEN-1:0] multiplicand, product_hi, product_lo;
    reg [XLEN-1:0] divisor, quotient;
    reg [XLEN-1:0] remainder;
    wire signed_div = op == 3'd4 || op == 3'd6;
    wire signed_a = op == 3'd1 || op == 3'd2 || signed_div;
    wire signed_b = op == 3'd1 || signed_div;
    wire [XLEN-1:0] aw = word ?
        (signed_a ? {{(XLEN-W){a[W-1]}}, a[W-1:0]} : {{(XLEN-W){1'b0}}, a[W-1:0]}) : a;
    wire [XLEN-1:0] bw = word ?
        (signed_b ? {{(XLEN-W){b[W-1]}}, b[W-1:0]} : {{(XLEN-W){1'b0}}, b[W-1:0]}) : b;
    wire aneg = signed_a && aw[XLEN-1];
    wire bneg = signed_b && bw[XLEN-1];
    wire [XLEN-1:0] amag = aneg ? (~aw + 1'b1) : aw;
    wire [XLEN-1:0] bmag = bneg ? (~bw + 1'b1) : bw;
    wire [XLEN:0] mul_sum = {1'b0, product_hi} + (product_lo[0] ? {1'b0, multiplicand} : {(XLEN+1){1'b0}});
    wire [XLEN:0] shifted_remainder = {remainder, quotient[XLEN-1]};
    wire can_subtract = shifted_remainder >= {1'b0, divisor};
    wire [XLEN-1:0] subtracted_remainder = XLEN'(shifted_remainder - {1'b0, divisor});
    wire [XLEN-1:0] signed_low = negate_product ? (~product_lo + 1'b1) : product_lo;
    wire [XLEN-1:0] signed_high = negate_product ?
        (~product_hi + {{(XLEN-1){1'b0}}, (product_lo == {XLEN{1'b0}})}) : product_hi;
    wire [XLEN-1:0] signed_q = zero_divisor ? {XLEN{1'b1}} : negate_quotient ? (~quotient + 1'b1) : quotient;
    wire [XLEN-1:0] signed_r = negate_remainder ? (~remainder + 1'b1) : remainder;
    wire [XLEN-1:0] final_full = !saved_op[2] ? (saved_op == 3'd0 ? signed_low : signed_high) :
                                 (saved_op[1] ? signed_r : signed_q);
    assign fin = run && count == CW'(XLEN);
    assign value = saved_word ? {{(XLEN-W){final_full[W-1]}}, final_full[W-1:0]} : final_full;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            run <= 1'b0;
            saved_op <= 3'b0;
            saved_word <= 1'b0;
            negate_product <= 1'b0;
            negate_quotient <= 1'b0;
            negate_remainder <= 1'b0;
            zero_divisor <= 1'b0;
            count <= {CW{1'b0}};
            multiplicand <= {XLEN{1'b0}};
            product_hi <= {XLEN{1'b0}};
            product_lo <= {XLEN{1'b0}};
            divisor <= {XLEN{1'b0}};
            quotient <= {XLEN{1'b0}};
            remainder <= {XLEN{1'b0}};
        end else if (flush) begin
            run <= 1'b0;
        end else if (go && !run) begin
            run <= 1'b1;
            count <= {CW{1'b0}};
            saved_op <= op;
            saved_word <= word;
            negate_product <= aneg ^ bneg;
            negate_quotient <= aneg ^ bneg;
            negate_remainder <= aneg;
            zero_divisor <= bmag == {XLEN{1'b0}};
            product_hi <= {XLEN{1'b0}};
            product_lo <= amag;
            multiplicand <= bmag;
            divisor <= bmag;
            quotient <= amag;
            remainder <= {XLEN{1'b0}};
        end else if (run) begin
            if (count < CW'(XLEN)) begin
                count <= count + 1'b1;
                if (!saved_op[2]) begin
                    product_hi <= mul_sum[XLEN:1];
                    product_lo <= {mul_sum[0], product_lo[XLEN-1:1]};
                end else begin
                    if (can_subtract) remainder <= subtracted_remainder;
                    else remainder <= XLEN'(shifted_remainder);
                    quotient <= {quotient[XLEN-2:0], can_subtract};
                end
            end else begin
                run <= 1'b0;
            end
        end
    end
endmodule
