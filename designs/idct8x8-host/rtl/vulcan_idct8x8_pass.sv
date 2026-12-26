// vulcan_idct8x8_pass: one 8-point inverse DCT pass of vulcan_idct8x8, y[n] = (sum_u A[n][u] x[u] + 2^(SH - 1)) >> SH
// with A[n][u] = round(2^16 c(u) cos((2 n + 1) u pi / 16) / 2), c(0) = 1 / sqrt 2, c(u > 0) = 1: products, even and
// odd sums (A[7 - n][u] = (-1)^u A[n][u]), then y[n] = E[n] + O[n], y[7 - n] = E[n] - O[n] and the rounding; three
// clocks, no stall.
`timescale 1ns/1ps
module vulcan_idct8x8_pass #(
    parameter int IW = 12,  // input bits (signed)
    parameter int SH = 11,  // right shift of the sums, rounding half up
    parameter int OW = 19   // output bits (signed), the shifted sums' range
) (
    input  logic            clk,
    input  logic [8*IW-1:0] x,      // x[u] in bits [IW u +: IW]
    output logic [8*OW-1:0] y       // y[n] in bits [OW n +: OW]
);
    localparam int PW = IW + 16;    // a product
    localparam int AW = IW + 19;    // a sum of eight
    localparam logic [511:0] AT = {
        256'h8276cf046a6e5a82b8e389be18f95a826a6e764218f9a57e8276cf04471d5a82,
        256'hb8e389be8276a57ee70730fc6a6e5a8218f930fc471d5a826a6e76427d8a5a82
    };

    function automatic logic signed [15:0] a(input int n, input int u);
        a = $signed(AT[16 * (8 * n + u) +: 16]);
    endfunction

    logic signed [PW-1:0] pe [4][4];    // n, even u / 2
    logic signed [PW-1:0] po [4][4];    // n, odd (u - 1) / 2
    logic signed [AW-1:0] se [4];
    logic signed [AW-1:0] so [4];

    always_ff @(posedge clk) begin
        for (int n = 0; n < 4; n++) begin
            for (int k = 0; k < 4; k++) begin
                pe[n][k] <= PW'($signed(x[IW * (2 * k) +: IW]) * a(n, 2 * k));
                po[n][k] <= PW'($signed(x[IW * (2 * k + 1) +: IW]) * a(n, 2 * k + 1));
            end
        end
        for (int n = 0; n < 4; n++) begin
            se[n] <= AW'(pe[n][0]) + AW'(pe[n][1]) + AW'(pe[n][2]) + AW'(pe[n][3]);
            so[n] <= AW'(po[n][0]) + AW'(po[n][1]) + AW'(po[n][2]) + AW'(po[n][3]);
        end
        for (int n = 0; n < 4; n++) begin
            logic signed [AW-1:0] hi, lo;
            hi = se[n] + so[n] + AW'(1 << (SH - 1));
            lo = se[n] - so[n] + AW'(1 << (SH - 1));
            y[OW * n +: OW]       <= OW'(hi >>> SH);
            y[OW * (7 - n) +: OW] <= OW'(lo >>> SH);
        end
    end
endmodule
