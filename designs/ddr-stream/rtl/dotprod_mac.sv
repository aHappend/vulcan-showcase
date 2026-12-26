`timescale 1ns/1ps
// dotprod_add_tree64: sum of 64 signed IN_W-bit elements (din element k = bits [k*IN_W +: IN_W]), exact, as an
// IN_W+6-bit signed value; one adder level per register stage, latency 6 clocks, one input per clock.
module dotprod_add_tree64 #(
    parameter int IN_W = 32
) (
    input  wire                 clk,
    input  wire [64*IN_W-1:0]   din,
    output wire [IN_W+5:0]      dout
);
    logic signed [IN_W:0]   l1 [0:31];
    logic signed [IN_W+1:0] l2 [0:15];
    logic signed [IN_W+2:0] l3 [0:7];
    logic signed [IN_W+3:0] l4 [0:3];
    logic signed [IN_W+4:0] l5 [0:1];
    logic signed [IN_W+5:0] l6;

    always_ff @(posedge clk) begin
        for (int k = 0; k < 32; k++) begin
            l1[k] <= $signed({din[(2*k)*IN_W + IN_W - 1], din[(2*k)*IN_W +: IN_W]})
                   + $signed({din[(2*k+1)*IN_W + IN_W - 1], din[(2*k+1)*IN_W +: IN_W]});
        end
        for (int k = 0; k < 16; k++) l2[k] <= {l1[2*k][IN_W], l1[2*k]} + {l1[2*k+1][IN_W], l1[2*k+1]};
        for (int k = 0; k < 8; k++)  l3[k] <= {l2[2*k][IN_W+1], l2[2*k]} + {l2[2*k+1][IN_W+1], l2[2*k+1]};
        for (int k = 0; k < 4; k++)  l4[k] <= {l3[2*k][IN_W+2], l3[2*k]} + {l3[2*k+1][IN_W+2], l3[2*k+1]};
        for (int k = 0; k < 2; k++)  l5[k] <= {l4[2*k][IN_W+3], l4[2*k]} + {l4[2*k+1][IN_W+3], l4[2*k+1]};
        l6 <= {l5[0][IN_W+4], l5[0]} + {l5[1][IN_W+4], l5[1]};
    end
    assign dout = l6;
endmodule

// dotprod_mac: the job's datapath (comp_clk). One beat pair a cycle: in_a / in_b hold elements k = 0..63 of a beat
// of A and of B (int16, bits [16k+15:16k]); lanes k >= in_nl (the valid lanes of the pair, 1..64) are forced to 0
// before the multipliers and adders, so bytes past a vector's end are never summed. Per pair: the 64 products a*b
// (exact 32-bit), the 64 a's and the 64 lane-enable bits each go through a 6-level adder tree (38, 22 and 8 bits) and
// enter the 64-bit accumulators dot, suma and cnt in the same stage: cnt counts the lanes that entered the
// accumulators (the popcount of the mask the lanes were gated by), never a copy of N.
// Pipeline: in_* registered by the caller (C0) -> M1 mask -> M2 product -> M3 product register -> trees T1..T6 -> ACC:
// a pair sampled at edge e (M1) enters the accumulators at edge e+9; done is high in the cycle after the edge that
// accumulated the pair flagged in_last. clear (job start, pipeline empty) zeros the accumulators.
module dotprod_mac (
    input  wire          clk,
    input  wire          rst,
    input  wire          clear,
    input  wire          in_v,
    input  wire          in_last,
    input  wire [6:0]    in_nl,
    input  wire [1023:0] in_a,
    input  wire [1023:0] in_b,
    output logic [63:0]  dot,
    output logic [63:0]  suma,
    output logic [63:0]  cnt,
    output logic         done
);
    // ---- M1: lane mask
    logic [63:0][15:0] a1, b1;
    logic [63:0]       m1;
    always_ff @(posedge clk) begin
        for (int k = 0; k < 64; k++) begin
            m1[k] <= in_v && (7'(k) < in_nl);
            a1[k] <= (in_v && (7'(k) < in_nl)) ? in_a[16*k +: 16] : 16'd0;
            b1[k] <= (in_v && (7'(k) < in_nl)) ? in_b[16*k +: 16] : 16'd0;
        end
    end

    // ---- M2, M3: products (DSP blocks, with their pipeline and output registers)
    logic [63:0][31:0] p2, p3;
    logic [63:0][15:0] a2, a3;
    logic [63:0]       m2, m3;
    always_ff @(posedge clk) begin
        for (int k = 0; k < 64; k++) begin
            p2[k] <= $signed(a1[k]) * $signed(b1[k]);
        end
        p3 <= p2;
        a2 <= a1;
        a3 <= a2;
        m2 <= m1;
        m3 <= m2;
    end

    // ---- trees (lane enables as 2-bit signed 0 / 1)
    logic [127:0] m3w;
    always_comb begin
        for (int k = 0; k < 64; k++) m3w[2*k +: 2] = {1'b0, m3[k]};
    end
    wire [37:0] dot_t;
    wire [21:0] suma_t;
    wire [7:0]  cnt_t;
    dotprod_add_tree64 #(.IN_W(32)) u_dot_tree  (.clk(clk), .din(p3),  .dout(dot_t));
    dotprod_add_tree64 #(.IN_W(16)) u_suma_tree (.clk(clk), .din(a3),  .dout(suma_t));
    dotprod_add_tree64 #(.IN_W(2))  u_cnt_tree  (.clk(clk), .din(m3w), .dout(cnt_t));

    // ---- valid / last alongside: 3 stages (M1..M3) + 6 tree levels
    logic [8:0] v_sr, l_sr;
    always_ff @(posedge clk) begin
        if (rst) begin
            v_sr <= '0;
            l_sr <= '0;
        end else begin
            v_sr <= {v_sr[7:0], in_v};
            l_sr <= {l_sr[7:0], in_v && in_last};
        end
    end

    // ---- ACC
    always_ff @(posedge clk) begin
        if (rst || clear) begin
            dot  <= '0;
            suma <= '0;
            cnt  <= '0;
            done <= 1'b0;
        end else begin
            if (v_sr[8]) begin
                dot  <= dot  + {{26{dot_t[37]}}, dot_t};
                suma <= suma + {{42{suma_t[21]}}, suma_t};
                cnt  <= cnt  + {56'd0, cnt_t};
            end
            done <= v_sr[8] && l_sr[8];
        end
    end
endmodule
