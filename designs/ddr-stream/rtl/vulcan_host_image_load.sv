`timescale 1ns/1ps
// vulcan_host_image_load: the host image load of a ddr_stream role (the shell's host_abi.dma_upload):
// the DMA loader at SoftReg 16..21 that writes host memory into the flat DDR image through two write-only
// ddr_stream client ports (one per DIMM, each shared through vulcan_ddr_share).
//
// Registers (64-bit, SoftReg index): 16 DMA_HOST_ADDR, 17 DMA_DDR_ADDR, 18 DMA_BYTE_COUNT (read back as written),
// 19 DMA_CONTROL (write: bit 0 start, bit 1 to_host, bit 2 clear; reads 0), 20 DMA_STATUS (bit 0 busy, bit 1 done,
// bits 18..23 errors), 21 DMA_COMPLETED (bytes). A start (not busy) first clears done, the error bits and
// DMA_COMPLETED, then either refuses the transfer (done = 1 with every applicable error bit) or runs it:
//   bit 18  bad geometry: DMA_HOST_ADDR or DMA_DDR_ADDR not a multiple of 64, DMA_BYTE_COUNT 0, not a multiple of 64
//           or above 4 MiB, or DMA_DDR_ADDR + DMA_BYTE_COUNT above the 4 GiB flat image (refused, never wrapped)
//   bit 21  to_host (host-bound DMA is the shell's readback)
//   bit 22  refused: the role's job runs (job_busy) or the DDR is offline (comp_reset), or, set on the running
//           transfer, a start written while busy (that start is ignored); also a DDR that goes offline mid-transfer
//   bit 19  a completion with error, bit 20 dma_abort, bit 23 an rx beat whose keep is not all ones or whose last flag
//           is not on the command's last beat (the transfer stops after the failing command)
// A clear while busy is ignored. DMA_STATUS.done rises only after every byte the transfer delivered has been
// accepted by its DIMM's client port. DMA_COMPLETED counts the bytes of commands that completed without error and were
// handed to the DDR write path (a prefix of the transfer); at done every one of them has been accepted, so it is the
// byte count the transfer left in DDR. A transfer that loses the DDR (comp_reset) ends with bit 22 and
// DMA_COMPLETED 0: writes accepted shortly before comp_reset may or may not reach memory (shell contract).
//
// Host reads: one command outstanding, 128 bytes on 128-byte host boundaries, 64 bytes at a start or an end that is
// not (commands never cross a 128-byte, hence never a 4 KiB, host boundary); the first is presented in the cycle after
// the start, each next one in the cycle its predecessor resolves (the shell takes it as soon as it is ready). The command's frame (128-bit beats) is
// held in a 16-entry staging buffer (MLAB) until the command resolves: a clean command (completion without error,
// full frame) is committed, a failing one is dropped, so only whole clean commands reach DDR. A command is issued only
// when the buffer has room for its whole frame, so dma_rx_ready never drops inside a frame.
//
// Crossing (shell_clk -> comp_clk): committed entries {kind, 128 bits} (START with the DDR line address, DATA, END with
// the transfer's parity) through vulcan_async_m20k_fifo. comp_clk: the DATA words of each 64-byte line fill one half
// of a 1024-bit beat (flat line address bit 0 = upper half), and each beat is written once with burstcount 1 to DIMM
// A (flat X[12] = 0) or B (X[12] = 1) at DIMM byte address {X[31:13], X[11:0]} with the byte enables of its complete
// halves (a 64-byte line alone is a half beat). END is taken once every earlier write was accepted; it sets the
// acknowledgement level to the transfer's parity, which vulcan_sync_level brings back to shell_clk. The parity a
// transfer waits for is the complement of the level at its start, so a lost END (DDR offline) never acknowledges a
// later transfer; the level is reset only by shell_reset (synchronized into comp_clk), never by comp_reset alone.
// ddr_online (shell_clk) is comp_reset deasserted from one comp_clk flip-flop through vulcan_sync_level, as the
// contract's STATUS.ddr_online requires; it also holds the FIFO's write side in reset while the read side is.
module vulcan_host_image_load #(
    parameter int FIFO_AW = 9   // crossing FIFO depth 2^FIFO_AW words of 16 bytes (one M20K column: 5..9)
) (
    // ------------------------------------------------------------------------------------------ shell_clk domain
    input  wire           shell_clk,
    input  wire           shell_reset,      // synchronous, active high
    // SoftReg write bus of the role (writes of indices 16..19 are taken here)
    input  wire           reg_write,
    input  wire  [17:0]   reg_addr,
    input  wire  [63:0]   reg_wdata,
    // read value of indices 16..21 for the role's read mux (combinational from reg_addr; no read side effects)
    output logic          dma_reg_hit,
    output logic [63:0]   dma_reg_rdata,
    input  wire           job_busy,         // the role's job runs: a start is refused
    output wire           dma_busy,         // a transfer runs (the role's STATUS.dma_busy; refuse jobs while high)
    output wire           ddr_online,       // comp_reset deasserted (the role's STATUS.ddr_online)
    // shell DMA stream (host -> DDR reads only; host-bound outputs constant 0)
    output logic          dma_cmd_valid,
    output wire           dma_cmd_write,
    input  wire           dma_cmd_ready,
    output logic [63:0]   dma_cmd_addr,
    output wire  [25:0]   dma_cmd_bytes,
    input  wire           dma_cpl_valid,
    input  wire           dma_cpl_error,
    output logic          dma_cpl_ready,
    input  wire           dma_abort,
    output wire           dma_tx_valid,
    output wire           dma_tx_last,
    input  wire           dma_tx_ready,
    output wire  [127:0]  dma_tx_data,
    output wire  [15:0]   dma_tx_keep,
    input  wire           dma_rx_valid,
    input  wire           dma_rx_last,
    output logic          dma_rx_ready,
    input  wire  [127:0]  dma_rx_data,
    input  wire  [15:0]   dma_rx_keep,
    // ------------------------------------------------------------------------------------------- comp_clk domain
    input  wire           comp_clk,
    input  wire           comp_reset,       // synchronous, active high
    // write-only ddr_stream client ports (vulcan_ddr_share client semantics): DIMM A ...
    output wire           a_read,
    output logic          a_write,
    output wire  [31:0]   a_address,
    output wire  [5:0]    a_burstcount,
    output wire  [127:0]  a_byteenable,
    output wire  [1023:0] a_writedata,
    input  wire           a_ready,
    // ... and DIMM B
    output wire           b_read,
    output logic          b_write,
    output wire  [31:0]   b_address,
    output wire  [5:0]    b_burstcount,
    output wire  [127:0]  b_byteenable,
    output wire  [1023:0] b_writedata,
    input  wire           b_ready
);
    // ---- static parameter check: an illegal FIFO_AW stops elaboration in every tool
    generate
    if (FIFO_AW < 5 || FIFO_AW > 9) begin : g_bad_fifo_aw
        vulcan_host_image_load_illegal_FIFO_AW_must_be_5_to_9 u_bad ();
    end
    endgenerate

    // FIFO word: kind (bits 129:128) and payload
    localparam logic [1:0] K_DATA = 2'd0, K_START = 2'd1, K_END = 2'd2;
    localparam int         W = 130;

    // ======================================================================================== shell_clk domain
    // ---- level crossings (instances below)
    logic c_online, c_ack, shell_rst_q;
    wire  ack_s, srst_c;

    // ---- registers of the host ABI
    logic [63:0] r_host, r_ddr, r_cnt;
    logic        st_busy, st_done;
    logic [5:0]  st_err;                 // DMA_STATUS[23:18]
    logic [22:0] st_completed;           // bytes, <= 4 MiB

    wire wr_host = reg_write && (reg_addr == 18'd16);
    wire wr_ddr  = reg_write && (reg_addr == 18'd17);
    wire wr_cnt  = reg_write && (reg_addr == 18'd18);
    wire wr_ctl  = reg_write && (reg_addr == 18'd19);
    wire ctl_start = wr_ctl && reg_wdata[0];
    wire ctl_clear = wr_ctl && reg_wdata[2];

    always_comb begin
        dma_reg_hit = 1'b1;
        case (reg_addr)
            18'd16:  dma_reg_rdata = r_host;
            18'd17:  dma_reg_rdata = r_ddr;
            18'd18:  dma_reg_rdata = r_cnt;
            18'd19:  dma_reg_rdata = 64'd0;
            18'd20:  dma_reg_rdata = {40'd0, st_err, 16'd0, st_done, st_busy};
            18'd21:  dma_reg_rdata = {41'd0, st_completed};
            default: begin dma_reg_hit = 1'b0; dma_reg_rdata = 64'd0; end
        endcase
    end

    // ---- start check (host_abi.dma_upload geometry; the 4 GiB flat image of host_abi.ddr_image)
    wire [32:0] ddr_end   = {1'b0, r_ddr[31:0]} + {10'd0, r_cnt[22:0]};
    wire        cnt_big   = (r_cnt[63:23] != 41'd0) || (r_cnt[22] && (r_cnt[21:0] != 22'd0));
    wire        bad_geom  = (r_host[5:0] != 6'd0) || (r_ddr[5:0] != 6'd0) || (r_cnt[5:0] != 6'd0) ||
                            (r_cnt == 64'd0) || cnt_big || (r_ddr[63:32] != 32'd0) || (ddr_end > 33'h1_0000_0000);
    wire        to_host   = reg_wdata[1];
    wire        refused   = job_busy || !ddr_online;
    wire        start_go  = ctl_start && !st_busy && !to_host && !bad_geom && !refused;

    // ---- transfer state
    typedef enum logic [1:0] {S_IDLE, S_RUN, S_END, S_ACK} state_t;
    state_t      state;
    logic [63:0] w_host;                 // host address of the next command
    logic [22:0] w_left;                 // bytes not yet requested
    logic        stop;                   // no further command (an error)
    logic        discard;                // the DDR went offline: drop everything of this transfer
    logic        exp_par;                // END parity this transfer waits for
    logic        cmd_big;                // the command (pending or outstanding) is 128 bytes, else 64
    logic        cmd_out;                // a command was accepted and is not resolved
    logic [2:0]  beat_cnt;               // frame beats taken
    logic        frame_done, got_cpl, cmd_bad;

    // staging buffer: 16 entries, pointers mod 32; [sp_r, sp_c) committed, [sp_c, sp_w) the outstanding command
    logic [4:0]  sp_w, sp_c, sp_r;
    logic        fifo_we_q, fifo_wr_rst_q;
    wire         fifo_full;
    wire [W-1:0] stg_rdata;

    // ---- events of this cycle
    wire cmd_fire  = dma_cmd_valid && dma_cmd_ready;
    wire rx_fire   = dma_rx_valid && dma_rx_ready;
    wire cpl_fire  = dma_cpl_valid && dma_cpl_ready;
    wire [2:0] last_idx = cmd_big ? 3'd7 : 3'd3;
    wire at_last   = (beat_cnt == last_idx);
    wire rx_bad    = rx_fire && ((dma_rx_keep != 16'hFFFF) || (dma_rx_last != at_last));
    wire rx_end    = rx_fire && (dma_rx_last || at_last);
    wire cpl_err   = cpl_fire && dma_cpl_error;
    wire running   = (state == S_RUN);
    wire abort_now = running && dma_abort;
    wire offline   = st_busy && !ddr_online;
    wire discard_n = discard || offline;                  // discard is 0 outside a transfer
    wire frame_n   = frame_done || rx_end || cpl_err || abort_now;
    wire cpl_n     = got_cpl || cpl_fire;
    wire bad_n     = cmd_bad || rx_bad || cpl_err || abort_now;
    wire resolve   = cmd_out && cpl_n && frame_n;
    wire commit    = resolve && !bad_n && !discard_n;
    wire stop_n    = stop || rx_bad || cpl_err || abort_now || offline;

    // ---- staging buffer writes: START (start_go), DATA (rx beats), END (S_END)
    wire         end_go   = (state == S_END) && !discard_n && ((sp_w - sp_r) != 5'd16);
    wire         stg_we   = start_go || end_go || (rx_fire && !discard_n);
    logic [W-1:0] stg_wdata;
    always_comb begin
        if (start_go)    stg_wdata = {K_START, 102'd0, r_ddr[31:6]};
        else if (end_go) stg_wdata = {K_END, 127'd0, exp_par};
        else             stg_wdata = {K_DATA, dma_rx_data};
    end
    wire         rd_go    = (sp_r != sp_c) && !fifo_full && !fifo_wr_rst_q && !discard;
    wire [4:0]   sp_w_inc = sp_w + {4'd0, stg_we};
    wire [4:0]   sp_w_n   = discard_n ? 5'd0 : (resolve && !commit) ? sp_c : sp_w_inc;
    wire [4:0]   sp_r_n   = discard_n ? 5'd0 : sp_r + {4'd0, rd_go};
    wire [4:0]   used_n   = sp_w_n - sp_r_n;
    // the next command: issued only with room for its whole frame (8 entries)
    wire         want_cmd = running && !stop_n && (w_left != 23'd0) && (!cmd_out || resolve) && (used_n <= 5'd8);
    // end of the transfer: nothing left to request and no command pending or outstanding (RUN), then END is written
    // and acknowledged; a transfer that lost the DDR ends as soon as its DMA command is drained (no END)
    wire         run_over = running && !dma_cmd_valid && !cmd_out && (stop || w_left == 23'd0);
    wire         finish   = (run_over && discard_n) || ((state == S_END) && discard_n) ||
                            ((state == S_ACK) && (discard_n || (ack_s == exp_par)));

    assign dma_cmd_write = 1'b0;
    assign dma_cmd_bytes = {18'd0, cmd_big, !cmd_big, 6'd0};
    assign dma_tx_valid  = 1'b0;
    assign dma_tx_last   = 1'b0;
    assign dma_tx_data   = 128'd0;
    assign dma_tx_keep   = 16'd0;
    assign dma_busy      = st_busy;

    always_ff @(posedge shell_clk) begin
        if (shell_reset) begin
            r_host <= '0; r_ddr <= '0; r_cnt <= '0;
            st_busy <= 1'b0; st_done <= 1'b0; st_err <= '0; st_completed <= '0;
            state <= S_IDLE; w_host <= '0; w_left <= '0; stop <= 1'b0; discard <= 1'b0; exp_par <= 1'b0;
            cmd_big <= 1'b0; cmd_out <= 1'b0; beat_cnt <= '0; frame_done <= 1'b0; got_cpl <= 1'b0; cmd_bad <= 1'b0;
            dma_cmd_valid <= 1'b0; dma_cmd_addr <= '0; dma_rx_ready <= 1'b0; dma_cpl_ready <= 1'b0;
            sp_w <= '0; sp_c <= '0; sp_r <= '0; fifo_we_q <= 1'b0; fifo_wr_rst_q <= 1'b1;
        end else begin
            fifo_wr_rst_q <= !ddr_online;
            fifo_we_q     <= rd_go;
            sp_w <= sp_w_n;
            sp_r <= sp_r_n;
            if (discard_n)                sp_c <= 5'd0;
            else if (commit)              sp_c <= sp_w_inc;
            else if (start_go || end_go)  sp_c <= sp_c + 5'd1;

            if (wr_host) r_host <= reg_wdata;
            if (wr_ddr)  r_ddr  <= reg_wdata;
            if (wr_cnt)  r_cnt  <= reg_wdata;

            // ---- DMA_CONTROL
            if (wr_ctl && !st_busy) begin
                if (ctl_clear || ctl_start) begin
                    st_done <= 1'b0; st_err <= '0; st_completed <= '0;
                end
                if (ctl_start && !start_go) begin   // refused: every applicable bit
                    st_done   <= 1'b1;
                    st_err[0] <= bad_geom;
                    st_err[3] <= to_host;
                    st_err[4] <= refused;
                end
            end
            if (ctl_start && st_busy) st_err[4] <= 1'b1;
            if (start_go) begin
                st_busy <= 1'b1; state <= S_RUN; w_host <= r_host; w_left <= r_cnt[22:0];
                stop <= 1'b0; discard <= 1'b0; exp_par <= !ack_s;
            end

            // ---- errors of the running transfer
            if (rx_bad)    st_err[5] <= 1'b1;
            if (cpl_err)   st_err[1] <= 1'b1;
            if (abort_now) st_err[2] <= 1'b1;
            if (offline)   st_err[4] <= 1'b1;
            if (st_busy && !finish) begin
                stop    <= stop_n;
                discard <= discard_n;
            end

            // ---- command: raise, hold until accepted (withdrawn only on dma_abort, when the shell takes none)
            if (cmd_fire) begin
                dma_cmd_valid <= 1'b0;
                w_host <= w_host + {56'd0, cmd_big, !cmd_big, 6'd0};
                w_left <= w_left - {15'd0, cmd_big, !cmd_big, 6'd0};
            end else if (dma_cmd_valid) begin
                if (abort_now) dma_cmd_valid <= 1'b0;
            end else if (start_go) begin              // the first read in the start cycle (the buffer is empty)
                dma_cmd_valid <= 1'b1;
                dma_cmd_addr  <= r_host;
                cmd_big       <= !r_host[6] && (r_cnt[22:7] != 16'd0);
            end else if (want_cmd) begin
                dma_cmd_valid <= 1'b1;
                dma_cmd_addr  <= w_host;
                cmd_big       <= !w_host[6] && (w_left[22:7] != 16'd0);
            end

            // ---- the outstanding command: frame, completion, resolution
            if (cmd_fire) begin
                cmd_out <= 1'b1; beat_cnt <= '0; frame_done <= 1'b0; got_cpl <= 1'b0; cmd_bad <= 1'b0;
                dma_rx_ready <= 1'b1; dma_cpl_ready <= 1'b1;
            end else if (cmd_out) begin
                if (rx_fire) beat_cnt <= beat_cnt + 3'd1;
                frame_done <= frame_n;
                got_cpl    <= cpl_n;
                cmd_bad    <= bad_n;
                dma_rx_ready  <= !frame_n && !resolve;
                dma_cpl_ready <= !cpl_n && !resolve;
                if (resolve) begin
                    cmd_out <= 1'b0;
                    if (commit) st_completed <= st_completed + {15'd0, cmd_big, !cmd_big, 6'd0};
                end
            end

            // ---- end of a transfer
            if (finish) begin
                state   <= S_IDLE;
                st_busy <= 1'b0;
                st_done <= 1'b1;
                stop    <= 1'b0;
                discard <= 1'b0;
                if (discard_n) st_completed <= '0;
            end else if (run_over) begin
                state <= S_END;
            end else if (end_go) begin
                state <= S_ACK;
            end
        end
    end

    // ---- staging buffer (MLAB) and the crossing FIFO
    vulcan_mlab_sdp #(.DATA_W(W), .DEPTH(16)) u_stage (
        .clk(shell_clk), .we(stg_we), .waddr(sp_w[3:0]), .wdata(stg_wdata), .raddr(sp_r[3:0]), .rdata_q(stg_rdata)
    );

    wire         f_valid;
    wire [W-1:0] f_data;
    logic        f_ack;
    wire [FIFO_AW:0] fifo_usedw_unused;
    vulcan_async_m20k_fifo #(.DATA_W(W), .ADDR_W(FIFO_AW), .REGISTER_OUTPUT(1'b1)) u_xfifo (
        .wr_clk(shell_clk), .wr_rst(fifo_wr_rst_q), .wr_en(fifo_we_q), .wr_data(stg_rdata), .wr_full(fifo_full),
        .wr_usedw(fifo_usedw_unused),
        .rd_clk(comp_clk), .rd_rst(comp_reset), .rd_ack(f_ack), .rd_valid(f_valid), .rd_data(f_data)
    );

    // ---- level crossings
    vulcan_sync_level #(.STAGES(2)) u_online_sync (
        .dst_clk(shell_clk), .dst_rst(shell_reset), .async_in(c_online), .sync_out(ddr_online));
    vulcan_sync_level #(.STAGES(2)) u_ack_sync (
        .dst_clk(shell_clk), .dst_rst(shell_reset), .async_in(c_ack), .sync_out(ack_s));
    always_ff @(posedge shell_clk) shell_rst_q <= shell_reset;
    vulcan_sync_level #(.STAGES(2)) u_srst_sync (
        .dst_clk(comp_clk), .dst_rst(1'b0), .async_in(shell_rst_q), .sync_out(srst_c));

    // ========================================================================================= comp_clk domain
    logic [25:0]   c_line;              // flat 64-byte line of the next DATA word
    logic [1:0]    c_word;              // its word within the line
    logic          c_lo;                // the lower half of the beat holds a complete line not yet written
    logic [1023:0] c_data;
    logic [127:0]  c_be;
    logic [31:0]   c_addr;
    logic          c_wa, c_wb;          // write pending on A / B

    wire       pend    = c_wa || c_wb;
    wire [1:0] f_kind  = f_data[W-1 -: 2];
    wire       is_data = f_valid && (f_kind == K_DATA);
    wire       is_end  = f_valid && (f_kind == K_END);
    wire       line_end = (c_word == 2'd3);
    // the beat of the current line: flat byte X = {c_line[25:1], 7'b0}; DIMM X[12] = c_line[6]
    wire [31:0] beat_daddr = {1'b0, c_line[25:7], c_line[5:1], 7'd0};
    wire       take_data = is_data && !pend;
    wire       write_hi  = take_data && line_end && c_line[0];          // upper line done: write the beat
    wire       flush_lo  = is_end && !pend && c_lo;                     // END: write the pending lower half
    wire       take_end  = is_end && !pend && !c_lo;

    always_comb f_ack = !pend && f_valid && (f_kind == K_DATA || f_kind == K_START || (f_kind == K_END && !c_lo));

    assign a_read       = 1'b0;
    assign b_read       = 1'b0;
    assign a_address    = c_addr;
    assign b_address    = c_addr;
    assign a_burstcount = 6'd1;
    assign b_burstcount = 6'd1;
    assign a_byteenable = c_be;
    assign b_byteenable = c_be;
    assign a_writedata  = c_data;
    assign b_writedata  = c_data;

    always_ff @(posedge comp_clk) c_online <= !comp_reset;

    always_ff @(posedge comp_clk) begin
        if (srst_c) c_ack <= 1'b0;
        else if (take_end && !comp_reset) c_ack <= f_data[0];
    end

    always_ff @(posedge comp_clk) begin
        if (take_data) c_data[{c_line[0], c_word} * 128 +: 128] <= f_data[127:0];
    end

    always_ff @(posedge comp_clk) begin
        if (comp_reset) begin
            c_line <= '0; c_word <= '0; c_lo <= 1'b0; c_be <= '0; c_addr <= '0; c_wa <= 1'b0; c_wb <= 1'b0;
        end else begin
            if ((c_wa && a_ready) || (c_wb && b_ready)) begin
                c_wa <= 1'b0;
                c_wb <= 1'b0;
            end
            if (f_valid && !pend && f_kind == K_START) begin
                c_line <= f_data[25:0]; c_word <= '0; c_lo <= 1'b0;
            end
            if (take_data) begin
                c_word <= c_word + 2'd1;
                if (line_end) begin
                    c_line <= c_line + 26'd1;
                    if (!c_line[0]) c_lo <= 1'b1;
                end
            end
            if (write_hi || flush_lo) begin
                c_addr <= beat_daddr;
                c_be   <= {{64{write_hi}}, {64{c_lo}}};
                c_wa   <= !c_line[6];
                c_wb   <= c_line[6];
                c_lo   <= 1'b0;
            end
        end
    end
    assign a_write = c_wa;
    assign b_write = c_wb;

    wire unused_ok = dma_tx_ready;   // host-bound DMA is the shell's
endmodule
