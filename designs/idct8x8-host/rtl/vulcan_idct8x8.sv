// vulcan_idct8x8: two-dimensional 8 x 8 inverse DCT meeting the accuracy of IEEE 1180-1990 (the IDCT of JPEG, MPEG-1/2,
// H.261 / H.263; ISO/IEC 23002-1), 12-bit coefficients in, 9-bit samples out, a row per clock.
//
// f(y, x) = 1/4 sum_v sum_u c(v) c(u) F(v, u) cos((2 x + 1) u pi / 16) cos((2 y + 1) v pi / 16), c(0) = 1 / sqrt 2,
// c(k > 0) = 1, in fixed point: a pass over each row (cosines A = round(2^16 c cos / 2), the sums rounded to 5
// fractional bits), then over each column (rounded to an integer), clipped to -256 .. 255, or with LEVEL_SHIFT 1 offset
// by 128 and clipped to 0 .. 255 (JPEG's 8-bit samples). Every output is within 1 of the exact transform rounded and
// clipped, for any input: before the last rounding the value differs from the exact one by at most
// 2048 sum_v,u |A[y][v] A[x][u] 2^-32 - C[y][v] C[x][u]| + 2^-6 sum_v |A[y][v]| 2^-16 <= 0.275 + 0.042, under 1, so
// the two roundings differ by 1 at most.
// Input: one row v of the block per beat on s_valid / s_ready, s_data = F(v, 0 .. 7) (u = 0 in bits [11:0]), rows
// 0 .. 7 in order, 8 beats a block. Output: one row y per beat, m_data = f(y, 0 .. 7) (x = 0 in the low bits), rows
// 0 .. 7, m_last on row 7.
// Timing: a row per clock in and out; a block's first row is out 21 clocks after its last row went in. Credits in
// front of a 64-row output FIFO keep the passes free of back-pressure. Synchronous active-high rst (a block partly in
// is dropped).
`timescale 1ns/1ps
module vulcan_idct8x8 #(
    parameter bit LEVEL_SHIFT = 1'b0                   // 1: samples + 128, clipped to 0 .. 255 (8 bits)
) (
    input  logic          clk,
    input  logic          rst,
    input  logic          s_valid,
    output logic          s_ready,
    input  logic [95:0]   s_data,
    output logic          m_valid,
    input  logic          m_ready,
    output logic [(LEVEL_SHIFT ? 64 : 72)-1:0] m_data,   // 8 samples of 8 (LEVEL_SHIFT) or 9 bits
    output logic          m_last
);
    localparam int OW   = LEVEL_SHIFT ? 8 : 9;          // sample bits
    localparam int GW   = 19;                           // row pass outputs: |G| <= 2048 * 2.92 * 2^5 < 2^18
    localparam int FW   = 16;                           // column pass outputs before the clip: |f| < 2^15
    localparam int FD   = 64;                           // output FIFO rows
    localparam int FA_W = 6;

    logic s_fire, m_fire;
    assign s_fire = s_valid && s_ready;
    assign m_fire = m_valid && m_ready;

    // ---- row pass: a row in, its 8 outputs three clocks later
    logic [8*GW-1:0] g;
    logic [2:0]      gv;                                // valid along the pass
    logic [2:0]      in_row;                            // the row the next beat carries
    logic [2:0]      gr [3];
    vulcan_idct8x8_pass #(.IW(12), .SH(11), .OW(GW)) u_rows (.clk(clk), .x(s_data), .y(g));

    always_ff @(posedge clk) begin
        gv    <= rst ? 3'b000 : {gv[1:0], s_fire};
        gr[0] <= in_row;
        gr[1] <= gr[0];
        gr[2] <= gr[1];
        if (rst) in_row <= '0;
        else if (s_fire) in_row <= in_row + 1'b1;
    end

    // ---- transpose: two banks of 8 x 8; a bank full of rows is read a column per clock
    logic [GW-1:0] t [2][8][8];                         // bank, v, x
    logic          tw, trd, tbusy;                      // bank written, bank read, reading
    logic [2:0]    tx;                                  // column read
    logic [8*GW-1:0] col;
    always_ff @(posedge clk) begin
        if (gv[2]) begin
            for (int x = 0; x < 8; x++) t[tw][gr[2]][x] <= g[GW * x +: GW];
        end
        if (rst) begin
            tw    <= 1'b0;
            tbusy <= 1'b0;
            tx    <= '0;
        end else begin
            if (gv[2] && gr[2] == 3'd7) begin
                tw    <= !tw;
                trd   <= tw;
                tbusy <= 1'b1;
                tx    <= '0;
            end else if (tbusy) begin
                tx <= tx + 1'b1;
                if (tx == 3'd7) tbusy <= 1'b0;
            end
        end
    end
    always_comb begin
        for (int v = 0; v < 8; v++) col[GW * v +: GW] = t[trd][v][tx];
    end

    // ---- column pass, the clip
    logic [8*FW-1:0] f;
    logic [2:0]      fv;
    logic [2:0]      fx [3];
    vulcan_idct8x8_pass #(.IW(GW), .SH(21), .OW(FW)) u_cols (.clk(clk), .x(col), .y(f));
    always_ff @(posedge clk) begin
        fv    <= rst ? 3'b000 : {fv[1:0], tbusy};
        fx[0] <= tx;
        fx[1] <= fx[0];
        fx[2] <= fx[1];
    end

    function automatic logic [OW-1:0] clip(input logic signed [FW-1:0] v);
        logic signed [FW:0] s;
        s = LEVEL_SHIFT ? (FW+1)'(v) + (FW+1)'(128) : (FW+1)'(v);
        if (LEVEL_SHIFT) clip = s < 0 ? '0 : s > 255 ? OW'(255) : OW'(s);
        else             clip = s < -256 ? OW'(-256) : s > 255 ? OW'(255) : OW'(s);
    endfunction

    // ---- output transpose: two banks; a bank full of columns goes out a row per clock
    logic [OW-1:0] o [2][8][8];                         // bank, y, x
    logic          ow_b, ord_b, obusy;
    logic [2:0]    oy;
    always_ff @(posedge clk) begin
        if (fv[2]) begin
            for (int y = 0; y < 8; y++) o[ow_b][y][fx[2]] <= clip($signed(f[FW * y +: FW]));
        end
        if (rst) begin
            ow_b  <= 1'b0;
            obusy <= 1'b0;
            oy    <= '0;
        end else begin
            if (fv[2] && fx[2] == 3'd7) begin
                ow_b  <= !ow_b;
                ord_b <= ow_b;
                obusy <= 1'b1;
                oy    <= '0;
            end else if (obusy) begin
                oy <= oy + 1'b1;
                if (oy == 3'd7) obusy <= 1'b0;
            end
        end
    end
    logic [8*OW:0] orow;                                // {last, row}
    always_comb begin
        orow[8*OW] = oy == 3'd7;
        for (int x = 0; x < 8; x++) orow[OW * x +: OW] = o[ord_b][oy][x];
    end

    // ---- credits: rows taken and not yet sent never exceed the FIFO
    logic [FA_W:0] credit_q, credit_n;
    logic          ready_q;
    assign credit_n = credit_q + (FA_W+1)'(s_fire) - (FA_W+1)'(m_fire);
    assign s_ready  = ready_q;
    always_ff @(posedge clk) begin
        if (rst) begin
            credit_q <= '0;
            ready_q  <= 1'b0;
        end else begin
            credit_q <= credit_n;
            ready_q  <= credit_n < (FA_W+1)'(FD);
        end
    end

    (* ramstyle = "MLAB, no_rw_check" *) logic [8*OW:0] mem [FD];
    logic [FA_W-1:0] wp_q, rp_q;
    logic [FA_W:0]   cnt_q;
    logic            ov_q, pop;
    logic [8*OW:0]   ob_q;
    assign pop = (cnt_q != '0) && (!ov_q || m_ready);
    always_ff @(posedge clk) begin
        if (obusy) mem[wp_q] <= orow;
        if (pop) ob_q <= mem[rp_q];
    end
    always_ff @(posedge clk) begin
        if (rst) begin
            wp_q  <= '0;
            rp_q  <= '0;
            cnt_q <= '0;
            ov_q  <= 1'b0;
        end else begin
            if (obusy) wp_q <= wp_q + 1'b1;
            if (pop) rp_q <= rp_q + 1'b1;
            cnt_q <= cnt_q + (FA_W+1)'(obusy) - (FA_W+1)'(pop);
            if (pop) ov_q <= 1'b1;
            else if (m_ready) ov_q <= 1'b0;
        end
    end
    assign m_valid = ov_q;
    assign {m_last, m_data} = ob_q;
endmodule
