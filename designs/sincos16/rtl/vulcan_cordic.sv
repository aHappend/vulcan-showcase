// vulcan_cordic: fixed-point CORDIC in circular, hyperbolic or linear coordinates (COORD), rotation and vectoring,
// one operation per beat, the mode chosen per beat.
//
// Function (bit-exact), D = DATA_W, A = ANGLE_W, N = ITER:
//   G = clog2(N) + 1 guard bits; x / y run at WX = D + 2 + G bits (they grow by less than 4: K sqrt 2 circular,
//   prod (1 + 2^-i_k) < 2.6 hyperbolic, 3 linear), the angle at WZ = A + G bits. X0 = x 2^G, Y0 = y 2^G,
//   Z0 = z 2^G; a pre-rotation; N micro-rotations k = 0 .. N - 1 with shift i_k: Y' = Y + s (X >>> i_k),
//   Z' = Z - s A_k, and X' = X - s (Y >>> i_k) (circular), X + s (Y >>> i_k) (hyperbolic), X (linear), where
//   s = +1 when (rotation and Z >= 0) or (vectoring and Y < 0), else -1; then x' = sat_D(rne(X_N C / 2^(24+G))),
//   y' likewise, z' = rne(Z_N / 2^G) modulo 2^A.
//   COORD 0, circular: z a binary angle (2^A per turn, wrapping modulo a turn); i_k = k; A_k = nearest(atan(2^-k)
//   2^WZ / 2 pi); C = nearest(2^24 / K_N), K_N = prod sqrt(1 + 4^-i_k); pre-rotation (exact): rotation by -90 / +90
//   degrees when z is at or past +90 / below -90 degrees, vectoring by 180 degrees when x < 0.
//   Rotation: (x cos t - y sin t, x sin t + y cos t), t = z 2 pi / 2^A (sin / cos: x = 2^(D-1) - 1, y = 0), z' the
//   residual angle. Vectoring: (hypot(x, y), residual y, z + atan2(y, x)).
//   COORD 1, hyperbolic: z = s_z / 2^(A-2) in [-2, 2); i_k = 1, 2, 3, 4, 4, 5, .., 13, 13, 14, .. (4 and 13
//   repeated); A_k = nearest(atanh(2^-i_k) 2^(WZ-2)); C = nearest(2^24 / K_N), K_N = prod sqrt(1 - 4^-i_k);
//   pre-rotation: vectoring with x < 0 negates x and y. Rotation, |t| <= 1.118 (the sum of atanh(2^-i_k)):
//   (x cosh t + y sinh t, x sinh t + y cosh t), so x = y gives x e^t. Vectoring, |y| <= 0.806 |x|:
//   (sqrt(x^2 - y^2), residual y, z + atanh(y / x)).
//   COORD 2, linear: z = s_z / 2^(A-2) in [-2, 2); i_k = k; A_k = 2^(WZ-2-k) (0 past WZ - 2); C = 2^24 (no gain);
//   pre-rotation as hyperbolic. Rotation: (x, y + x t). Vectoring, |y| < 2 |x|: (|x|, residual y, z + y / x).
//   Outside those ranges the result is still the algorithm's, bit for bit; it is no longer the function.
// Architecture: PIPELINED = 1: one register stage per micro-rotation (fixed shifts), one operation per clock;
// PIPELINED = 0: one shared micro-rotation stage (barrel shifters, the constants indexed by the iteration) runs
// the N iterations of one operation in N clocks (II = N). Both: the gain product in two DSP blocks (27x27, input and
// output registers; linear: a shift), an RNE stage and a saturation stage, then an output FIFO; the datapath never
// stalls: back-pressure is by credits (s_ready while fewer than FIFO_D operations are in flight or buffered).
// Ports: s_xy = {y, x} (x at [D-1:0]), s_z the angle, s_mode 0 rotation / 1 vectoring, s_last a marker carried to
// m_last; m_xy = {y', x'}, m_z = z', m_sat = {y' clamped, x' clamped}, m_mode = s_mode.
// Clock / reset: one clock (clk), synchronous active-high rst: drops every operation in flight and buffered;
// s_ready is low from the cycle after rst rises until the cycle after it falls; datapath registers have no reset.
`timescale 1ns/1ps
module vulcan_cordic #(
    parameter int DATA_W    = 16,
    parameter int ANGLE_W   = 16,
    parameter int ITER      = 16,
    parameter int PIPELINED = 1,
    parameter int COORD     = 0     // 0 circular, 1 hyperbolic, 2 linear
) (
    input  logic                  clk,
    input  logic                  rst,
    input  logic                  s_valid,
    output logic                  s_ready,
    input  logic [2*DATA_W-1:0]   s_xy,
    input  logic [ANGLE_W-1:0]    s_z,
    input  logic                  s_mode,
    input  logic                  s_last,
    output logic                  m_valid,
    input  logic                  m_ready,
    output logic [2*DATA_W-1:0]   m_xy,
    output logic [ANGLE_W-1:0]    m_z,
    output logic [1:0]            m_sat,
    output logic                  m_mode,
    output logic                  m_last
);
    // ------------------------------------------------------------------------------------------------ constants
    // T_i = nearest(atan(2^-i) 2^64 / 2 pi) (a turn = 2^64), C_n = nearest(2^24 / K_n)
    function automatic logic [63:0] cordic_atan64(input int i);
        case (i)
             0: cordic_atan64 = 64'h2000000000000000;
             1: cordic_atan64 = 64'h12E4051D9DF30866;
             2: cordic_atan64 = 64'h09FB385B5EE39E8E;
             3: cordic_atan64 = 64'h051111D41DDD9A1B;
             4: cordic_atan64 = 64'h028B0D430E589AED;
             5: cordic_atan64 = 64'h0145D7E159046278;
             6: cordic_atan64 = 64'h00A2F61E5C28262A;
             7: cordic_atan64 = 64'h00517C5511D442AF;
             8: cordic_atan64 = 64'h0028BE5346D0C337;
             9: cordic_atan64 = 64'h00145F2EBB30AB38;
            10: cordic_atan64 = 64'h000A2F980091BA7B;
            11: cordic_atan64 = 64'h000517CC14A80CB7;
            12: cordic_atan64 = 64'h00028BE60CDFEC62;
            13: cordic_atan64 = 64'h000145F306C172F2;
            14: cordic_atan64 = 64'h0000A2F9836AE911;
            15: cordic_atan64 = 64'h0000517CC1B6BA7C;
            16: cordic_atan64 = 64'h000028BE60DB85FC;
            17: cordic_atan64 = 64'h0000145F306DC816;
            18: cordic_atan64 = 64'h00000A2F9836E4AE;
            19: cordic_atan64 = 64'h00000517CC1B726B;
            20: cordic_atan64 = 64'h0000028BE60DB938;
            21: cordic_atan64 = 64'h00000145F306DC9C;
            22: cordic_atan64 = 64'h000000A2F9836E4E;
            23: cordic_atan64 = 64'h000000517CC1B727;
            24: cordic_atan64 = 64'h00000028BE60DB94;
            25: cordic_atan64 = 64'h000000145F306DCA;
            26: cordic_atan64 = 64'h0000000A2F9836E5;
            27: cordic_atan64 = 64'h0000000517CC1B72;
            28: cordic_atan64 = 64'h000000028BE60DB9;
            29: cordic_atan64 = 64'h0000000145F306DD;
            default: cordic_atan64 = 64'h0;
        endcase
    endfunction

    function automatic logic [23:0] cordic_gain24(input int n);
        case (n)
             1: cordic_gain24 = 24'd11863283;
             2: cordic_gain24 = 24'd10610843;
             3: cordic_gain24 = 24'd10294030;
             4: cordic_gain24 = 24'd10214538;
             5: cordic_gain24 = 24'd10194646;
             6: cordic_gain24 = 24'd10189672;
             7: cordic_gain24 = 24'd10188428;
             8: cordic_gain24 = 24'd10188117;
             9: cordic_gain24 = 24'd10188040;
            10: cordic_gain24 = 24'd10188020;
            11: cordic_gain24 = 24'd10188015;
            12: cordic_gain24 = 24'd10188014;
            13: cordic_gain24 = 24'd10188014;
            14: cordic_gain24 = 24'd10188014;
            15: cordic_gain24 = 24'd10188014;
            16: cordic_gain24 = 24'd10188014;
            17: cordic_gain24 = 24'd10188014;
            18: cordic_gain24 = 24'd10188014;
            19: cordic_gain24 = 24'd10188014;
            20: cordic_gain24 = 24'd10188014;
            21: cordic_gain24 = 24'd10188014;
            22: cordic_gain24 = 24'd10188014;
            23: cordic_gain24 = 24'd10188014;
            24: cordic_gain24 = 24'd10188014;
            25: cordic_gain24 = 24'd10188014;
            26: cordic_gain24 = 24'd10188014;
            27: cordic_gain24 = 24'd10188014;
            28: cordic_gain24 = 24'd10188014;
            29: cordic_gain24 = 24'd10188014;
            30: cordic_gain24 = 24'd10188014;
            default: cordic_gain24 = 24'd0;
        endcase
    endfunction

    // hyperbolic: H_i = nearest(atanh(2^-i) 2^62) (2^64 spans [-2, 2)), the shift of micro-rotation k, and
    // C_n = nearest(2^24 / K_n), K_n = prod_{k<n} sqrt(1 - 4^-i_k)
    function automatic logic [63:0] cordic_atanh64(input int i);
        case (i)
             1: cordic_atanh64 = 64'h2327D4F55A06152F;
             2: cordic_atanh64 = 64'h1058AEFA811451A7;
             3: cordic_atanh64 = 64'h080AC48E4F577BB5;
             4: cordic_atanh64 = 64'h04015622B4DD6B37;
             5: cordic_atanh64 = 64'h02002AB11235DC49;
             6: cordic_atanh64 = 64'h01000555888AD1CA;
             7: cordic_atanh64 = 64'h008000AAAC4448D7;
             8: cordic_atanh64 = 64'h004000155562222B;
             9: cordic_atanh64 = 64'h00200002AAAB1111;
            10: cordic_atanh64 = 64'h0010000055555889;
            11: cordic_atanh64 = 64'h000800000AAAAAC4;
            12: cordic_atanh64 = 64'h0004000001555556;
            13: cordic_atanh64 = 64'h00020000002AAAAB;
            14: cordic_atanh64 = 64'h0001000000055555;
            15: cordic_atanh64 = 64'h000080000000AAAB;
            16: cordic_atanh64 = 64'h0000400000001555;
            17: cordic_atanh64 = 64'h00002000000002AB;
            18: cordic_atanh64 = 64'h0000100000000055;
            19: cordic_atanh64 = 64'h000008000000000B;
            20: cordic_atanh64 = 64'h0000040000000001;
            21: cordic_atanh64 = 64'h0000020000000000;
            22: cordic_atanh64 = 64'h0000010000000000;
            23: cordic_atanh64 = 64'h0000008000000000;
            24: cordic_atanh64 = 64'h0000004000000000;
            25: cordic_atanh64 = 64'h0000002000000000;
            26: cordic_atanh64 = 64'h0000001000000000;
            27: cordic_atanh64 = 64'h0000000800000000;
            28: cordic_atanh64 = 64'h0000000400000000;
            default: cordic_atanh64 = 64'h0;
        endcase
    endfunction

    function automatic int hyper_shift(input int k);            // 1, 2, 3, 4, 4, 5, .., 13, 13, 14, ..
        hyper_shift = (k < 4) ? k + 1 : (k < 14) ? k : k - 1;
    endfunction

    function automatic logic [24:0] cordic_hgain25(input int n);
        case (n)
             1: cordic_hgain25 = 25'd19372660;
             2: cordic_hgain25 = 25'd20007998;
             3: cordic_hgain25 = 25'd20166166;
             4: cordic_hgain25 = 25'd20205669;
             5: cordic_hgain25 = 25'd20245249;
             6: cordic_hgain25 = 25'd20255142;
             7: cordic_hgain25 = 25'd20257615;
             8: cordic_hgain25 = 25'd20258233;
             9: cordic_hgain25 = 25'd20258387;
            10: cordic_hgain25 = 25'd20258426;
            11: cordic_hgain25 = 25'd20258436;
            12: cordic_hgain25 = 25'd20258438;
            default: cordic_hgain25 = 25'd20258439;             // n = 13 .. 30
        endcase
    endfunction

    // ------------------------------------------------------------------------------------------------ derived sizes
    localparam int G      = $clog2(ITER) + 1;                   // guard bits
    localparam int WX     = DATA_W + 2 + G;                     // x / y: sign, growth (< 4: see the header), guard
    localparam int WZ     = ANGLE_W + G;                        // angle
    localparam int CF     = 24;                                 // fraction bits of the gain constant
    localparam int WC     = CF + ((COORD == 0) ? 1 : 2);        // the gain constant as a signed (positive) operand
    localparam int WP     = WX + WC;                            // gain product
    localparam int SH     = CF + G;                             // fraction bits of the product
    localparam int RW     = WP - SH + 1;                        // rounded product
    localparam int IW     = (ITER > 1) ? $clog2(ITER) : 1;      // iteration index
    localparam int SW     = (COORD == 1) ? $clog2(ITER + 2) : IW;   // shift amount (hyperbolic: up to ITER)
    localparam int LAT_P  = ITER + 6;                           // PIPELINED: register stages from s_fire to the FIFO
    localparam int LAT_I  = ITER + 5;                           // iterative: likewise
    localparam int FIFO_D = (PIPELINED != 0) ? (1 << $clog2(LAT_P + 4))
                                             : (1 << $clog2((LAT_I + 4 + ITER - 1) / ITER + 2));
    localparam int FA_W   = $clog2(FIFO_D);
    localparam int FW     = 2 * DATA_W + ANGLE_W + 4;           // FIFO word: x', y', z', sat x, sat y, mode, last
    localparam logic signed [WC-1:0] CGAIN = (COORD == 0) ? WC'({1'b0, cordic_gain24(ITER)}) :
                                             (COORD == 1) ? WC'({1'b0, cordic_hgain25(ITER)}) : WC'(1) << CF;

    // A_i in WZ-bit binary-angle units: T_i / 2^(64-WZ) rounded half up (equal to the nearest integer to
    // atan(2^-i) 2^WZ / 2 pi for every i < 30 and WZ <= 38)
    function automatic logic [WZ-1:0] atan_c(input int i);
        logic [63:0] t;
        t = cordic_atan64(i);
        atan_c = WZ'(t >> (64 - WZ)) + WZ'(t[63 - WZ]);
    endfunction

    // the shift and the constant of micro-rotation k (hyperbolic: H_i rounded the same way, equal to the nearest
    // integer to atanh(2^-i) 2^(WZ-2) for every i <= 28 and WZ <= 38)
    function automatic logic [SW-1:0] shift_c(input int k);
        shift_c = (COORD == 1) ? SW'(hyper_shift(k)) : SW'(k);
    endfunction

    function automatic logic [WZ-1:0] ang_c(input int k);
        logic [63:0] t;
        if (COORD == 0) begin
            ang_c = atan_c(k);
        end else if (COORD == 1) begin
            t = cordic_atanh64(hyper_shift(k));
            ang_c = WZ'(t >> (64 - WZ)) + WZ'(t[63 - WZ]);
        end else begin
            ang_c = (k <= WZ - 2) ? WZ'(1) << (WZ - 2 - k) : '0;
        end
    endfunction

    // ---------------------------------------------------------------------------------------- static assertions
    // An illegal parameter elaborates a module that does not exist (every tool stops); Verilator also prints why.
    generate
        if (DATA_W < 4 || DATA_W > 32) begin : g_bad_data
`ifdef VERILATOR
            $fatal(1, "vulcan_cordic: DATA_W must be 4..32 (got %0d)", DATA_W);
`endif
            vulcan_cordic_illegal_DATA_W_must_be_4_to_32 u_bad ();
        end
        if (ANGLE_W < 4 || ANGLE_W > 32) begin : g_bad_angle
`ifdef VERILATOR
            $fatal(1, "vulcan_cordic: ANGLE_W must be 4..32 (got %0d)", ANGLE_W);
`endif
            vulcan_cordic_illegal_ANGLE_W_must_be_4_to_32 u_bad ();
        end
        if (ITER < 1 || ITER > 30) begin : g_bad_iter
`ifdef VERILATOR
            $fatal(1, "vulcan_cordic: ITER must be 1..30 (got %0d)", ITER);
`endif
            vulcan_cordic_illegal_ITER_must_be_1_to_30 u_bad ();
        end
        if (COORD < 0 || COORD > 2) begin : g_bad_coord
`ifdef VERILATOR
            $fatal(1, "vulcan_cordic: COORD must be 0, 1 or 2 (got %0d)", COORD);
`endif
            vulcan_cordic_illegal_COORD_must_be_0_to_2 u_bad ();
        end
        if (PIPELINED != 0 && PIPELINED != 1) begin : g_bad_pipe
`ifdef VERILATOR
            $fatal(1, "vulcan_cordic: PIPELINED must be 0 or 1 (got %0d)", PIPELINED);
`endif
            vulcan_cordic_illegal_PIPELINED_must_be_0_or_1 u_bad ();
        end
    endgenerate

    // ------------------------------------------------------------------------------------------ the two steps
    // Pre-rotation of one operation (exact; WX-bit x / y and WZ-bit angle).
    function automatic logic [2*WX+WZ-1:0] prerot(input logic [DATA_W-1:0] xi, input logic [DATA_W-1:0] yi,
                                                  input logic [ANGLE_W-1:0] zi, input logic md);
        logic signed [WX-1:0] x0, y0, xr, yr;
        logic [WZ-1:0]        z0, zr;
        x0 = {{2{xi[DATA_W-1]}}, xi, {G{1'b0}}};
        y0 = {{2{yi[DATA_W-1]}}, yi, {G{1'b0}}};
        z0 = {zi, {G{1'b0}}};
        xr = x0;
        yr = y0;
        zr = z0;
        if (COORD != 0) begin
            if (md && xi[DATA_W-1]) begin                           // vectoring, x < 0: (-x, -y), same ratio
                xr = -x0;
                yr = -y0;
            end
        end else if (!md) begin
            if (zi[ANGLE_W-1:ANGLE_W-2] == 2'b01) begin             // z in [+90, +180) degrees: rotate by +90 first
                xr = -y0;
                yr = x0;
                zr = z0 - {2'b01, {(WZ-2){1'b0}}};
            end else if (zi[ANGLE_W-1:ANGLE_W-2] == 2'b10) begin    // z in [-180, -90): rotate by -90 first
                xr = y0;
                yr = -x0;
                zr = z0 + {2'b01, {(WZ-2){1'b0}}};
            end
        end else if (xi[DATA_W-1]) begin                            // vectoring, x < 0: rotate by 180, z + 180
            xr = -x0;
            yr = -y0;
            zr = {~z0[WZ-1], z0[WZ-2:0]};
        end
        prerot = {xr, yr, zr};
    endfunction

    // One micro-rotation by s A (shift sh): s = +1 when (rotation and Z >= 0) or (vectoring and Y < 0).
    function automatic logic [2*WX+WZ-1:0] step(input logic [WX-1:0] xi, input logic [WX-1:0] yi,
                                                input logic [WZ-1:0] zi, input logic md, input logic [SW-1:0] sh,
                                                input logic [WZ-1:0] at);
        logic                 up;
        logic signed [WX-1:0] xs, ys, xn, yn;
        logic [WZ-1:0]        zn;
        up = md ? yi[WX-1] : ~zi[WZ-1];
        xs = $signed(xi) >>> sh;
        ys = $signed(yi) >>> sh;
        if (COORD == 0)      xn = up ? $signed(xi) - ys : $signed(xi) + ys;
        else if (COORD == 1) xn = up ? $signed(xi) + ys : $signed(xi) - ys;
        else                 xn = xi;
        yn = up ? $signed(yi) + xs : $signed(yi) - xs;
        zn = up ? zi - at : zi + at;
        step = {xn, yn, zn};
    endfunction

    // ------------------------------------------------------------------------------------------ credits
    logic [FA_W:0] credit_q, credit_n;                          // operations accepted and not yet delivered
    logic          s_fire, m_fire, eng_ok_n;
    logic          ready_q;
    assign credit_n = credit_q + (FA_W+1)'(s_fire) - (FA_W+1)'(m_fire);
    assign s_ready  = ready_q;
    assign s_fire   = s_valid & ready_q;

    always_ff @(posedge clk) begin
        if (rst) begin
            credit_q <= '0;
            ready_q  <= 1'b0;
        end else begin
            credit_q <= credit_n;
            ready_q  <= (credit_n < (FA_W+1)'(FIFO_D)) && eng_ok_n;
        end
    end

    // ------------------------------------------------------------------------------------------ the engine
    // t1: the result of the last micro-rotation of an operation (both architectures)
    logic [WX-1:0] t1x, t1y;
    logic [WZ-1:0] t1z;
    logic          t1v, t1m, t1l;

    genvar gi;
    generate
        if (PIPELINED != 0) begin : g_pipe
            // input register, then stage 0 (pre-rotated) and stage i + 1 = after micro-rotation i
            logic [DATA_W-1:0]  in_x, in_y;
            logic [ANGLE_W-1:0] in_z;
            logic               in_m;
            logic [WX-1:0]      px_q [ITER+1];
            logic [WX-1:0]      py_q [ITER+1];
            logic [WZ-1:0]      pz_q [ITER+1];
            logic [ITER+1:0]    pv_q, pm_q, pl_q;               // bit 0: the input register, bit i + 1: stage i

            assign eng_ok_n = 1'b1;
            always_ff @(posedge clk) begin
                in_x <= s_xy[DATA_W-1:0];
                in_y <= s_xy[2*DATA_W-1:DATA_W];
                in_z <= s_z;
                {px_q[0], py_q[0], pz_q[0]} <= prerot(in_x, in_y, in_z, in_m);
                pm_q <= {pm_q[ITER:0], s_mode};
                pl_q <= {pl_q[ITER:0], s_last};
                if (rst) pv_q <= '0;
                else     pv_q <= {pv_q[ITER:0], s_fire};
            end
            assign in_m = pm_q[0];
            for (gi = 0; gi < ITER; gi++) begin : g_stage
                always_ff @(posedge clk)
                    {px_q[gi+1], py_q[gi+1], pz_q[gi+1]} <= step(px_q[gi], py_q[gi], pz_q[gi], pm_q[gi+1],
                                                                 shift_c(gi), ang_c(gi));
            end
            assign t1x = px_q[ITER];
            assign t1y = py_q[ITER];
            assign t1z = pz_q[ITER];
            assign t1v = pv_q[ITER+1];
            assign t1m = pm_q[ITER+1];
            assign t1l = pl_q[ITER+1];
        end else begin : g_iter
            // one micro-rotation stage, reused: an operation is loaded pre-rotated at s_fire and iterated ITER clocks;
            // the clock of its last micro-rotation (into t1) may load the next operation
            logic [WX-1:0] ex_q, ey_q;
            logic [WZ-1:0] ez_q;
            logic          em_q, el_q, busy_q, busy_n;
            logic [IW-1:0] ii_q, ii_n;
            logic          fin;                                 // this clock runs the last micro-rotation
            logic [WZ-1:0] atab [ITER];
            logic [SW-1:0] stab [ITER];
            logic [WX-1:0] t1x_q, t1y_q;
            logic [WZ-1:0] t1z_q;
            logic          t1v_q, t1m_q, t1l_q;
            for (gi = 0; gi < ITER; gi++) begin : g_tab
                assign atab[gi] = ang_c(gi);
                assign stab[gi] = shift_c(gi);
            end
            assign fin    = busy_q && (ii_q == IW'(ITER - 1));
            assign busy_n = s_fire | (busy_q & ~fin);
            assign ii_n   = s_fire ? '0 : (busy_q && !fin) ? ii_q + 1'b1 : ii_q;
            assign eng_ok_n = !busy_n || (ii_n == IW'(ITER - 1));
            always_ff @(posedge clk) begin
                if (s_fire) begin
                    {ex_q, ey_q, ez_q} <= prerot(s_xy[DATA_W-1:0], s_xy[2*DATA_W-1:DATA_W], s_z, s_mode);
                    em_q <= s_mode;
                    el_q <= s_last;
                end else if (busy_q) begin
                    {ex_q, ey_q, ez_q} <= step(ex_q, ey_q, ez_q, em_q, stab[ii_q], atab[ii_q]);
                end
                {t1x_q, t1y_q, t1z_q} <= step(ex_q, ey_q, ez_q, em_q, stab[ii_q], atab[ii_q]);
                t1m_q <= em_q;
                t1l_q <= el_q;
                ii_q  <= ii_n;
                if (rst) begin
                    busy_q <= 1'b0;
                    t1v_q  <= 1'b0;
                end else begin
                    busy_q <= busy_n;
                    t1v_q  <= fin;
                end
            end
            assign t1x = t1x_q;
            assign t1y = t1y_q;
            assign t1z = t1z_q;
            assign t1v = t1v_q;
            assign t1m = t1m_q;
            assign t1l = t1l_q;
        end
    endgenerate

    // ------------------------------------------------------------- gain product, rounding, saturation
    logic signed [WX-1:0] t2x_q, t2y_q;                         // DSP input registers
    logic signed [WP-1:0] t3x_q, t3y_q;                         // DSP output registers
    logic signed [RW-1:0] t4x_q, t4y_q;                         // rounded
    logic [WZ-1:0]        t2z_q, t3z_q;
    logic [ANGLE_W-1:0]   t4z_q, t5z_q;
    logic [DATA_W-1:0]    t5x_q, t5y_q;
    logic                 t5sx_q, t5sy_q;
    logic [3:0]           tv_q, tm_q, tl_q;                     // bit k: stage t(k+2)
    logic signed [RW-2:0] qx, qy;
    logic                 upx, upy, upz;
    logic [ANGLE_W-1:0]   qz;

    assign qx  = t3x_q[WP-1:SH];
    assign qy  = t3y_q[WP-1:SH];
    assign upx = t3x_q[SH-1] & ((|t3x_q[SH-2:0]) | qx[0]);
    assign upy = t3y_q[SH-1] & ((|t3y_q[SH-2:0]) | qy[0]);
    assign qz  = t3z_q[WZ-1:G];
    generate
        if (G > 1) begin : g_zr
            assign upz = t3z_q[G-1] & ((|t3z_q[G-2:0]) | qz[0]);
        end else begin : g_zr1
            assign upz = t3z_q[0] & qz[0];
        end
    endgenerate

    always_ff @(posedge clk) begin
        t2x_q <= $signed(t1x);
        t2y_q <= $signed(t1y);
        t2z_q <= t1z;
        t3x_q <= t2x_q * CGAIN;
        t3y_q <= t2y_q * CGAIN;
        t3z_q <= t2z_q;
        t4x_q <= RW'(qx) + RW'({1'b0, upx});
        t4y_q <= RW'(qy) + RW'({1'b0, upy});
        t4z_q <= qz + ANGLE_W'(upz);                            // modulo a turn
        // saturation: the rounded value fits DATA_W bits iff its bits RW-1 .. DATA_W-1 are all equal
        if (&t4x_q[RW-1:DATA_W-1] || ~|t4x_q[RW-1:DATA_W-1]) begin
            t5x_q  <= t4x_q[DATA_W-1:0];
            t5sx_q <= 1'b0;
        end else begin
            t5x_q  <= t4x_q[RW-1] ? {1'b1, {(DATA_W-1){1'b0}}} : {1'b0, {(DATA_W-1){1'b1}}};
            t5sx_q <= 1'b1;
        end
        if (&t4y_q[RW-1:DATA_W-1] || ~|t4y_q[RW-1:DATA_W-1]) begin
            t5y_q  <= t4y_q[DATA_W-1:0];
            t5sy_q <= 1'b0;
        end else begin
            t5y_q  <= t4y_q[RW-1] ? {1'b1, {(DATA_W-1){1'b0}}} : {1'b0, {(DATA_W-1){1'b1}}};
            t5sy_q <= 1'b1;
        end
        t5z_q <= t4z_q;
        tm_q  <= {tm_q[2:0], t1m};
        tl_q  <= {tl_q[2:0], t1l};
        if (rst) tv_q <= '0;
        else     tv_q <= {tv_q[2:0], t1v};
    end

    // ------------------------------------------------------------------------------------------ output FIFO
    logic [FW-1:0] fifo_wdata;
    assign fifo_wdata = {tl_q[3], tm_q[3], t5sy_q, t5sx_q, t5z_q, t5y_q, t5x_q};

    (* ramstyle = "MLAB, no_rw_check" *) logic [FW-1:0] mem [FIFO_D];
    logic [FA_W-1:0] wp_q, rp_q;
    logic [FA_W:0]   cnt_q;
    logic            ov_q;                                      // output register holds an operation
    logic [FW-1:0]   ob_q;
    logic            pop;

    assign pop    = (cnt_q != '0) && (!ov_q || m_ready);
    assign m_fire = ov_q && m_ready;

    always_ff @(posedge clk) begin
        if (tv_q[3]) mem[wp_q] <= fifo_wdata;
        if (pop) ob_q <= mem[rp_q];
    end

    always_ff @(posedge clk) begin
        if (rst) begin
            wp_q  <= '0;
            rp_q  <= '0;
            cnt_q <= '0;
            ov_q  <= 1'b0;
        end else begin
            if (tv_q[3]) wp_q <= wp_q + 1'b1;
            if (pop) rp_q <= rp_q + 1'b1;
            cnt_q <= cnt_q + (FA_W+1)'(tv_q[3]) - (FA_W+1)'(pop);
            if (pop) ov_q <= 1'b1;
            else if (m_ready) ov_q <= 1'b0;
        end
    end

    assign m_valid = ov_q;
    assign m_xy    = {ob_q[2*DATA_W-1:DATA_W], ob_q[DATA_W-1:0]};
    assign m_z     = ob_q[2*DATA_W +: ANGLE_W];
    assign m_sat   = {ob_q[2*DATA_W+ANGLE_W+1], ob_q[2*DATA_W+ANGLE_W]};
    assign m_mode  = ob_q[FW-2];
    assign m_last  = ob_q[FW-1];
endmodule
