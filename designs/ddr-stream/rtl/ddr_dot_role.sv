`timescale 1ns/1ps
// ddr_dot_role: int16 dot product of two DDR vectors on the ddr_stream shell (order 20261226-914420).
// The architecture is spec/architecture.md; the section numbers below are its own.
//   shell_clk: register bus, host ABI v2 (§2, §3), the start check (§4), the host image loader (vulcan_host_image_load).
//   comp_clk : the job (§5): setup, two DIMM read units (dot_dimm: issuer, tags, beat FIFOs), two realigners
//              (dot_realign), two pair FIFOs (dot_pair_fifo), the multiply-accumulate pipeline (dot_mac), the result
//              write (§8) and the counters.
//   Crossings: the start snapshot shell -> comp and the result word comp -> shell through async_mailbox; the loader's
//   own crossings inside it. Nothing else crosses. Both mailboxes are reset by mbx_rst_n_q (shell_clk register, §1).
module ddr_dot_role #(
    parameter logic [31:0] ROLE_ID      = 32'hD071_2026,
    parameter logic [31:0] ROLE_VERSION = 32'h0000_0001
) (
    input  wire           shell_clk,
    input  wire           shell_reset,
    input  wire           reg_read,
    input  wire           reg_write,
    input  wire  [17:0]   reg_addr,
    input  wire  [63:0]   reg_wdata,
    output logic [63:0]   reg_rdata,
    output logic          reg_rvalid,
    output wire  [31:0]   role_id,
    output wire  [31:0]   role_version,
    output wire  [31:0]   role_status,
    input  wire           comp_clk,
    input  wire           comp_reset,
    input  wire           amm_a_ready,
    output wire           amm_a_read,
    output wire           amm_a_write,
    output wire  [31:0]   amm_a_address,
    output wire  [5:0]    amm_a_burstcount,
    output wire  [127:0]  amm_a_byteenable,
    output wire  [1023:0] amm_a_writedata,
    input  wire  [1023:0] amm_a_readdata,
    input  wire           amm_a_readdatavalid,
    input  wire           amm_b_ready,
    output wire           amm_b_read,
    output wire           amm_b_write,
    output wire  [31:0]   amm_b_address,
    output wire  [5:0]    amm_b_burstcount,
    output wire  [127:0]  amm_b_byteenable,
    output wire  [1023:0] amm_b_writedata,
    input  wire  [1023:0] amm_b_readdata,
    input  wire           amm_b_readdatavalid,
    output wire           dma_cmd_valid,
    output wire           dma_cmd_write,
    input  wire           dma_cmd_ready,
    output wire  [63:0]   dma_cmd_addr,
    output wire  [25:0]   dma_cmd_bytes,
    input  wire           dma_cpl_valid,
    input  wire           dma_cpl_error,
    output wire           dma_cpl_ready,
    input  wire           dma_abort,
    output wire           dma_tx_valid,
    output wire           dma_tx_last,
    input  wire           dma_tx_ready,
    output wire  [127:0]  dma_tx_data,
    output wire  [15:0]   dma_tx_keep,
    input  wire           dma_rx_valid,
    input  wire           dma_rx_last,
    output wire           dma_rx_ready,
    input  wire  [127:0]  dma_rx_data,
    input  wire  [15:0]   dma_rx_keep
);
    assign role_id      = ROLE_ID;
    assign role_version = ROLE_VERSION;

    // =========================================================================================== shell_clk domain
    // ---- the mailboxes' reset (§1): one shell_clk register, no logic of two domains
    logic mbx_rst_n_q;
    always_ff @(posedge shell_clk) mbx_rst_n_q <= !shell_reset;

    // ---- host ABI registers
    logic [63:0]  r_a, r_b, r_n, r_r, r_stage;
    logic         st_busy, st_done, st_rej;
    logic [10:0]  r_cause;
    logic [31:0]  r_jobs, r_rejs;
    logic         st_pend;                 // the accepted start's snapshot waits for the start mailbox
    logic [119:0] st_snap;                 // {A[31:0], B[31:0], N[23:0], R[31:0]}
    // held results of the last job (updated together at the done edge)
    logic [63:0]  h_dot, h_suma;
    logic [31:0]  h_cnt, h_cyc, h_ba, h_bb;
    logic [31:0]  h_diag [0:7];            // 40..47

    wire          dma_busy, ddr_online;
    wire          ld_hit;
    wire  [63:0]  ld_rdata;

    // ---- start mailbox (shell -> comp) and result mailbox (comp -> shell)
    wire          s_src_ready;
    wire          c_start_valid;
    logic         c_start_ready;
    wire  [119:0] c_start_data;
    logic         c_done_valid;
    wire          c_done_ready;
    logic [511:0] c_done_data;
    wire          s_done_valid;
    wire  [511:0] s_done_data;

    async_mailbox #(.WIDTH(120)) u_start_mbx (
        .rst_n(mbx_rst_n_q),
        .src_clk(shell_clk), .src_valid(st_pend), .src_ready(s_src_ready), .src_data(st_snap),
        .dst_clk(comp_clk), .dst_valid(c_start_valid), .dst_ready(c_start_ready), .dst_data(c_start_data));

    async_mailbox #(.WIDTH(512)) u_done_mbx (
        .rst_n(mbx_rst_n_q),
        .src_clk(comp_clk), .src_valid(c_done_valid), .src_ready(c_done_ready), .src_data(c_done_data),
        .dst_clk(shell_clk), .dst_valid(s_done_valid), .dst_ready(1'b1), .dst_data(s_done_data));

    // ---- the start check (§4), on the registers as they are before the start's edge
    wire        wr_ctl    = reg_write && (reg_addr == 18'd2);
    wire        ctl_start = wr_ctl && reg_wdata[0];
    wire        ctl_clear = wr_ctl && reg_wdata[1];
    wire        n_zero    = (r_n == 64'd0);
    wire        n_big     = (r_n > 64'd8388608);
    wire        n_ok      = !n_zero && !n_big;
    wire [32:0] a_end     = {1'b0, r_a[31:0]} + {8'd0, r_n[23:0], 1'b0};
    wire [32:0] b_end     = {1'b0, r_b[31:0]} + {8'd0, r_n[23:0], 1'b0};
    wire        a_rng     = (r_a[63:32] != 32'd0) || (n_ok && (a_end > 33'h1_0000_0000));
    wire        b_rng     = (r_b[63:32] != 32'd0) || (n_ok && (b_end > 33'h1_0000_0000));
    wire        r_rng     = (r_r[63:32] != 32'd0) || (r_r[31:0] > 32'hFFFF_FFE8);
    wire [10:0] cause     = {!ddr_online, dma_busy, st_busy, r_rng, b_rng, a_rng,
                             (r_r[5:0] != 6'd0), (r_b[5:0] != 6'd0), (r_a[5:0] != 6'd0), n_big, n_zero};
    wire        start_ok  = ctl_start && (cause == 11'd0);
    wire        start_rej = ctl_start && (cause != 11'd0);

    always_ff @(posedge shell_clk) begin
        if (shell_reset) begin
            r_a <= '0; r_b <= '0; r_n <= '0; r_r <= '0; r_stage <= '0;
            st_busy <= 1'b0; st_done <= 1'b0; st_rej <= 1'b0; r_cause <= '0; r_jobs <= '0; r_rejs <= '0;
            st_pend <= 1'b0; st_snap <= '0;
            h_dot <= '0; h_suma <= '0; h_cnt <= '0; h_cyc <= '0; h_ba <= '0; h_bb <= '0;
            for (int i = 0; i < 8; i++) h_diag[i] <= '0;
        end else begin
            // parameter registers and the mailbox index
            if (reg_write) begin
                case (reg_addr)
                    18'd32: r_a <= reg_wdata;
                    18'd33: r_b <= reg_wdata;
                    18'd34: r_n <= reg_wdata;
                    18'd35: r_r <= reg_wdata;
                    default: ;
                endcase
            end
            if (reg_write && reg_addr == 18'd4)      r_stage <= reg_wdata;
            else if (reg_read && reg_addr == 18'd5)  r_stage <= r_stage + 64'd1;

            if (st_pend && s_src_ready) st_pend <= 1'b0;

            // CONTROL.clear first (§2), then the job's completion, then the start
            if (ctl_clear) begin
                st_done <= 1'b0;
                st_rej  <= 1'b0;
            end
            if (s_done_valid) begin                  // the result word is taken at this edge (dst_ready = 1)
                st_done <= 1'b1;
                st_busy <= 1'b0;
                r_jobs  <= r_jobs + 32'd1;
                h_dot   <= s_done_data[63:0];
                h_suma  <= s_done_data[127:64];
                h_cnt   <= s_done_data[159:128];
                h_cyc   <= s_done_data[191:160];
                h_ba    <= s_done_data[223:192];
                h_bb    <= s_done_data[255:224];
                for (int i = 0; i < 8; i++) h_diag[i] <= s_done_data[256 + 32*i +: 32];
            end
            if (start_rej) begin
                st_rej  <= 1'b1;
                r_cause <= cause;
                r_rejs  <= r_rejs + 32'd1;
            end else if (start_ok) begin
                st_busy <= 1'b1;
                st_done <= 1'b0;
                st_rej  <= 1'b0;
                r_cause <= '0;
                st_pend <= 1'b1;
                st_snap <= {r_a[31:0], r_b[31:0], r_n[23:0], r_r[31:0]};
            end
        end
    end

    // ---- register reads: the value before the read's edge, reg_rvalid one cycle later (§2)
    logic [63:0] rd_mux;
    always_comb begin
        rd_mux = 64'd0;
        if (ld_hit) rd_mux = ld_rdata;
        else begin
            case (reg_addr)
                18'd0:  rd_mux = {32'd0, ROLE_ID};
                18'd1:  rd_mux = 64'd2;
                18'd3:  rd_mux = {59'd0, ddr_online, st_rej, dma_busy, st_done, st_busy};
                18'd4:  rd_mux = r_stage;
                18'd5:  rd_mux = (r_stage == 64'd0) ? h_dot :
                                 (r_stage == 64'd1) ? h_suma :
                                 (r_stage == 64'd2) ? {32'd0, h_cnt} : 64'd0;
                18'd7:  rd_mux = {32'd0, h_cyc};
                18'd12: rd_mux = {32'd0, h_ba};
                18'd13: rd_mux = {32'd0, h_bb};
                18'd32: rd_mux = r_a;
                18'd33: rd_mux = r_b;
                18'd34: rd_mux = r_n;
                18'd35: rd_mux = r_r;
                18'd36: rd_mux = {53'd0, r_cause};
                18'd37: rd_mux = {32'd0, r_jobs};
                18'd38: rd_mux = {32'd0, r_rejs};
                18'd40, 18'd41, 18'd42, 18'd43, 18'd44, 18'd45, 18'd46, 18'd47:
                        rd_mux = {32'd0, h_diag[reg_addr[2:0]]};
                default: rd_mux = 64'd0;
            endcase
        end
    end
    always_ff @(posedge shell_clk) begin
        if (shell_reset) begin
            reg_rvalid <= 1'b0;
            reg_rdata  <= '0;
        end else begin
            reg_rvalid <= reg_read;
            if (reg_read) reg_rdata <= rd_mux;
        end
    end

    assign role_status = {27'd0, ddr_online, st_rej, dma_busy, st_done, st_busy};

    // ---- the host image loader (library, as it is)
    wire          ld_a_read, ld_a_write, ld_b_read, ld_b_write;
    wire [31:0]   ld_a_addr, ld_b_addr;
    wire [5:0]    ld_a_bc, ld_b_bc;
    wire [127:0]  ld_a_be, ld_b_be;
    wire [1023:0] ld_a_wd, ld_b_wd;
    logic         job_own;                 // comp_clk: the job has the DIMM ports

    vulcan_host_image_load #(.FIFO_AW(9)) u_load (
        .shell_clk(shell_clk), .shell_reset(shell_reset),
        .reg_write(reg_write), .reg_addr(reg_addr), .reg_wdata(reg_wdata),
        .dma_reg_hit(ld_hit), .dma_reg_rdata(ld_rdata),
        .job_busy(st_busy), .dma_busy(dma_busy), .ddr_online(ddr_online),
        .dma_cmd_valid(dma_cmd_valid), .dma_cmd_write(dma_cmd_write), .dma_cmd_ready(dma_cmd_ready),
        .dma_cmd_addr(dma_cmd_addr), .dma_cmd_bytes(dma_cmd_bytes),
        .dma_cpl_valid(dma_cpl_valid), .dma_cpl_error(dma_cpl_error), .dma_cpl_ready(dma_cpl_ready),
        .dma_abort(dma_abort),
        .dma_tx_valid(dma_tx_valid), .dma_tx_last(dma_tx_last), .dma_tx_ready(dma_tx_ready),
        .dma_tx_data(dma_tx_data), .dma_tx_keep(dma_tx_keep),
        .dma_rx_valid(dma_rx_valid), .dma_rx_last(dma_rx_last), .dma_rx_ready(dma_rx_ready),
        .dma_rx_data(dma_rx_data), .dma_rx_keep(dma_rx_keep),
        .comp_clk(comp_clk), .comp_reset(comp_reset),
        .a_read(ld_a_read), .a_write(ld_a_write), .a_address(ld_a_addr), .a_burstcount(ld_a_bc),
        .a_byteenable(ld_a_be), .a_writedata(ld_a_wd), .a_ready(amm_a_ready && !job_own),
        .b_read(ld_b_read), .b_write(ld_b_write), .b_address(ld_b_addr), .b_burstcount(ld_b_bc),
        .b_byteenable(ld_b_be), .b_writedata(ld_b_wd), .b_ready(amm_b_ready && !job_own)
    );

    // ============================================================================================ comp_clk domain
    typedef enum logic [2:0] {C_IDLE, C_SET1, C_SET2, C_SET3, C_RUN, C_DRAIN, C_WRITE} cstate_t;
    cstate_t     cst;
    logic [31:0] p_a, p_b, p_r;
    logic [23:0] p_n;
    logic [31:0] e_a, e_b;                 // last byte of each vector
    logic [17:0] p_g, nb_a, nb_b, pairs_left;
    logic [6:0]  p_clast;
    logic [24:0] a_cur0 [0:1], b_cur0 [0:1];
    logic        a_act0 [0:1], b_act0 [0:1];
    logic [3:0]  drain;

    wire c_take  = c_start_valid && c_start_ready;
    wire load    = (cst == C_SET3);
    wire run     = (cst != C_IDLE);
    wire wr_ph   = (cst == C_WRITE);
    wire wr_go   = wr_ph && c_done_ready;          // the result write is presented only with the mailbox free
    wire w_dimm  = p_r[12];
    wire ew      = wr_go && (w_dimm ? amm_b_ready : amm_a_ready);   // E_w (§5)
    wire fire;

    always_comb c_start_ready = (cst == C_IDLE) && !ld_a_write && !ld_b_write;

    // flat beat numbers of the vectors (§6)
    wire [24:0] bf_a = p_a[31:7], bl_a = e_a[31:7];
    wire [24:0] bf_b = p_b[31:7], bl_b = e_b[31:7];

    always_ff @(posedge comp_clk) begin
        if (comp_reset) begin
            cst <= C_IDLE; job_own <= 1'b0; drain <= '0; pairs_left <= '0;
            p_a <= '0; p_b <= '0; p_r <= '0; p_n <= '0; e_a <= '0; e_b <= '0; p_g <= '0; p_clast <= 7'd64;
            nb_a <= '0; nb_b <= '0;
            for (int d = 0; d < 2; d++) begin
                a_cur0[d] <= '0; b_cur0[d] <= '0; a_act0[d] <= 1'b0; b_act0[d] <= 1'b0;
            end
        end else begin
            case (cst)
                C_IDLE: if (c_take) begin                                   // E_s
                    p_a <= c_start_data[119:88];
                    p_b <= c_start_data[87:56];
                    p_n <= c_start_data[55:32];
                    p_r <= c_start_data[31:0];
                    job_own <= 1'b1;
                    cst <= C_SET1;
                end
                C_SET1: begin
                    e_a     <= p_a + {7'd0, p_n, 1'b0} - 32'd1;
                    e_b     <= p_b + {7'd0, p_n, 1'b0} - 32'd1;
                    p_g     <= 18'(({1'b0, p_n} + 25'd63) >> 6);
                    p_clast <= {1'b0, p_n[5:0] - 6'd1} + 7'd1;
                    cst     <= C_SET2;
                end
                C_SET2: begin
                    nb_a <= 18'(bl_a - bf_a + 25'd1);
                    nb_b <= 18'(bl_b - bf_b + 25'd1);
                    for (int d = 0; d < 2; d++) begin
                        if (bf_a[5] == 1'(d)) begin a_cur0[d] <= bf_a; a_act0[d] <= 1'b1; end
                        else begin a_cur0[d] <= {bf_a[24:5] + 20'd1, 5'd0}; a_act0[d] <= (bl_a[24:5] != bf_a[24:5]); end
                        if (bf_b[5] == 1'(d)) begin b_cur0[d] <= bf_b; b_act0[d] <= 1'b1; end
                        else begin b_cur0[d] <= {bf_b[24:5] + 20'd1, 5'd0}; b_act0[d] <= (bl_b[24:5] != bf_b[24:5]); end
                    end
                    cst <= C_SET3;
                end
                C_SET3: begin                                                // load
                    pairs_left <= p_g;
                    cst <= C_RUN;
                end
                C_RUN: if (fire) begin
                    pairs_left <= pairs_left - 18'd1;
                    if (pairs_left == 18'd1) begin
                        drain <= 4'd12;
                        cst   <= C_DRAIN;
                    end
                end
                C_DRAIN: begin
                    drain <= drain - 4'd1;
                    if (drain == 4'd0) cst <= C_WRITE;
                end
                C_WRITE: if (ew) begin
                    job_own <= 1'b0;
                    cst     <= C_IDLE;
                end
                default: cst <= C_IDLE;
            endcase
        end
    end

    // ---- the two DIMMs' read units
    wire          d_cmd_valid [0:1];
    wire [31:0]   d_cmd_addr  [0:1];
    wire [5:0]    d_cmd_len   [0:1];
    wire          fa_valid [0:1], fb_valid [0:1];
    wire [1023:0] fa_data  [0:1], fb_data  [0:1];
    wire          fa_ack   [0:1], fb_ack   [0:1];
    wire          dg_credit [0:1], dg_idle [0:1];

    dot_dimm u_dimm_a (.clk(comp_clk), .rst(comp_reset), .run(run), .load(load),
        .a_cur0(a_cur0[0]), .a_act0(a_act0[0]), .a_bl(bl_a), .b_cur0(b_cur0[0]), .b_act0(b_act0[0]), .b_bl(bl_b),
        .cmd_valid(d_cmd_valid[0]), .cmd_addr(d_cmd_addr[0]), .cmd_len(d_cmd_len[0]),
        .cmd_ready(amm_a_ready && job_own),
        .rdv(amm_a_readdatavalid), .rdata(amm_a_readdata),
        .a_valid(fa_valid[0]), .a_data(fa_data[0]), .a_ack(fa_ack[0]),
        .b_valid(fb_valid[0]), .b_data(fb_data[0]), .b_ack(fb_ack[0]),
        .diag_credit(dg_credit[0]), .diag_idle(dg_idle[0]));

    dot_dimm u_dimm_b (.clk(comp_clk), .rst(comp_reset), .run(run), .load(load),
        .a_cur0(a_cur0[1]), .a_act0(a_act0[1]), .a_bl(bl_a), .b_cur0(b_cur0[1]), .b_act0(b_act0[1]), .b_bl(bl_b),
        .cmd_valid(d_cmd_valid[1]), .cmd_addr(d_cmd_addr[1]), .cmd_len(d_cmd_len[1]),
        .cmd_ready(amm_b_ready && job_own),
        .rdv(amm_b_readdatavalid), .rdata(amm_b_readdata),
        .a_valid(fa_valid[1]), .a_data(fa_data[1]), .a_ack(fa_ack[1]),
        .b_valid(fb_valid[1]), .b_data(fb_data[1]), .b_ack(fb_ack[1]),
        .diag_credit(dg_credit[1]), .diag_idle(dg_idle[1]));

    // ---- realigners and pair FIFOs
    wire          ra_produce, rb_produce, pa_room, pb_room, pa_ne, pb_ne;
    wire [1023:0] ra_data, rb_data;
    wire [6:0]    ra_cnt, rb_cnt;
    wire [1030:0] pa_rdata;
    wire [1023:0] pb_rdata;

    dot_realign u_ra (.clk(comp_clk), .rst(comp_reset), .load(load),
        .h0(p_a[6]), .nb0(nb_a), .g0(p_g), .clast0(p_clast), .vd0(p_a[12]), .pip0(p_a[11:7]),
        .f0_valid(fa_valid[0]), .f0_data(fa_data[0]), .f0_ack(fa_ack[0]),
        .f1_valid(fa_valid[1]), .f1_data(fa_data[1]), .f1_ack(fa_ack[1]),
        .room(pa_room), .produce(ra_produce), .o_data(ra_data), .o_cnt(ra_cnt));

    dot_realign u_rb (.clk(comp_clk), .rst(comp_reset), .load(load),
        .h0(p_b[6]), .nb0(nb_b), .g0(p_g), .clast0(p_clast), .vd0(p_b[12]), .pip0(p_b[11:7]),
        .f0_valid(fb_valid[0]), .f0_data(fb_data[0]), .f0_ack(fb_ack[0]),
        .f1_valid(fb_valid[1]), .f1_data(fb_data[1]), .f1_ack(fb_ack[1]),
        .room(pb_room), .produce(rb_produce), .o_data(rb_data), .o_cnt(rb_cnt));

    assign fire = pa_ne && pb_ne;

    dot_pair_fifo #(.W(1031)) u_pa (.clk(comp_clk), .rst(comp_reset), .we(ra_produce), .wdata({ra_cnt, ra_data}),
        .room(pa_room), .fire(fire), .ne(pa_ne), .rdata(pa_rdata));
    dot_pair_fifo #(.W(1024)) u_pb (.clk(comp_clk), .rst(comp_reset), .we(rb_produce), .wdata(rb_data),
        .room(pb_room), .fire(fire), .ne(pb_ne), .rdata(pb_rdata));

    // ---- multiply-accumulate (the element count is counted in its accumulate stage)
    wire [63:0] m_dot, m_suma;
    wire [31:0] m_cnt;
    dot_mac u_mac (.clk(comp_clk), .rst(comp_reset), .clear(load), .fire(fire),
        .a(pa_rdata[1023:0]), .b(pb_rdata), .cnt(pa_rdata[1030:1024]),
        .dot(m_dot), .suma(m_suma), .count(m_cnt));

    // ---- the result write (§8): the 192-bit block in both halves, the byte enables pick the half
    wire [191:0]  res    = {32'd0, m_cnt, m_suma, m_dot};
    wire [1023:0] w_data = {320'd0, res, 320'd0, res};
    wire [127:0]  w_be   = p_r[6] ? {40'd0, 24'hFF_FFFF, 64'd0} : {104'd0, 24'hFF_FFFF};
    wire [31:0]   w_addr = {1'b0, p_r[31:13], p_r[11:7], 7'd0};

    // ---- the DIMM ports: the job's or the loader's (job_own switches only with nothing outstanding on either)
    assign amm_a_read       = job_own && d_cmd_valid[0];
    assign amm_a_write      = job_own ? (wr_go && !w_dimm) : ld_a_write;
    assign amm_a_address    = job_own ? (wr_ph ? w_addr : d_cmd_addr[0]) : ld_a_addr;
    assign amm_a_burstcount = job_own ? (wr_ph ? 6'd1 : d_cmd_len[0]) : ld_a_bc;
    assign amm_a_byteenable = job_own ? (wr_ph ? w_be : {128{1'b1}}) : ld_a_be;
    assign amm_a_writedata  = job_own ? w_data : ld_a_wd;
    assign amm_b_read       = job_own && d_cmd_valid[1];
    assign amm_b_write      = job_own ? (wr_go && w_dimm) : ld_b_write;
    assign amm_b_address    = job_own ? (wr_ph ? w_addr : d_cmd_addr[1]) : ld_b_addr;
    assign amm_b_burstcount = job_own ? (wr_ph ? 6'd1 : d_cmd_len[1]) : ld_b_bc;
    assign amm_b_byteenable = job_own ? (wr_ph ? w_be : {128{1'b1}}) : ld_b_be;
    assign amm_b_writedata  = job_own ? w_data : ld_b_wd;

    // ---- counters of the job (§2, §5): cleared at E_s, handed over at E_w
    logic [31:0] k_cyc, k_ba, k_bb, k_rwa, k_rwb, k_ida, k_idb, k_wta, k_wtb, k_cra, k_crb;
    always_ff @(posedge comp_clk) begin
        if (comp_reset) begin
            k_cyc <= '0; k_ba <= '0; k_bb <= '0; k_rwa <= '0; k_rwb <= '0; k_ida <= '0; k_idb <= '0;
            k_wta <= '0; k_wtb <= '0; k_cra <= '0; k_crb <= '0;
        end else if (c_take) begin
            k_cyc <= 32'd1;                    // at E_w it holds E_w - E_s
            k_ba <= '0; k_bb <= '0; k_rwa <= '0; k_rwb <= '0; k_ida <= '0; k_idb <= '0;
            k_wta <= '0; k_wtb <= '0; k_cra <= '0; k_crb <= '0;
        end else if (run) begin
            k_cyc <= k_cyc + 32'd1;
            if (amm_a_readdatavalid)            k_ba  <= k_ba  + 32'd1;
            if (amm_b_readdatavalid)            k_bb  <= k_bb  + 32'd1;
            if (amm_a_read && !amm_a_ready)     k_rwa <= k_rwa + 32'd1;
            if (amm_b_read && !amm_b_ready)     k_rwb <= k_rwb + 32'd1;
            if (dg_idle[0])                     k_ida <= k_ida + 32'd1;
            if (dg_idle[1])                     k_idb <= k_idb + 32'd1;
            if ((cst == C_RUN) && !pa_ne)       k_wta <= k_wta + 32'd1;
            if ((cst == C_RUN) && !pb_ne)       k_wtb <= k_wtb + 32'd1;
            if (dg_credit[0])                   k_cra <= k_cra + 32'd1;
            if (dg_credit[1])                   k_crb <= k_crb + 32'd1;
        end
    end

    // the result word, handed to the result mailbox at E_w (src_valid is the port's acceptance)
    always_comb begin
        c_done_valid = ew;
        c_done_data  = {k_crb, k_cra, k_wtb, k_wta, k_idb, k_ida, k_rwb, k_rwa,
                        k_bb, k_ba, k_cyc, m_cnt, m_suma, m_dot};
    end

    wire unused_ok = ^{ld_a_read, ld_b_read, rb_cnt};   // the loader never reads; B's lane count equals A's
endmodule
