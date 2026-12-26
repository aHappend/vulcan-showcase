`timescale 1ns/1ps
// dot_mac: 64 lanes of int16 x int16 into exact 64-bit sums (spec §7). No back-pressure; one group pair per cycle.
//   Stage 0  a0 (lanes >= cnt set to 0), b0, v0 (lane valid: fire && lane < cnt), val0 = fire
//   Stage 1  32 sums of two products (33 bits; two 16x16 multiplies per DSP block), 32 pair sums of A, 32 pair counts
//   Stages 2..6  adder trees, a register after every level (dot 40 bits, sum(A) 24 bits, lane count 7 bits)
//   Stage 7  accumulate when val6: the low 32 bits of each 64-bit sum with their carry, the lane count (count_acc);
//   Stage 8  the high 32 bits of each sum (the stage-7 carry and sign word)
//   So the sums are final 9 edges after the last fire; the caller waits longer than that (DRAIN).
//   The element count is counted here, in the accumulate stage, from the lanes that enter it (v0 down the tree), not
//   from N.
module dot_mac (
    input  wire          clk,
    input  wire          rst,
    input  wire          clear,      // job setup: zero the accumulators
    input  wire          fire,
    input  wire [1023:0] a,
    input  wire [1023:0] b,
    input  wire [6:0]    cnt,        // valid lanes of this group pair, 1..64
    output wire [63:0]   dot,
    output wire [63:0]   suma,
    output wire [31:0]   count
);
    // ---- stage 0
    logic [1023:0] a0, b0;
    logic [63:0]   v0;
    logic          val0;
    logic [63:0]   lane_on;
    always_comb begin
        for (int k = 0; k < 64; k++) lane_on[k] = (7'(k) < cnt);
    end
    always_ff @(posedge clk) begin
        for (int k = 0; k < 64; k++) a0[16*k +: 16] <= lane_on[k] ? a[16*k +: 16] : 16'd0;
        b0 <= b;
    end
    always_ff @(posedge clk) begin
        if (rst) begin
            v0 <= '0; val0 <= 1'b0;
        end else begin
            v0   <= fire ? lane_on : 64'd0;
            val0 <= fire;
        end
    end

    // ---- stage 1: two products per DSP block, summed
    logic [32:0] d1 [0:31];
    logic [23:0] s1 [0:31];
    logic [6:0]  c1 [0:31];
    logic        val1;
    genvar gk;
    generate
        for (gk = 0; gk < 32; gk = gk + 1) begin : g_p
            wire signed [15:0] xa0 = a0[32*gk      +: 16];
            wire signed [15:0] xb0 = b0[32*gk      +: 16];
            wire signed [15:0] xa1 = a0[32*gk + 16 +: 16];
            wire signed [15:0] xb1 = b0[32*gk + 16 +: 16];
            /* verilator lint_off WIDTHEXPAND */
            wire signed [31:0] p0 = xa0 * xb0;
            wire signed [31:0] p1 = xa1 * xb1;
            /* verilator lint_on WIDTHEXPAND */
            always_ff @(posedge clk) begin
                d1[gk] <= {p0[31], p0} + {p1[31], p1};
                s1[gk] <= {{8{xa0[15]}}, xa0} + {{8{xa1[15]}}, xa1};
                c1[gk] <= {6'd0, v0[2*gk]} + {6'd0, v0[2*gk+1]};
            end
        end
    endgenerate

    // ---- stages 2..6: adder trees
    logic [39:0] d2 [0:15], d3 [0:7], d4 [0:3], d5 [0:1], d6;
    logic [23:0] s2 [0:15], s3 [0:7], s4 [0:3], s5 [0:1], s6;
    logic [6:0]  c2 [0:15], c3 [0:7], c4 [0:3], c5 [0:1], c6;
    logic        val2, val3, val4, val5, val6;
    always_ff @(posedge clk) begin
        for (int i = 0; i < 16; i++) begin
            d2[i] <= {{7{d1[2*i][32]}}, d1[2*i]} + {{7{d1[2*i+1][32]}}, d1[2*i+1]};
            s2[i] <= s1[2*i] + s1[2*i+1];
            c2[i] <= c1[2*i] + c1[2*i+1];
        end
        for (int i = 0; i < 8; i++) begin
            d3[i] <= d2[2*i] + d2[2*i+1];
            s3[i] <= s2[2*i] + s2[2*i+1];
            c3[i] <= c2[2*i] + c2[2*i+1];
        end
        for (int i = 0; i < 4; i++) begin
            d4[i] <= d3[2*i] + d3[2*i+1];
            s4[i] <= s3[2*i] + s3[2*i+1];
            c4[i] <= c3[2*i] + c3[2*i+1];
        end
        for (int i = 0; i < 2; i++) begin
            d5[i] <= d4[2*i] + d4[2*i+1];
            s5[i] <= s4[2*i] + s4[2*i+1];
            c5[i] <= c4[2*i] + c4[2*i+1];
        end
        d6 <= d5[0] + d5[1];
        s6 <= s5[0] + s5[1];
        c6 <= c5[0] + c5[1];
    end
    always_ff @(posedge clk) begin
        if (rst) begin
            val1 <= 1'b0; val2 <= 1'b0; val3 <= 1'b0; val4 <= 1'b0; val5 <= 1'b0; val6 <= 1'b0;
        end else begin
            val1 <= val0; val2 <= val1; val3 <= val2; val4 <= val3; val5 <= val4; val6 <= val5;
        end
    end

    // ---- stages 7, 8: 64-bit accumulators in two 32-bit halves; the element count
    logic [31:0] dot_lo, dot_hi, dot_hin, sa_lo, sa_hi, sa_hin, cnt_acc;
    logic        dot_cy, sa_cy;
    always_ff @(posedge clk) begin
        if (rst || clear) begin
            dot_lo <= '0; dot_hi <= '0; dot_hin <= '0; dot_cy <= 1'b0;
            sa_lo  <= '0; sa_hi  <= '0; sa_hin  <= '0; sa_cy  <= 1'b0;
            cnt_acc <= '0;
        end else begin
            if (val6) begin
                {dot_cy, dot_lo} <= {1'b0, dot_lo} + {1'b0, d6[31:0]};
                dot_hin          <= {{24{d6[39]}}, d6[39:32]};
                {sa_cy, sa_lo}   <= {1'b0, sa_lo} + {1'b0, {8{s6[23]}}, s6};
                sa_hin           <= {32{s6[23]}};
                cnt_acc          <= cnt_acc + {25'd0, c6};   // the lanes that enter the accumulator this cycle
            end else begin
                dot_cy <= 1'b0; dot_hin <= '0;
                sa_cy  <= 1'b0; sa_hin  <= '0;
            end
            dot_hi <= dot_hi + dot_hin + {31'd0, dot_cy};
            sa_hi  <= sa_hi  + sa_hin  + {31'd0, sa_cy};
        end
    end

    assign dot   = {dot_hi, dot_lo};
    assign suma  = {sa_hi, sa_lo};
    assign count = cnt_acc;
endmodule
