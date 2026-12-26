// fp16_core: IEEE 754 binary16 add / sub / mul, round to nearest even,
// subnormals in full, canonical NaN 0x7E00, flags NV OF UF NX
// (UF: tininess after rounding, raised only when inexact).
//
// Free-running pipeline of three register stages (s1, s2, s3) and a
// combinational last stage: the inputs present before edge n give the
// output after edge n+2; the top registers that output on the next edge.
//
// Number representation used inside:
//   a finite operand is sig * 2^(E-25), sig = {e != 0, m} (11 bits),
//   E = max(e, 1); q = 2^-24.
//   ADD/SUB: the operands are ordered by magnitude (the 15-bit encoding is
//            monotone in |x|); the larger one is {sig_big, 3'b000}, the
//            smaller one {sig_small, 3'b000} shifted right by
//            d = E_big - E_small with every bit shifted out ORed into bit 0
//            (guard, round and sticky); X = mag_hi +/- mag_lo (15 bits) and the
//            value is X * q * 2^ep, ep = E_big - 4. No bit is lost for
//            d <= 3; for d >= 4 the result is > mag_hi/2, so it normalizes by at
//            most one bit left and the guard, round and sticky positions
//            keep the rounding of the exact sum (the usual G/R/S argument).
//            A tiny ADD/SUB result needs E_big <= 2, d <= 1: always exact.
//   MUL:     X = sig_a * sig_b (22 bits, exact), ep = E_a + E_b - 26.
// Rounder (one for both): p = index of X's leading one; the result's quantum
//   is q * 2^(sh + ep), sh = max(p - 10, -ep) (normal: 11 significant bits;
//   subnormal: the quantum q itself). M = X >> sh (< 2048), guard g, round r
//   and sticky st below it. Packed bits = ((sh + ep) << 10) + M + roundup:
//   the hidden bit of M carries into the exponent field, a subnormal has
//   sh + ep = 0, and a carry out of the mantissa raises the exponent.
//   Tininess after rounding: |exact| rounded to 11 bits with an unbounded
//   exponent is < 2^-14 iff M < 1024 and not (M == 1023 and g and r),
//   i.e. iff |exact| < 2^-14 - 2^-26 (in that range the quantum is q).
module fp16_core (
    input  logic        clk,
    input  logic        rst_n,
    input  logic [15:0] a,
    input  logic [15:0] b,
    input  logic [1:0]  op,      // 1 ADD, 2 SUB, 3 MUL (0 behaves as ADD)
    output logic [15:0] r,
    output logic        nv,
    output logic        of,
    output logic        uf,
    output logic        nx
);

    localparam logic [15:0] QNAN = 16'h7E00;

    // ------------------------------------------------------------------
    // Stage 1: unpack, specials, order and align the ADD operands, multiply
    // ------------------------------------------------------------------
    logic        sa, sb_raw, sb_eff;
    logic [4:0]  ea, eb;
    logic [9:0]  ma, mb;
    logic [10:0] siga, sigb;
    logic        a_nan, b_nan, a_snan, b_snan, a_inf, b_inf, a_zero, b_zero;
    logic        c1_mul;
    logic        c1_spec, c1_spec_nv;
    logic [15:0] c1_spec_r;

    logic        b_gt_a;
    logic [14:0] mag_hi, mag_lo;
    logic [4:0]  e_big, e_small, d;
    logic [13:0] xs_full, xs_mask;
    logic        xs_sticky;
    logic [13:0] c1_xbig, c1_xsmall;
    logic        c1_sbig;
    logic signed [7:0] c1_ep_add;

    logic [21:0] c1_prod;
    logic signed [7:0] c1_ep_mul;

    always_comb begin
        sa     = a[15];
        ea     = a[14:10];
        ma     = a[9:0];
        sb_raw = b[15];
        eb     = b[14:10];
        mb     = b[9:0];
        c1_mul = (op == 2'd3);
        sb_eff = (op == 2'd2) ? ~sb_raw : sb_raw;

        siga   = {(ea != 5'd0), ma};
        sigb   = {(eb != 5'd0), mb};

        a_nan  = (ea == 5'd31) && (ma != 10'd0);
        b_nan  = (eb == 5'd31) && (mb != 10'd0);
        a_snan = a_nan && !ma[9];
        b_snan = b_nan && !mb[9];
        a_inf  = (ea == 5'd31) && (ma == 10'd0);
        b_inf  = (eb == 5'd31) && (mb == 10'd0);
        a_zero = (ea == 5'd0) && (ma == 10'd0);
        b_zero = (eb == 5'd0) && (mb == 10'd0);

        c1_spec    = 1'b0;
        c1_spec_nv = 1'b0;
        c1_spec_r  = QNAN;
        if (a_nan || b_nan) begin
            c1_spec    = 1'b1;
            c1_spec_nv = a_snan || b_snan;
            c1_spec_r  = QNAN;
        end else if (c1_mul) begin
            if (a_inf || b_inf) begin
                c1_spec = 1'b1;
                if (a_zero || b_zero) begin
                    c1_spec_nv = 1'b1;
                    c1_spec_r  = QNAN;
                end else begin
                    c1_spec_r  = {sa ^ sb_raw, 15'h7C00};
                end
            end
        end else begin
            if (a_inf && b_inf && (sa != sb_eff)) begin
                c1_spec    = 1'b1;
                c1_spec_nv = 1'b1;
                c1_spec_r  = QNAN;
            end else if (a_inf) begin
                c1_spec    = 1'b1;
                c1_spec_r  = {sa, 15'h7C00};
            end else if (b_inf) begin
                c1_spec    = 1'b1;
                c1_spec_r  = {sb_eff, 15'h7C00};
            end
        end

        // ADD/SUB: order by magnitude, align the smaller one with G/R/S bits
        b_gt_a    = (b[14:0] > a[14:0]);
        mag_hi    = b_gt_a ? b[14:0] : a[14:0];
        mag_lo    = b_gt_a ? a[14:0] : b[14:0];
        c1_sbig   = b_gt_a ? sb_eff : sa;
        e_big     = (mag_hi[14:10] == 5'd0) ? 5'd1 : mag_hi[14:10];
        e_small   = (mag_lo[14:10] == 5'd0) ? 5'd1 : mag_lo[14:10];
        d         = e_big - e_small;                 // 0..29 for finite values
        c1_xbig   = {(mag_hi[14:10] != 5'd0), mag_hi[9:0], 3'b000};
        xs_full   = {(mag_lo[14:10] != 5'd0), mag_lo[9:0], 3'b000} >> d;
        xs_mask   = ~(14'h3FFF << d);                // the bits shifted out
        xs_sticky = |({(mag_lo[14:10] != 5'd0), mag_lo[9:0], 3'b000} & xs_mask);
        c1_xsmall = {xs_full[13:1], xs_full[0] | xs_sticky};
        c1_ep_add = $signed({3'd0, e_big}) - 8'sd4;

        // MUL: exact product, ep = max(ea,1) + max(eb,1) - 26
        c1_prod   = siga * sigb;
        c1_ep_mul = $signed({3'd0, (ea == 5'd0) ? 5'd1 : ea})
                  + $signed({3'd0, (eb == 5'd0) ? 5'd1 : eb})
                  - 8'sd26;
    end

    logic        s1_mul, s1_sa, s1_sb, s1_sm, s1_sbig;
    logic        s1_spec, s1_spec_nv;
    logic [15:0] s1_spec_r;
    logic [13:0] s1_xbig, s1_xsmall;
    logic signed [7:0] s1_ep_add;
    logic [21:0] s1_prod;
    logic signed [7:0] s1_ep_mul;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s1_mul     <= 1'b0;
            s1_sa      <= 1'b0;
            s1_sb      <= 1'b0;
            s1_sm      <= 1'b0;
            s1_sbig    <= 1'b0;
            s1_spec    <= 1'b0;
            s1_spec_nv <= 1'b0;
            s1_spec_r  <= 16'd0;
            s1_xbig    <= 14'd0;
            s1_xsmall  <= 14'd0;
            s1_ep_add  <= 8'sd0;
            s1_prod    <= 22'd0;
            s1_ep_mul  <= 8'sd0;
        end else begin
            s1_mul     <= c1_mul;
            s1_sa      <= sa;
            s1_sb      <= sb_eff;
            s1_sm      <= sa ^ sb_raw;
            s1_sbig    <= c1_sbig;
            s1_spec    <= c1_spec;
            s1_spec_nv <= c1_spec_nv;
            s1_spec_r  <= c1_spec_r;
            s1_xbig    <= c1_xbig;
            s1_xsmall  <= c1_xsmall;
            s1_ep_add  <= c1_ep_add;
            s1_prod    <= c1_prod;
            s1_ep_mul  <= c1_ep_mul;
        end
    end

    // ------------------------------------------------------------------
    // Stage 2: mag_hi +/- mag_lo (never negative), select the rounder's operand
    // ------------------------------------------------------------------
    logic        eff_sub;
    logic [14:0] mag_add;
    logic [21:0] c2_x;
    logic signed [7:0] c2_ep;
    logic        c2_zero, c2_sign;

    always_comb begin
        eff_sub = s1_sa ^ s1_sb;
        if (eff_sub)
            mag_add = {1'b0, s1_xbig} - {1'b0, s1_xsmall};
        else
            mag_add = {1'b0, s1_xbig} + {1'b0, s1_xsmall};

        if (s1_mul) begin
            c2_x  = s1_prod;
            c2_ep = s1_ep_mul;
        end else begin
            c2_x  = {7'd0, mag_add};
            c2_ep = s1_ep_add;
        end
        c2_zero = (c2_x == 22'd0);
        if (s1_mul)
            c2_sign = s1_sm;
        else if (c2_zero)
            c2_sign = s1_sa & s1_sb;     // only (-0) + (-0) is -0
        else
            c2_sign = s1_sbig;           // the sign of the larger magnitude
    end

    logic        s2_spec, s2_spec_nv;
    logic [15:0] s2_spec_r;
    logic [21:0] s2_x;
    logic signed [7:0] s2_ep;
    logic        s2_zero, s2_sign;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s2_spec    <= 1'b0;
            s2_spec_nv <= 1'b0;
            s2_spec_r  <= 16'd0;
            s2_x       <= 22'd0;
            s2_ep      <= 8'sd0;
            s2_zero    <= 1'b0;
            s2_sign    <= 1'b0;
        end else begin
            s2_spec    <= s1_spec;
            s2_spec_nv <= s1_spec_nv;
            s2_spec_r  <= s1_spec_r;
            s2_x       <= c2_x;
            s2_ep      <= c2_ep;
            s2_zero    <= c2_zero;
            s2_sign    <= c2_sign;
        end
    end

    // ------------------------------------------------------------------
    // Stage 3: leading one, shift to the result's quantum, guard/round/sticky
    // ------------------------------------------------------------------
    // leading-one index of a 32-bit vector, as a tree
    logic [31:0]       lz_in;
    logic [15:0]       v1;
    logic [15:0][0:0]  i1;
    logic [7:0]        v2;
    logic [7:0][1:0]   i2;
    logic [3:0]        v3;
    logic [3:0][2:0]   i3;
    logic [1:0]        v4;
    logic [1:0][3:0]   i4;
    logic [4:0]        p;

    always_comb begin
        lz_in = {10'd0, s2_x};
        for (int k = 0; k < 16; k++) begin
            v1[k] = lz_in[2*k+1] | lz_in[2*k];
            i1[k] = lz_in[2*k+1];
        end
        for (int k = 0; k < 8; k++) begin
            v2[k] = v1[2*k+1] | v1[2*k];
            i2[k] = v1[2*k+1] ? {1'b1, i1[2*k+1]} : {1'b0, i1[2*k]};
        end
        for (int k = 0; k < 4; k++) begin
            v3[k] = v2[2*k+1] | v2[2*k];
            i3[k] = v2[2*k+1] ? {1'b1, i2[2*k+1]} : {1'b0, i2[2*k]};
        end
        for (int k = 0; k < 2; k++) begin
            v4[k] = v3[2*k+1] | v3[2*k];
            i4[k] = v3[2*k+1] ? {1'b1, i3[2*k+1]} : {1'b0, i3[2*k]};
        end
        p = v4[1] ? {1'b1, i4[1]} : {1'b0, i4[0]};
    end

    logic signed [7:0] sh_norm, sh_sub, sh_s;
    logic [4:0]  sh;
    logic [3:0]  shl;
    logic [23:0] xe, t, lowmask;
    logic [10:0] c3_m;
    logic        c3_g, c3_r, c3_st;
    logic signed [7:0] base_s;
    logic [5:0]  c3_base;

    always_comb begin
        sh_norm = $signed({3'd0, p}) - 8'sd10;
        sh_sub  = -s2_ep;
        sh_s    = (sh_norm > sh_sub) ? sh_norm : sh_sub;
        // -10 <= sh_s <= 24 for every finite X != 0. Right shift (sh_s >= 0):
        // ADD p <= 14, -ep <= 3; MUL p <= 21, -ep <= 24. Left shift
        // (sh_s < 0): only an ADD/SUB that cancelled to p < 10 (then
        // X < 2^10, nothing is lost: g = r = st = 0). X == 0 is decided apart.
        sh  = sh_s[4:0];
        shl = 4'(-sh_s);

        xe      = {s2_x, 2'b00};
        lowmask = ~({24{1'b1}} << sh);
        if (sh_s < 8'sd0) begin
            t     = xe << shl;
            c3_st = 1'b0;
        end else begin
            t     = xe >> sh;
            c3_st = |(xe & lowmask);
        end
        c3_m    = t[12:2];
        c3_g    = t[1];
        c3_r    = t[0];

        base_s  = sh_s + s2_ep;                  // >= 0 for a nonzero finite X
        c3_base = base_s[5:0];
    end

    logic        s3_spec, s3_spec_nv;
    logic [15:0] s3_spec_r;
    logic        s3_zero, s3_sign;
    logic [10:0] s3_m;
    logic        s3_g, s3_r, s3_st;
    logic [5:0]  s3_base;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s3_spec    <= 1'b0;
            s3_spec_nv <= 1'b0;
            s3_spec_r  <= 16'd0;
            s3_zero    <= 1'b0;
            s3_sign    <= 1'b0;
            s3_m       <= 11'd0;
            s3_g       <= 1'b0;
            s3_r       <= 1'b0;
            s3_st      <= 1'b0;
            s3_base    <= 6'd0;
        end else begin
            s3_spec    <= s2_spec;
            s3_spec_nv <= s2_spec_nv;
            s3_spec_r  <= s2_spec_r;
            s3_zero    <= s2_zero;
            s3_sign    <= s2_sign;
            s3_m       <= c3_m;
            s3_g       <= c3_g;
            s3_r       <= c3_r;
            s3_st      <= c3_st;
            s3_base    <= c3_base;
        end
    end

    // ------------------------------------------------------------------
    // Stage 4 (combinational, registered by the top): round, pack, flags
    // ------------------------------------------------------------------
    logic        inexact, roundup, ovf, tiny;
    logic [16:0] bits;

    always_comb begin
        inexact = s3_g | s3_r | s3_st;
        roundup = s3_g & (s3_r | s3_st | s3_m[0]);
        bits    = {1'b0, s3_base, 10'd0} + {6'd0, s3_m} + {16'd0, roundup};
        ovf     = (bits >= 17'h07C00);
        tiny    = !s3_m[10] && !((s3_m[9:0] == 10'h3FF) && s3_g && s3_r);

        r  = 16'd0;
        nv = 1'b0;
        of = 1'b0;
        uf = 1'b0;
        nx = 1'b0;
        if (s3_spec) begin
            r  = s3_spec_r;
            nv = s3_spec_nv;
        end else if (s3_zero) begin
            r  = {s3_sign, 15'd0};
        end else if (ovf) begin
            r  = {s3_sign, 15'h7C00};
            of = 1'b1;
            nx = 1'b1;
        end else begin
            r  = {s3_sign, bits[14:0]};
            nx = inexact;
            uf = tiny & inexact;
        end
    end

endmodule
