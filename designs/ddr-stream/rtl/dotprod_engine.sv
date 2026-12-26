`timescale 1ns/1ps
// dotprod_engine: the job engine of dotprod_role (comp_clk). spec/architecture.md sections 5 and 7.
//   Command (from the command async_mailbox): {A_ADDR[31:7], B_ADDR[31:7], R_ADDR[31:7], N[23:0]}, taken at the
//   first comp_clk edge cmd_valid is high while idle: the job's start edge.
//   Reader: per DIMM a dotprod_dimm_reader (pages of A and B on that DIMM, credits, tags) into four beat FIFOs
//   FA0, FA1, FB0, FB1 (vector, DIMM) of 512 beats each.
//   Consumer: pair i takes beat i of A from FA[dA(i)] and beat i of B from FB[dB(i)], dV(i) = flat beat (V_line + i)
//   bit 5 (flat address bit 12), when both are there, one pair a cycle, NB = ceil(N/64) pairs; the last pair's valid
//   lanes are N - 64 (NB - 1).
//   Datapath: dotprod_mac (masked lanes, exact products, adder trees, 64-bit accumulators).
//   Result: once the last pair is accumulated, one write of burstcount 1 at R_ADDR on DIMM R_ADDR[12], bytes 0..7 dot,
//   8..15 sum(A), 16..23 the lanes consumed, byteenable the low 24 bytes. The done edge is the comp_clk edge at which
//   that write is accepted at the role's DIMM port (p*_write && p*_ready): res_valid is high in that cycle, so the
//   result async_mailbox captures the word {JOB_CYCLES, beats, dot, suma, cnt, diagnostics} at the done edge itself.
//   The write is presented only while the result mailbox is ready, so the word is never refused.
//   JOB_CYCLES = done edge - start edge (cyc is 1 in the cycle after the start edge and counts every cycle).
//   Counters at the role's ports during the job: read beats returned per DIMM, and the diagnostics of
//   spec section 3 (registers 24..29), 32-bit saturating.
module dotprod_engine (
    input  wire           clk,
    input  wire           rst,
    // command (async_mailbox destination)
    input  wire           cmd_valid,
    output wire           cmd_ready,
    input  wire  [98:0]   cmd_data,
    // result (async_mailbox source)
    output wire           res_valid,
    input  wire           res_ready,
    output wire  [495:0]  res_data,
    // vulcan_ddr_share client 1 of DIMM A
    output wire           ca_read,
    output wire           ca_write,
    output wire  [31:0]   ca_address,
    output wire  [5:0]    ca_burstcount,
    output wire  [127:0]  ca_byteenable,
    output wire  [1023:0] ca_writedata,
    input  wire           ca_ready,
    input  wire  [1023:0] ca_readdata,
    input  wire           ca_readdatavalid,
    // ... and of DIMM B
    output wire           cb_read,
    output wire           cb_write,
    output wire  [31:0]   cb_address,
    output wire  [5:0]    cb_burstcount,
    output wire  [127:0]  cb_byteenable,
    output wire  [1023:0] cb_writedata,
    input  wire           cb_ready,
    input  wire  [1023:0] cb_readdata,
    input  wire           cb_readdatavalid,
    // the role's DIMM ports as the shell sees them
    input  wire           pa_read,
    input  wire           pa_write,
    input  wire           pa_ready,
    input  wire  [5:0]    pa_burstcount,
    input  wire           pa_readdatavalid,
    input  wire           pb_read,
    input  wire           pb_write,
    input  wire           pb_ready,
    input  wire  [5:0]    pb_burstcount,
    input  wire           pb_readdatavalid
);
    typedef enum logic [2:0] {S_IDLE, S_INIT0, S_INIT1, S_RUN, S_RES, S_RWAIT} state_t;
    state_t state;

    // ---- the job's parameters
    logic [24:0] a_line, b_line, r_line;      // flat beat indexes (byte address / 128)
    logic [23:0] n_q;
    logic [17:0] nbm1;                        // ceil(N/64) - 1
    logic [18:0] nb2;                         // 2 NB: the job's read beats
    logic [6:0]  nl_last;                     // valid lanes of the last pair (1..64)
    logic [26:0] a_c0, a_c1, a_end, b_c0, b_c1, b_end;

    wire take = (state == S_IDLE) && cmd_valid;
    assign cmd_ready = (state == S_IDLE);

    // derived values (S_INIT0)
    wire [18:0] nb_w     = 19'(({1'b0, n_q} + 25'd63) >> 6);
    wire [26:0] a_nextpg = {1'b0, {1'b0, a_line[24:5]} + 21'd1, 5'd0};
    wire [26:0] b_nextpg = {1'b0, {1'b0, b_line[24:5]} + 21'd1, 5'd0};

    // ---- beat FIFOs and readers
    wire          ra_read, rb_read, wa_a, wa_b, wb_a, wb_b;
    wire [31:0]   ra_address, rb_address;
    wire [5:0]    ra_burst, rb_burst;
    wire [1023:0] wa_data, wb_data;
    wire          fa0_v, fa1_v, fb0_v, fb1_v;
    wire [1023:0] fa0_d, fa1_d, fb0_d, fb1_d;
    wire          fa0_ack, fa1_ack, fb0_ack, fb1_ack;
    wire          rd_load = (state == S_INIT1);

    dotprod_dimm_reader #(.FIFO_BEATS(512), .TAG_AW(6)) u_rd_a (
        .clk(clk), .rst(rst), .load(rd_load),
        .cur_a0(a_c0), .end_a(a_end), .cur_b0(b_c0), .end_b(b_end),
        .c_read(ra_read), .c_address(ra_address), .c_burstcount(ra_burst), .c_ready(ca_ready),
        .c_readdatavalid(ca_readdatavalid), .c_readdata(ca_readdata),
        .wr_a(wa_a), .wr_b(wa_b), .wr_data(wa_data), .pop_a(fa0_ack), .pop_b(fb0_ack)
    );
    dotprod_dimm_reader #(.FIFO_BEATS(512), .TAG_AW(6)) u_rd_b (
        .clk(clk), .rst(rst), .load(rd_load),
        .cur_a0(a_c1), .end_a(a_end), .cur_b0(b_c1), .end_b(b_end),
        .c_read(rb_read), .c_address(rb_address), .c_burstcount(rb_burst), .c_ready(cb_ready),
        .c_readdatavalid(cb_readdatavalid), .c_readdata(cb_readdata),
        .wr_a(wb_a), .wr_b(wb_b), .wr_data(wb_data), .pop_a(fa1_ack), .pop_b(fb1_ack)
    );

    dotprod_beat_fifo #(.DATA_W(1024), .ADDR_W(9)) u_fa0 (.clk(clk), .rst(rst), .wr_en(wa_a), .wr_data(wa_data),
        .rd_valid(fa0_v), .rd_ack(fa0_ack), .rd_data(fa0_d));
    dotprod_beat_fifo #(.DATA_W(1024), .ADDR_W(9)) u_fb0 (.clk(clk), .rst(rst), .wr_en(wa_b), .wr_data(wa_data),
        .rd_valid(fb0_v), .rd_ack(fb0_ack), .rd_data(fb0_d));
    dotprod_beat_fifo #(.DATA_W(1024), .ADDR_W(9)) u_fa1 (.clk(clk), .rst(rst), .wr_en(wb_a), .wr_data(wb_data),
        .rd_valid(fa1_v), .rd_ack(fa1_ack), .rd_data(fa1_d));
    dotprod_beat_fifo #(.DATA_W(1024), .ADDR_W(9)) u_fb1 (.clk(clk), .rst(rst), .wr_en(wb_b), .wr_data(wb_data),
        .rd_valid(fb1_v), .rd_ack(fb1_ack), .rd_data(fb1_d));

    // ---- consumer
    logic [17:0] ci;                          // pairs consumed
    logic        more;                        // pairs left
    logic        sel_a, sel_b;                // DIMM of the next beat of A / B
    logic [4:0]  apg, bpg;                    // the next beat's place in its page
    wire  va    = sel_a ? fa1_v : fa0_v;
    wire  vb    = sel_b ? fb1_v : fb0_v;
    wire  run   = (state == S_RUN);
    wire  fire  = run && more && va && vb;
    wire  lastp = (ci == nbm1);
    assign fa0_ack = fire && !sel_a;
    assign fa1_ack = fire && sel_a;
    assign fb0_ack = fire && !sel_b;
    assign fb1_ack = fire && sel_b;

    logic          c0_v, c0_last;
    logic [6:0]    c0_nl;
    logic [1023:0] c0_a, c0_b;
    always_ff @(posedge clk) begin
        c0_a <= sel_a ? fa1_d : fa0_d;
        c0_b <= sel_b ? fb1_d : fb0_d;
        c0_nl <= lastp ? nl_last : 7'd64;
        c0_last <= lastp;
    end

    wire [63:0] dot, suma, cnt;
    wire        mac_done;
    dotprod_mac u_mac (
        .clk(clk), .rst(rst), .clear(take), .in_v(c0_v), .in_last(c0_last), .in_nl(c0_nl), .in_a(c0_a),
        .in_b(c0_b), .dot(dot), .suma(suma), .cnt(cnt), .done(mac_done)
    );

    // ---- result write
    wire        r_dimm   = r_line[5];
    wire [31:0] r_daddr  = {1'b0, r_line[24:6], r_line[4:0], 7'd0};
    wire        res_wr   = (state == S_RES) && res_ready;
    wire        res_acc  = res_wr && (r_dimm ? cb_ready : ca_ready);
    wire        pw_fire  = r_dimm ? (pb_write && pb_ready) : (pa_write && pa_ready);
    assign      res_valid = (state == S_RWAIT) && pw_fire;

    wire [1023:0] res_wdata = {832'd0, cnt, suma, dot};
    wire [127:0]  res_be    = {104'd0, 24'hFF_FFFF};
    assign ca_read       = ra_read;
    assign ca_write      = res_wr && !r_dimm;
    assign ca_address    = (state == S_RES) ? r_daddr : ra_address;
    assign ca_burstcount = (state == S_RES) ? 6'd1 : ra_burst;
    assign ca_byteenable = res_be;
    assign ca_writedata  = res_wdata;
    assign cb_read       = rb_read;
    assign cb_write      = res_wr && r_dimm;
    assign cb_address    = (state == S_RES) ? r_daddr : rb_address;
    assign cb_burstcount = (state == S_RES) ? 6'd1 : rb_burst;
    assign cb_byteenable = res_be;
    assign cb_writedata  = res_wdata;

    // ---- counters and diagnostics
    logic [47:0] cyc;
    logic [31:0] beats_a, beats_b;
    logic [18:0] ret;                         // read beats returned (both ports)
    logic [11:0] out_a, out_b;                // read beats outstanding at each port
    logic        win;                         // from the start edge until the job's last read beat returned
    logic [31:0] dg_rdw_a, dg_rdw_b, dg_idle_a, dg_idle_b, dg_wait_a, dg_wait_b;
    wire         busy = (state != S_IDLE);

    function automatic logic [31:0] sat_inc(input logic [31:0] x, input logic c);
        sat_inc = (c && (x != 32'hFFFF_FFFF)) ? x + 32'd1 : x;
    endfunction

    always_ff @(posedge clk) begin
        if (rst) begin
            state <= S_IDLE;
            a_line <= '0; b_line <= '0; r_line <= '0; n_q <= '0;
            nbm1 <= '0; nb2 <= '0; nl_last <= 7'd64;
            a_c0 <= '0; a_c1 <= '0; a_end <= '0; b_c0 <= '0; b_c1 <= '0; b_end <= '0;
            ci <= '0; more <= 1'b0; sel_a <= 1'b0; sel_b <= 1'b0; apg <= '0; bpg <= '0;
            c0_v <= 1'b0;
            cyc <= '0; beats_a <= '0; beats_b <= '0; ret <= '0; out_a <= '0; out_b <= '0; win <= 1'b0;
            dg_rdw_a <= '0; dg_rdw_b <= '0; dg_idle_a <= '0; dg_idle_b <= '0; dg_wait_a <= '0; dg_wait_b <= '0;
        end else begin
            c0_v <= fire;
            case (state)
                S_IDLE: if (take) begin
                    a_line <= cmd_data[98:74];
                    b_line <= cmd_data[73:49];
                    r_line <= cmd_data[48:24];
                    n_q    <= cmd_data[23:0];
                    state  <= S_INIT0;
                end
                S_INIT0: begin
                    nbm1    <= nb_w[17:0] - 18'd1;
                    nb2     <= {nb_w[17:0], 1'b0};
                    nl_last <= (n_q[5:0] == 6'd0) ? 7'd64 : {1'b0, n_q[5:0]};
                    a_end   <= {2'b0, a_line} + {9'd0, nb_w[17:0]};
                    b_end   <= {2'b0, b_line} + {9'd0, nb_w[17:0]};
                    a_c0    <= a_line[5] ? a_nextpg : {2'b0, a_line};
                    a_c1    <= a_line[5] ? {2'b0, a_line} : a_nextpg;
                    b_c0    <= b_line[5] ? b_nextpg : {2'b0, b_line};
                    b_c1    <= b_line[5] ? {2'b0, b_line} : b_nextpg;
                    state   <= S_INIT1;
                end
                S_INIT1: begin
                    ci    <= '0;
                    more  <= 1'b1;
                    sel_a <= a_line[5];
                    sel_b <= b_line[5];
                    apg   <= a_line[4:0];
                    bpg   <= b_line[4:0];
                    state <= S_RUN;
                end
                S_RUN: if (mac_done) state <= S_RES;
                S_RES: if (res_acc) state <= S_RWAIT;
                S_RWAIT: if (pw_fire) state <= S_IDLE;
                default: state <= S_IDLE;
            endcase

            if (fire) begin
                ci  <= ci + 18'd1;
                apg <= apg + 5'd1;
                bpg <= bpg + 5'd1;
                if (apg == 5'd31) sel_a <= !sel_a;
                if (bpg == 5'd31) sel_b <= !sel_b;
                if (lastp) more <= 1'b0;
            end

            // counters: cleared at the start edge, counting from the cycle after it
            if (take) begin
                cyc <= 48'd1;
                beats_a <= '0; beats_b <= '0; ret <= '0; out_a <= '0; out_b <= '0; win <= 1'b1;
                dg_rdw_a <= '0; dg_rdw_b <= '0; dg_idle_a <= '0; dg_idle_b <= '0; dg_wait_a <= '0; dg_wait_b <= '0;
            end else if (busy) begin
                cyc     <= cyc + 48'd1;
                beats_a <= beats_a + {31'd0, pa_readdatavalid};
                beats_b <= beats_b + {31'd0, pb_readdatavalid};
                ret     <= ret + {18'd0, pa_readdatavalid} + {18'd0, pb_readdatavalid};
                out_a   <= out_a + ((pa_read && pa_ready) ? {6'd0, pa_burstcount} : 12'd0)
                                 - {11'd0, pa_readdatavalid};
                out_b   <= out_b + ((pb_read && pb_ready) ? {6'd0, pb_burstcount} : 12'd0)
                                 - {11'd0, pb_readdatavalid};
                if (win && (state == S_RUN) && (ret >= nb2)) win <= 1'b0;
                dg_rdw_a  <= sat_inc(dg_rdw_a,  pa_read && !pa_ready);
                dg_rdw_b  <= sat_inc(dg_rdw_b,  pb_read && !pb_ready);
                dg_idle_a <= sat_inc(dg_idle_a, win && !pa_read && (out_a == 12'd0));
                dg_idle_b <= sat_inc(dg_idle_b, win && !pb_read && (out_b == 12'd0));
                dg_wait_a <= sat_inc(dg_wait_a, run && more && vb && !va);
                dg_wait_b <= sat_inc(dg_wait_b, run && more && va && !vb);
            end
        end
    end

    // the result word (dotprod_role unpacks it): [47:0] JOB_CYCLES, [79:48] A beats, [111:80] B beats,
    // [175:112] dot, [239:176] sum(A), [303:240] count, [495:304] diagnostics 24..29 (32 bits each, 24 lowest)
    assign res_data = {dg_wait_b, dg_wait_a, dg_idle_b, dg_idle_a, dg_rdw_b, dg_rdw_a, cnt, suma, dot,
                       beats_b, beats_a, cyc};
endmodule
