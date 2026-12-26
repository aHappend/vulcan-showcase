// sincos16_core: 16-bit phase -> (sin, cos) in Q1.15 (unit 1/32767), one phase per clock, fixed latency L = 32.
//
// vulcan_cordic (IP library, copied unchanged) in circular rotation mode, DATA_W=16, ANGLE_W=16, ITER=18,
// PIPELINED=1: x = 32767, y = 0, z = phase; cos = x', sin = y'; m_ready is tied to 1, so its credit-based s_ready
// is 1 from the edge after reset is released and the CORDIC never stalls.
// The CORDIC's own latency (s_valid sampled at E0 -> m_valid seen after E0+25) is 25 clocks; PAD = 7 more register
// stages bring the core to exactly L = 32 (spec/architecture.md section 3). The pad's valid bits are reset, so
// nothing that was in flight before reset comes out after it.
`timescale 1ns/1ps
module sincos16_core (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        in_valid,
    input  logic [15:0] in_phase,
    output logic        out_valid,
    output logic [15:0] out_sin,
    output logic [15:0] out_cos
);
    localparam int CORDIC_LAT = 25;
    localparam int L          = 32;
    localparam int PAD        = L - CORDIC_LAT;     // 7

    logic        rst;
    logic        c_valid;
    logic [31:0] c_xy;
    /* verilator lint_off UNUSEDSIGNAL */
    logic        c_s_ready;
    logic [15:0] c_z;
    logic [1:0]  c_sat;
    logic        c_mode, c_last;
    /* verilator lint_on UNUSEDSIGNAL */

    assign rst = ~rst_n;

    vulcan_cordic #(
        .DATA_W   (16),
        .ANGLE_W  (16),
        .ITER     (18),
        .PIPELINED(1),
        .COORD    (0)
    ) u_cordic (
        .clk    (clk),
        .rst    (rst),
        .s_valid(in_valid),
        .s_ready(c_s_ready),
        .s_xy   ({16'd0, 16'sd32767}),               // {y, x}
        .s_z    (in_phase),
        .s_mode (1'b0),                              // rotation
        .s_last (1'b0),
        .m_valid(c_valid),
        .m_ready(1'b1),
        .m_xy   (c_xy),                              // {sin, cos}
        .m_z    (c_z),
        .m_sat  (c_sat),
        .m_mode (c_mode),
        .m_last (c_last)
    );

    // latency padding: PAD stages; valid with reset, data without
    logic [PAD-1:0] pv_q;
    logic [31:0]    pd_q [PAD];

    always_ff @(posedge clk) begin
        if (rst) pv_q <= '0;
        else     pv_q <= {pv_q[PAD-2:0], c_valid};
        pd_q[0] <= c_xy;
        for (int i = 1; i < PAD; i++) pd_q[i] <= pd_q[i-1];
    end

    assign out_valid = pv_q[PAD-1];
    assign out_cos   = pd_q[PAD-1][15:0];
    assign out_sin   = pd_q[PAD-1][31:16];
endmodule
