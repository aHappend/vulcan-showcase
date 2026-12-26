// murmur3: MurmurHash3_x86_32 unit on the LongsPeak softreg shell (spec/architecture.md).
//
// Register bus: fixed read latency 1 (reg_rvalid one cycle after reg_read, value as of the cycle the read was
// issued). Registers (index): 0 ID, 1 CONTROL, 2 STATUS, 3 SEED, 4 LEN, 5 HASH, 6 COUNT, 7 REJ_COUNT,
// 8 IGN_COUNT, 9 CYCLES, 0x200+k DATA[k] (k = 0..511). Full 18-bit decode.
//
// Datapath, one 32-bit block per cycle (see notes/design.md):
//   issue (block j: RAM address j/2) -> S1 RAM data -> S2 half select + tail mask -> S3/S4 k*c1 (two stages)
//   -> S5/S6 rotl15, *c2 (two stages) -> S7 h update -> fmix32 (6 stages) -> done.
//   CYCLES = 12 + ceil(LEN/4) for LEN > 0, 6 for LEN = 0.
module murmur3 (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    // ------------------------------------------------------------------ constants
    localparam logic [63:0] ID_VALUE = 64'h0000_0000_4D4D_4833;  // "MMH3"
    localparam logic [63:0] MAX_LEN  = 64'd4096;

    localparam logic [17:0] A_ID      = 18'h000;
    localparam logic [17:0] A_CONTROL = 18'h001;
    localparam logic [17:0] A_STATUS  = 18'h002;
    localparam logic [17:0] A_SEED    = 18'h003;
    localparam logic [17:0] A_LEN     = 18'h004;
    localparam logic [17:0] A_HASH    = 18'h005;
    localparam logic [17:0] A_COUNT   = 18'h006;
    localparam logic [17:0] A_REJ     = 18'h007;
    localparam logic [17:0] A_IGN     = 18'h008;
    localparam logic [17:0] A_CYCLES  = 18'h009;

    // c * x mod 2^32 = x * c[15:0] + ((x[15:0] * c[31:16]) mod 2^16) << 16
    localparam logic [31:0] C1_LO = 32'h0000_2d51;  // c1 = 0xcc9e2d51
    localparam logic [15:0] C1_HI = 16'hcc9e;
    localparam logic [31:0] C2_LO = 32'h0000_3593;  // c2 = 0x1b873593
    localparam logic [15:0] C2_HI = 16'h1b87;
    localparam logic [31:0] F1_LO = 32'h0000_ca6b;  // fmix 0x85ebca6b
    localparam logic [15:0] F1_HI = 16'h85eb;
    localparam logic [31:0] F2_LO = 32'h0000_ae35;  // fmix 0xc2b2ae35
    localparam logic [15:0] F2_HI = 16'hc2b2;
    localparam logic [31:0] H_ADD = 32'he654_6b64;

    // ------------------------------------------------------------------ control / status registers
    logic        busy_q, done_q, err_q;
    logic [31:0] seed_q;
    logic [63:0] len_q;
    logic [31:0] hash_q;
    logic [63:0] count_q, rej_q, ign_q;
    logic [15:0] cyc_q;      // running cycle count of the current segment
    logic [15:0] cycles_q;   // CYCLES register

    logic        fin;        // completion edge (from the fmix pipeline)
    logic [31:0] fin_hash;

    wire wr_ctrl   = reg_write && (reg_addr == A_CONTROL);
    wire start_req = wr_ctrl && reg_wdata[0];
    wire len_over  = (len_q > MAX_LEN);
    wire accept    = start_req && !busy_q && !len_over;
    wire wr_data   = reg_write && !busy_q && (reg_addr[17:9] == 9'h001);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            busy_q   <= 1'b0;
            done_q   <= 1'b0;
            err_q    <= 1'b0;
            seed_q   <= 32'h0;
            len_q    <= 64'h0;
            hash_q   <= 32'h0;
            count_q  <= 64'h0;
            rej_q    <= 64'h0;
            ign_q    <= 64'h0;
            cyc_q    <= 16'h0;
            cycles_q <= 16'h0;
        end else begin
            // SEED / LEN: dropped while busy
            if (reg_write && !busy_q && (reg_addr == A_SEED)) seed_q <= reg_wdata[31:0];
            if (reg_write && !busy_q && (reg_addr == A_LEN))  len_q  <= reg_wdata;

            // CONTROL: CLR_ERR first, then START
            if (wr_ctrl && reg_wdata[1]) err_q <= 1'b0;
            if (start_req) begin
                if (busy_q) begin
                    ign_q <= ign_q + 64'd1;              // busy start: ignored, counted only
                end else if (len_over) begin
                    err_q <= 1'b1;                       // rejected (after any CLR_ERR of the same write)
                    rej_q <= rej_q + 64'd1;
                end
            end

            if (accept) begin
                busy_q <= 1'b1;
                done_q <= 1'b0;
                cyc_q  <= 16'd1;
            end else if (busy_q) begin
                cyc_q  <= cyc_q + 16'd1;
            end

            if (fin) begin                               // only while busy, never on an accept edge
                busy_q   <= 1'b0;
                done_q   <= 1'b1;
                hash_q   <= fin_hash;
                count_q  <= count_q + 64'd1;
                cycles_q <= cyc_q;
            end
        end
    end

    // ------------------------------------------------------------------ register read (latency 1)
    logic [63:0] rd_mux;
    always_comb begin
        rd_mux = 64'h0;
        case (reg_addr)
            A_ID:     rd_mux = ID_VALUE;
            A_STATUS: rd_mux = {61'h0, err_q, done_q, busy_q};
            A_SEED:   rd_mux = {32'h0, seed_q};
            A_LEN:    rd_mux = len_q;
            A_HASH:   rd_mux = {32'h0, hash_q};
            A_COUNT:  rd_mux = count_q;
            A_REJ:    rd_mux = rej_q;
            A_IGN:    rd_mux = ign_q;
            A_CYCLES: rd_mux = {48'h0, cycles_q};
            default:  rd_mux = 64'h0;                    // CONTROL, DATA and unmapped read 0
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            reg_rvalid <= 1'b0;
            reg_rdata  <= 64'h0;
        end else begin
            reg_rvalid <= reg_read;
            reg_rdata  <= reg_read ? rd_mux : 64'h0;
        end
    end

    // ------------------------------------------------------------------ input buffer
    logic [10:0] j_q;        // next block to issue (0 .. 1024)
    logic [63:0] ram_rdata;

    murmur3_buf u_buf (
        .clk   (clk),
        .we    (wr_data),
        .waddr (reg_addr[8:0]),
        .wdata (reg_wdata),
        .raddr (j_q[9:1]),
        .rdata (ram_rdata)
    );

    // ------------------------------------------------------------------ segment parameters (latched at accept)
    logic [12:0] lenc_q;     // LEN (<= 4096)
    logic [10:0] nb_q;       // full blocks: LEN / 4
    logic [10:0] nbt_q;      // blocks incl. tail: ceil(LEN / 4)
    logic [1:0]  tail_q;     // LEN % 4

    wire [10:0] nbt_new = len_q[12:2] + {10'h0, |len_q[1:0]};

    always_ff @(posedge clk) begin
        if (accept) begin
            lenc_q <= len_q[12:0];
            nb_q   <= len_q[12:2];
            nbt_q  <= nbt_new;
            tail_q <= len_q[1:0];
        end
    end

    // ------------------------------------------------------------------ block pipeline
    wire issue_v = busy_q && (j_q < nbt_q);

    logic        v1_q, v2_q, v3_q, v4_q, v5_q, v6_q;
    logic        sel1_q;
    logic        tl1_q, tl2_q, tl3_q, tl4_q, tl5_q, tl6_q;   // tail block
    logic        ls1_q, ls2_q, ls3_q, ls4_q, ls5_q, ls6_q;   // last block
    logic [31:0] k0_q;
    logic [31:0] k1lo_q, m1_q, k2lo_q, m2_q;
    logic [15:0] k1hi_q, k2hi_q;
    logic [31:0] h_q;
    logic        go_fmix_q;

    // S2: half select and tail mask
    logic [31:0] blk_sel, blk_mask;
    always_comb begin
        blk_sel = sel1_q ? ram_rdata[63:32] : ram_rdata[31:0];
        case (tail_q)
            2'd1:    blk_mask = 32'h0000_00ff;
            2'd2:    blk_mask = 32'h0000_ffff;
            2'd3:    blk_mask = 32'h00ff_ffff;
            default: blk_mask = 32'hffff_ffff;
        endcase
        if (!tl1_q) blk_mask = 32'hffff_ffff;
    end

    wire [31:0] m1_rot = {m1_q[16:0], m1_q[31:17]};          // rotl(m1, 15)
    wire [31:0] hx     = h_q ^ m2_q;
    wire [31:0] hx_rot = {hx[18:0], hx[31:19]};              // rotl(h ^ k, 13)
    wire [31:0] h_next = hx_rot + {hx_rot[29:0], 2'b00} + H_ADD;  // *5 + 0xe6546b64

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            j_q <= 11'h0;
            v1_q <= 1'b0; v2_q <= 1'b0; v3_q <= 1'b0; v4_q <= 1'b0; v5_q <= 1'b0; v6_q <= 1'b0;
            go_fmix_q <= 1'b0;
        end else begin
            if (accept)       j_q <= 11'h0;
            else if (issue_v) j_q <= j_q + 11'd1;

            v1_q <= issue_v; v2_q <= v1_q; v3_q <= v2_q; v4_q <= v3_q; v5_q <= v4_q; v6_q <= v5_q;
            go_fmix_q <= (accept && (nbt_new == 11'h0)) || (v6_q && ls6_q);
        end
    end

    always_ff @(posedge clk) begin
        // S1 tags (RAM data arrives at the same edge)
        sel1_q <= j_q[0];
        tl1_q  <= (j_q == nb_q);
        ls1_q  <= (j_q == nbt_q - 11'd1);
        // S2
        k0_q   <= blk_sel & blk_mask;
        tl2_q  <= tl1_q;  ls2_q <= ls1_q;
        // S3, S4: k * c1
        k1lo_q <= k0_q * C1_LO;
        k1hi_q <= k0_q[15:0] * C1_HI;
        tl3_q  <= tl2_q;  ls3_q <= ls2_q;
        m1_q   <= k1lo_q + {k1hi_q, 16'h0};
        tl4_q  <= tl3_q;  ls4_q <= ls3_q;
        // S5, S6: rotl15, * c2
        k2lo_q <= m1_rot * C2_LO;
        k2hi_q <= m1_rot[15:0] * C2_HI;
        tl5_q  <= tl4_q;  ls5_q <= ls4_q;
        m2_q   <= k2lo_q + {k2hi_q, 16'h0};
        tl6_q  <= tl5_q;  ls6_q <= ls5_q;
        // S7: h
        if (accept)    h_q <= seed_q;
        else if (v6_q) h_q <= tl6_q ? hx : h_next;
    end

    // ------------------------------------------------------------------ fmix32 (h ^= len first)
    logic        fa_v, fb_v, fc_v, fd_v, fe_v;
    logic [31:0] fa_q, fblo_q, fb_q, fdlo_q, fe_q;
    logic [15:0] fbhi_q, fdhi_q;

    wire [31:0] x0 = h_q ^ {19'h0, lenc_q};
    wire [31:0] y0 = fb_q ^ {13'h0, fb_q[31:13]};

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            fa_v <= 1'b0; fb_v <= 1'b0; fc_v <= 1'b0; fd_v <= 1'b0; fe_v <= 1'b0;
        end else begin
            fa_v <= go_fmix_q; fb_v <= fa_v; fc_v <= fb_v; fd_v <= fc_v; fe_v <= fd_v;
        end
    end

    always_ff @(posedge clk) begin
        fa_q   <= x0 ^ {16'h0, x0[31:16]};
        fblo_q <= fa_q * F1_LO;
        fbhi_q <= fa_q[15:0] * F1_HI;
        fb_q   <= fblo_q + {fbhi_q, 16'h0};
        fdlo_q <= y0 * F2_LO;
        fdhi_q <= y0[15:0] * F2_HI;
        fe_q   <= fdlo_q + {fdhi_q, 16'h0};
    end

    assign fin      = fe_v;
    assign fin_hash = fe_q ^ {16'h0, fe_q[31:16]};
endmodule
