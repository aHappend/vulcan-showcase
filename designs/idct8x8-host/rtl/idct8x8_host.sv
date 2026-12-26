// idct8x8_host: an 8 x 8 inverse DCT (IEEE 1180-1990 accuracy) on the softreg shell's register bus.
// spec/architecture.md: register map (section 2), fixed point (3, the IP library's vulcan_idct8x8, LEVEL_SHIFT 0),
// start and completion (4), the bus rules R-1 .. R-7 (5). notes/design.md gives the cycle counts:
//   start at edge s -> completion at edge c = s + 32 (constant);
//   a held RES read is answered at edge a = c* + 2 (constant).
`timescale 1ns/1ps
module idct8x8_host (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [63:0] reg_wdata,      // bits [16 s + 15 : 16 s + 12] of each slot are ignored (spec 2)
    /* verilator lint_on UNUSEDSIGNAL */
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [63:0] ID_VALUE = 64'h4944_4354_3838_0001;

    // ---------------------------------------------------------------- the write side
    logic [15:0][3:0][11:0] coef_q;     // COEF0..15: slot s of register i is coefficient 4 i + s (12 bits)
    logic [3:0][11:0]       wcoef;      // reg_wdata's four slots, the low 12 bits of each
    always_comb begin
        for (int s = 0; s < 4; s++) wcoef[s] = reg_wdata[16 * s +: 12];
    end

    logic       wr15, start, ignored;
    logic [2:0] cd_q;                   // edges left before a start is accepted again (R-5)
    assign wr15    = rst_n && reg_write && reg_addr == 18'd15;
    assign start   = wr15 && cd_q == 3'd0;
    assign ignored = wr15 && cd_q != 3'd0;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            coef_q <= '0;
            cd_q   <= '0;
        end else begin
            if (reg_write) begin
                for (int i = 0; i < 16; i++) begin
                    if (reg_addr == 18'(i)) coef_q[i] <= wcoef;
                end
            end
            if (start)              cd_q <= 3'd7;
            else if (cd_q != 3'd0)  cd_q <= cd_q - 3'd1;
        end
    end

    // ---------------------------------------------------------------- issue: the block's snapshot, a row a clock
    // Row v of the block is {COEF[2 v + 1], COEF[2 v]}: bits [12 u +: 12] = F[v][u]. COEF15 is the value written now.
    logic [15:0][3:0][11:0] coef_now;
    always_comb begin
        coef_now     = coef_q;
        coef_now[15] = wcoef;
    end

    logic [7:0][95:0] snap_q;           // rows not yet sent, the next in snap_q[0]
    logic [3:0]       left_q;           // rows not yet sent
    logic             s_valid, s_ready, s_fire;
    assign s_valid = left_q != 4'd0;
    assign s_fire  = s_valid && s_ready;

    always_ff @(posedge clk) begin
        if (start) begin
            for (int v = 0; v < 8; v++) snap_q[v] <= {coef_now[2 * v + 1], coef_now[2 * v]};
        end else if (s_fire) begin
            snap_q <= {96'd0, snap_q[7:1]};
        end
        if (!rst_n)      left_q <= '0;
        else if (start)  left_q <= 4'd8;
        else if (s_fire) left_q <= left_q - 4'd1;
    end

    // ---------------------------------------------------------------- the transform (IP library, unchanged)
    logic        m_valid, m_last;
    logic [71:0] m_data;                // f[y][x] in bits [9 x +: 9]
    vulcan_idct8x8 #(.LEVEL_SHIFT(1'b0)) u_idct (
        .clk     (clk),
        .rst     (!rst_n),
        .s_valid (s_valid),
        .s_ready (s_ready),
        .s_data  (snap_q[0]),
        .m_valid (m_valid),
        .m_ready (1'b1),
        .m_data  (m_data),
        .m_last  (m_last)
    );

    // ---------------------------------------------------------------- completion: RES all at once on row 7
    logic [6:0][71:0]       rows_q;     // rows 0..6 of the block coming out (rows_q[6] the newest)
    logic [15:0][3:0][8:0]  res_q;      // RES0..15: slot s of register j is f[k], k = 4 j + s
    logic                   complete;
    logic [7:0]             inflight_q; // blocks started and not completed (spec 4); at most 4
    logic [63:0]            block_cnt_q, start_cnt_q, ign_cnt_q;
    assign complete = m_valid && m_last;

    always_ff @(posedge clk) begin
        if (m_valid) rows_q <= {m_data, rows_q[6:1]};
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            res_q       <= '0;
            inflight_q  <= '0;
            block_cnt_q <= '0;
            start_cnt_q <= '0;
            ign_cnt_q   <= '0;
        end else begin
            if (complete) res_q <= {m_data, rows_q};
            inflight_q  <= inflight_q + 8'(start) - 8'(complete);
            block_cnt_q <= block_cnt_q + 64'(complete);
            start_cnt_q <= start_cnt_q + 64'(start);
            ign_cnt_q   <= ign_cnt_q + 64'(ignored);
        end
    end

    // ---------------------------------------------------------------- the read side (R-2, R-3, R-4, R-6, R-7)
    logic        pend_q;                // a RES read held (R-4); reads while it is set are ignored (R-6)
    logic [3:0]  pend_idx_q;
    logic        rvalid_q;
    logic [63:0] rdata_q;
    logic        rd_acc, rd_res;
    logic [17:0] sel_addr;
    logic [63:0] rd_word;

    assign rd_acc   = rst_n && reg_read && !reg_write && !pend_q;
    assign rd_res   = reg_addr[17:4] == 14'd1;                       // 16..31
    assign sel_addr = pend_q ? {14'd1, pend_idx_q} : reg_addr;

    always_comb begin
        rd_word = '0;
        if (sel_addr[17:4] == 14'd0) begin
            for (int s = 0; s < 4; s++)
                rd_word[16 * s +: 16] = 16'($signed(coef_q[sel_addr[3:0]][s]));
        end else if (sel_addr[17:4] == 14'd1) begin
            for (int s = 0; s < 4; s++)
                rd_word[16 * s +: 16] = 16'($signed(res_q[sel_addr[3:0]][s]));
        end else begin
            case (sel_addr)
                18'd32:  rd_word = block_cnt_q;
                18'd33:  rd_word = start_cnt_q;
                18'd34:  rd_word = ign_cnt_q;
                18'd35:  rd_word = {55'd0, inflight_q != 8'd0, inflight_q};
                18'd36:  rd_word = ID_VALUE;
                default: rd_word = '0;
            endcase
        end
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            rvalid_q   <= 1'b0;
            pend_q     <= 1'b0;
            pend_idx_q <= '0;
        end else begin
            rvalid_q <= 1'b0;
            if (pend_q) begin
                // inflight_q is the count after the previous edge c*: zero means c* has come
                if (inflight_q == 8'd0) begin
                    rvalid_q <= 1'b1;
                    pend_q   <= 1'b0;
                end
            end else if (rd_acc) begin
                if (rd_res && inflight_q != 8'd0) begin
                    pend_q     <= 1'b1;
                    pend_idx_q <= reg_addr[3:0];
                end else begin
                    rvalid_q <= 1'b1;
                end
            end
        end
    end

    always_ff @(posedge clk) begin
        rdata_q <= rd_word;
    end

    assign reg_rdata  = rdata_q;
    assign reg_rvalid = rvalid_q && rst_n;          // R-7: never valid in a cycle the reset is sampled
endmodule
