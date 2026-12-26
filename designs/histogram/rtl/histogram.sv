// histogram: 256-bin byte histogram on the softreg shell (spec/architecture.md).
//
// Top `histogram` holds only the parameter guard (COUNT_W must be 8..32) and the core.
// Every width that concerns a bin (its width, its saturation value, the max comparison,
// the read-out width) is derived from COUNT_W (rule R-1). No input buffer (R-2): every
// sampled SAMPLE write reaches the bins exactly 3 edges later.
//
// Edge numbering (edge w: the edge a write is sampled on, edge r: the edge a read is):
//   write : s0 after w (capture) -> s1 after w+1 (nibble one-hot) -> s2 after w+2
//           (per-bin increment 0..8) -> bins and TOTAL after w+3 -> max tree root after w+11
//   STAT_* registers after w+1 (from s0)
//   read  : rd_v[0] after r ... rd_v[23] after r+23 (= reg_rvalid high in the cycle
//           sampled at edge r+24); the state is sampled at edge r+21 (state after edge r+20),
//           which holds every write of edges <= r+9 (max), <= r+17 (bins, TOTAL),
//           <= r+19 (STAT_*), and none of edge >= r+24 (R-5, R-7).

module histogram #(
    parameter int COUNT_W = 32
) (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    generate
        if (COUNT_W < 8 || COUNT_W > 32) begin : g_bad_count_w
            histogram_illegal_COUNT_W_must_be_8_to_32 u_bad ();
        end else begin : g_core
            histogram_core #(.COUNT_W(COUNT_W)) u_core (
                .clk        (clk),
                .rst_n      (rst_n),
                .reg_read   (reg_read),
                .reg_write  (reg_write),
                .reg_addr   (reg_addr),
                .reg_wdata  (reg_wdata),
                .reg_rdata  (reg_rdata),
                .reg_rvalid (reg_rvalid)
            );
        end
    endgenerate
endmodule

module histogram_core #(
    parameter int COUNT_W = 32
) (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam int W = COUNT_W;

    // register indexes (spec section 3), full 18-bit decode
    localparam logic [17:0] A_ID      = 18'h00000;
    localparam logic [17:0] A_SAMPLE  = 18'h00001;
    localparam logic [17:0] A_CLEAR   = 18'h00002;
    localparam logic [17:0] A_TOTAL   = 18'h00003;
    localparam logic [17:0] A_MAX     = 18'h00004;
    localparam logic [17:0] A_SWRITES = 18'h00005;
    localparam logic [17:0] A_SCLEARS = 18'h00006;
    localparam logic [17:0] A_SLAST   = 18'h00007;
    localparam logic [9:0]  A_BIN_HI  = 10'h001;   // 0x00100 + i: reg_addr[17:8] == 1

    localparam logic [15:0] CW16   = 16'(COUNT_W);
    localparam logic [63:0] ID_VAL = {32'h4849_5354, 16'h0001, CW16};

    // read-select codes
    localparam logic [2:0] S_ZERO = 3'd0, S_ID = 3'd1, S_TOTAL = 3'd2, S_MAX = 3'd3,
                           S_SW = 3'd4, S_SC = 3'd5, S_SL = 3'd6;

    localparam int RL     = 24;   // READ_LATENCY (R-6)
    localparam int T_SAMP = 20;   // the read-info stage whose next edge samples the state
    localparam int NCB    = 16;   // clear copies for the bins (one per 16 bins)
    localparam int NCS    = 4;    // clear copies for the increment stage (one per 64 bins)

    // ------------------------------------------------------------------ write capture (s0)
    logic        s0_smp;            // a SAMPLE write sampled at the last edge
    logic        s0_clr;            // a CLEAR write sampled at the last edge (STAT_CLEARS)
    logic [63:0] s0_data;
    // clear copies: a CLEAR sampled at the last edge, or reset (reset acts as a CLEAR)
    (* dont_merge *) logic [NCB-1:0] clr_b;
    (* dont_merge *) logic [NCS-1:0] clr_s;
    (* dont_merge *) logic           clr_t;

    wire wr_ok    = rst_n & reg_write;
    wire is_smp   = wr_ok & (reg_addr == A_SAMPLE);
    wire is_clr   = wr_ok & (reg_addr == A_CLEAR);
    wire clr_next = ~rst_n | is_clr;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s0_smp <= 1'b0;
            s0_clr <= 1'b0;
        end else begin
            s0_smp <= is_smp;
            s0_clr <= is_clr;
        end
        s0_data <= reg_wdata;
        clr_b   <= {NCB{clr_next}};
        clr_s   <= {NCS{clr_next}};
        clr_t   <= clr_next;
    end

    // ------------------------------------------------------------------ status registers
    logic [63:0] stat_writes, stat_clears, stat_last;
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            stat_writes <= '0;
            stat_clears <= '0;
            stat_last   <= '0;
        end else begin
            if (s0_smp) begin
                stat_writes <= stat_writes + 64'd1;
                stat_last   <= s0_data;
            end
            if (s0_clr) stat_clears <= stat_clears + 64'd1;
        end
    end

    // ------------------------------------------------------------------ s1: nibble one-hot
    // hi[j][h] = (byte j)[7:4] == h, lo[j][l] = (byte j)[3:0] == l, all 0 when no sample.
    logic [7:0][15:0] s1_hi, s1_lo;
    logic             s1_v;
    always_ff @(posedge clk) begin
        for (int j = 0; j < 8; j++) begin
            for (int h = 0; h < 16; h++) begin
                s1_hi[j][h] <= s0_smp & (s0_data[8*j+4 +: 4] == 4'(h));
                s1_lo[j][h] <= s0_smp & (s0_data[8*j   +: 4] == 4'(h));
            end
        end
        s1_v <= rst_n & s0_smp;
    end

    // ------------------------------------------------------------------ s2: per-bin increment
    logic [255:0][3:0] s2_inc;
    logic              s2_v;
    always_ff @(posedge clk) begin
        s2_v <= rst_n & s1_v & ~clr_t;
    end

    genvar gi;
    generate
        for (gi = 0; gi < 256; gi++) begin : g_inc
            logic [3:0] cnt;
            always_comb begin
                cnt = 4'd0;
                for (int j = 0; j < 8; j++)
                    cnt = cnt + {3'd0, s1_hi[j][gi / 16] & s1_lo[j][gi % 16]};
            end
            always_ff @(posedge clk) begin
                if (clr_s[gi / 64]) s2_inc[gi] <= 4'd0;
                else                s2_inc[gi] <= cnt;
            end
        end
    endgenerate

    // ------------------------------------------------------------------ bins (saturating)
    localparam logic [W-1:0] SAT_MAX = {W{1'b1}};
    wire [255:0][W-1:0] bin_w;

    generate
        for (gi = 0; gi < 256; gi++) begin : g_bin
            logic [W-1:0] q;
            logic [W:0]   sum;
            assign sum = {1'b0, q} + {{(W - 3){1'b0}}, s2_inc[gi]};
            always_ff @(posedge clk) begin
                if (clr_b[gi / 16]) q <= '0;
                else if (sum[W])    q <= SAT_MAX;
                else                q <= sum[W-1:0];
            end
            assign bin_w[gi] = q;
        end
    endgenerate

    // ------------------------------------------------------------------ TOTAL
    logic [63:0] total;
    always_ff @(posedge clk) begin
        if (clr_t)     total <= '0;
        else if (s2_v) total <= total + 64'd8;
    end

    // ------------------------------------------------------------------ max tree
    // Heap layout: node n (1..255) has children 2n (smaller bin numbers) and 2n+1; leaves
    // 256..511 are bins 0..255. A node takes its right child only if it is strictly greater,
    // so ties go to the smaller bin number; all zeros give bin 0. One level per edge:
    // the root holds the bins of 8 edges earlier.
    wire [511:1][W-1:0] tv;
    wire [511:1][7:0]   ti;

    generate
        for (gi = 0; gi < 256; gi++) begin : g_leaf
            assign tv[256 + gi] = bin_w[gi];
            assign ti[256 + gi] = 8'(gi);
        end
        for (gi = 1; gi < 256; gi++) begin : g_node
            logic [W-1:0] v_q;
            logic [7:0]   i_q;
            wire          take_r = tv[2*gi + 1] > tv[2*gi];
            always_ff @(posedge clk) begin
                v_q <= take_r ? tv[2*gi + 1] : tv[2*gi];
                i_q <= take_r ? ti[2*gi + 1] : ti[2*gi];
            end
            assign tv[gi] = v_q;
            assign ti[gi] = i_q;
        end
    endgenerate

    wire [7:0] max_bin = ti[1];

    // ------------------------------------------------------------------ read pipeline
    // rd_v[t] is set after edge r+t for a read sampled at edge r; any reset edge drops it.
    logic [RL-1:0] rd_v;
    logic [17:0]   rd_a0;
    // read info: {is_bin, sel[2:0], idx[7:0]}, stages 1..T_SAMP
    logic [T_SAMP:1][11:0] rinfo;

    always_ff @(posedge clk) begin
        if (!rst_n) rd_v <= '0;
        else        rd_v <= {rd_v[RL-2:0], reg_read};
    end

    logic       dec_isbin;
    logic [2:0] dec_sel;
    always_comb begin
        dec_isbin = (rd_a0[17:8] == A_BIN_HI);
        unique case (rd_a0)
            A_ID:      dec_sel = S_ID;
            A_TOTAL:   dec_sel = S_TOTAL;
            A_MAX:     dec_sel = S_MAX;
            A_SWRITES: dec_sel = S_SW;
            A_SCLEARS: dec_sel = S_SC;
            A_SLAST:   dec_sel = S_SL;
            default:   dec_sel = S_ZERO;
        endcase
    end

    always_ff @(posedge clk) begin
        rd_a0    <= reg_addr;
        rinfo[1] <= {dec_isbin, dec_sel, rd_a0[7:0]};
        for (int t = 2; t <= T_SAMP; t++) rinfo[t] <= rinfo[t-1];
    end

    wire        r_isbin = rinfo[T_SAMP][11];
    wire [2:0]  r_sel   = rinfo[T_SAMP][10:8];
    wire [7:0]  r_idx   = rinfo[T_SAMP][7:0];

    // stage T_SAMP+1 (edge r+21): sample the state. 16 groups of 16 bins.
    logic [15:0][W-1:0] g_val;
    logic [63:0]        nb_21;
    logic               isbin_21;
    logic [3:0]         ghi_21;
    // the low index nibble, one copy per group (fanout)
    (* dont_merge *) logic [15:0][3:0] lo_rep;
    always_ff @(posedge clk) begin
        for (int g = 0; g < 16; g++) lo_rep[g] <= rinfo[T_SAMP-1][3:0];
    end

    generate
        for (gi = 0; gi < 16; gi++) begin : g_rmux
            // a constant slice of 16 bins, indexed by a 4-bit index (exactly its 16 elements)
            wire [15:0][W-1:0] grp = bin_w[16*gi +: 16];
            always_ff @(posedge clk) g_val[gi] <= grp[lo_rep[gi]];
        end
    endgenerate

    always_ff @(posedge clk) begin
        isbin_21 <= r_isbin;
        ghi_21   <= r_idx[7:4];
        unique case (r_sel)
            S_ID:    nb_21 <= ID_VAL;
            S_TOTAL: nb_21 <= total;
            S_MAX:   nb_21 <= {56'd0, max_bin};
            S_SW:    nb_21 <= stat_writes;
            S_SC:    nb_21 <= stat_clears;
            S_SL:    nb_21 <= stat_last;
            default: nb_21 <= 64'd0;
        endcase
    end

    // stage 22: pick the group
    logic [W-1:0] bin_22;
    logic [63:0]  nb_22;
    logic         isbin_22;
    always_ff @(posedge clk) begin
        bin_22   <= g_val[ghi_21];
        nb_22    <= nb_21;
        isbin_22 <= isbin_21;
    end

    // stage 23: the answer
    logic [63:0] rdata_q;
    always_ff @(posedge clk) begin
        if (isbin_22) rdata_q <= {{(64 - W){1'b0}}, bin_22};
        else          rdata_q <= nb_22;
    end

    assign reg_rdata  = rdata_q;
    assign reg_rvalid = rd_v[RL-1] & rst_n;   // R-10: masked by rst_n combinationally

endmodule
