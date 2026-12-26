`timescale 1ns/1ps
// dotprod_role: DDR streaming int16 dot-product engine for the LongsPeak ddr_stream shell (host ABI
// vulcan-ddr-host-abi/v2). spec/architecture.md is the architecture; notes/design.md the micro-architecture.
//   shell_clk: the register file (section 3), the start checks (section 6), the DMA loader's shell side.
//   comp_clk:  the job engine (dotprod_engine), the loader's DDR side, one vulcan_ddr_share per DIMM
//              (client 0 the loader's writes, client 1 the engine's reads and its result write).
//   Crossings: the command and the result through async_mailbox (section 4); the loader's own (its async FIFO and
//   level synchronizers). Nothing else crosses.
module dotprod_role (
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
    localparam logic [31:0] ROLE_ID      = 32'hD071_0016;
    localparam logic [31:0] ROLE_VERSION = 32'h0001_0000;

    localparam logic [17:0] IDX_MAGIC = 18'd0, IDX_ABI = 18'd1, IDX_CONTROL = 18'd2, IDX_STATUS = 18'd3,
                            IDX_STAGE_ADDR = 18'd4, IDX_STAGE_DATA = 18'd5, IDX_JOB_CYCLES = 18'd7,
                            IDX_REJECT = 18'd8, IDX_STARTED = 18'd9, IDX_DONE = 18'd10, IDX_A_BEATS = 18'd12,
                            IDX_B_BEATS = 18'd13, IDX_REFUSED = 18'd14, IDX_DIAG0 = 18'd24, IDX_DIAG1 = 18'd25,
                            IDX_DIAG2 = 18'd26, IDX_DIAG3 = 18'd27, IDX_DIAG4 = 18'd28, IDX_DIAG5 = 18'd29,
                            IDX_JOB_A = 18'd32, IDX_JOB_B = 18'd33, IDX_JOB_N = 18'd34, IDX_JOB_R = 18'd35;
    localparam logic [63:0] N_MAX = 64'd8388608;

    // ============================================================================================ shell_clk
    logic [63:0] mb_a, mb_b, mb_n, mb_r;              // mailbox words 0..3
    logic [63:0] stage_addr;
    logic        st_busy, st_done, st_rej;
    logic [10:0] rej_cause;
    logic [63:0] jobs_started, jobs_done, starts_refused;
    logic [47:0] r_cycles;
    logic [31:0] r_abeats, r_bbeats;
    logic [63:0] r_dot, r_suma, r_cnt;                // mailbox words 4..6
    logic [31:0] r_diag [0:5];

    wire         dma_busy, ddr_online;
    wire         dma_reg_hit;
    wire  [63:0] dma_reg_rdata;

    wire         cmd_src_ready;
    wire         res_dst_valid;
    wire [495:0] res_dst_data;

    // ---- the start checks (section 3, REJECT_CAUSE; over the mailbox words as they stand at this edge)
    wire         wr_ctl    = reg_write && (reg_addr == IDX_CONTROL);
    wire         ctl_start = wr_ctl && reg_wdata[0];
    wire         ctl_clear = wr_ctl && reg_wdata[1];

    wire         n_zero = (mb_n == 64'd0);
    wire         n_big  = (mb_n > N_MAX);
    wire         n_ok   = !n_zero && !n_big;
    wire [18:0]  nb_w   = 19'(({1'b0, mb_n[23:0]} + 25'd63) >> 6);    // ceil(N/64), for a valid N (<= 2^17)
    wire [33:0]  a_top  = {2'b0, mb_a[31:0]} + {8'd0, nb_w, 7'd0};
    wire [33:0]  b_top  = {2'b0, mb_b[31:0]} + {8'd0, nb_w, 7'd0};
    wire [33:0]  r_top  = {2'b0, mb_r[31:0]} + 34'd128;
    localparam logic [33:0] TOP4G = 34'h1_0000_0000;

    logic [10:0] cause;
    always_comb begin
        cause     = '0;
        cause[0]  = n_zero;
        cause[1]  = n_big;
        cause[2]  = (mb_a[6:0] != 7'd0);
        cause[3]  = (mb_b[6:0] != 7'd0);
        cause[4]  = (mb_r[6:0] != 7'd0);
        cause[5]  = (mb_a[63:32] != 32'd0) || (n_ok && (a_top > TOP4G));
        cause[6]  = (mb_b[63:32] != 32'd0) || (n_ok && (b_top > TOP4G));
        cause[7]  = (mb_r[63:32] != 32'd0) || (r_top > TOP4G);
        // the command mailbox is always ready when no job is busy (its acknowledgment returns long before the
        // job's result does); its term only covers the cycles right after reset
        cause[8]  = st_busy || !cmd_src_ready;
        cause[9]  = dma_busy;
        cause[10] = !ddr_online;
    end
    wire start_ok  = ctl_start && (cause == 11'd0);
    wire start_bad = ctl_start && (cause != 11'd0);
    wire res_take  = res_dst_valid;                   // dst_ready = 1: taken at the first edge it is valid

    wire [98:0] cmd_word = {mb_a[31:7], mb_b[31:7], mb_r[31:7], mb_n[23:0]};

    // ---- register writes, CONTROL, the result's arrival
    wire stage_lo4 = (stage_addr[63:2] == 62'd0);     // STAGE_ADDR 0..3
    always_ff @(posedge shell_clk) begin
        if (shell_reset) begin
            mb_a <= '0; mb_b <= '0; mb_n <= '0; mb_r <= '0;
            stage_addr <= '0;
            st_busy <= 1'b0; st_done <= 1'b0; st_rej <= 1'b0; rej_cause <= '0;
            jobs_started <= '0; jobs_done <= '0; starts_refused <= '0;
            r_cycles <= '0; r_abeats <= '0; r_bbeats <= '0; r_dot <= '0; r_suma <= '0; r_cnt <= '0;
            r_diag[0] <= '0; r_diag[1] <= '0; r_diag[2] <= '0; r_diag[3] <= '0; r_diag[4] <= '0; r_diag[5] <= '0;
        end else begin
            if (reg_write && (reg_addr == IDX_STAGE_ADDR)) stage_addr <= reg_wdata;
            if (reg_write && (reg_addr == IDX_STAGE_DATA)) begin
                if (stage_lo4) begin
                    case (stage_addr[1:0])
                        2'd0: mb_a <= reg_wdata;
                        2'd1: mb_b <= reg_wdata;
                        2'd2: mb_n <= reg_wdata;
                        default: mb_r <= reg_wdata;
                    endcase
                end
                stage_addr <= stage_addr + 64'd1;
            end
            if (reg_read && (reg_addr == IDX_STAGE_DATA)) stage_addr <= stage_addr + 64'd1;
            // registers 32..35: the same storage as mailbox words 0..3 (STAGE_ADDR unchanged)
            if (reg_write && (reg_addr == IDX_JOB_A)) mb_a <= reg_wdata;
            if (reg_write && (reg_addr == IDX_JOB_B)) mb_b <= reg_wdata;
            if (reg_write && (reg_addr == IDX_JOB_N)) mb_n <= reg_wdata;
            if (reg_write && (reg_addr == IDX_JOB_R)) mb_r <= reg_wdata;

            // CONTROL: clear first, then the start
            if (ctl_clear) begin
                st_done <= 1'b0;
                st_rej  <= 1'b0;
            end
            if (start_ok) begin
                st_busy      <= 1'b1;
                st_done      <= 1'b0;
                st_rej       <= 1'b0;
                jobs_started <= jobs_started + 64'd1;
            end
            if (start_bad) begin
                st_rej         <= 1'b1;
                rej_cause      <= cause;
                starts_refused <= starts_refused + 64'd1;
            end

            // the result word (section 4): everything at the edge it is taken
            if (res_take && st_busy) begin
                r_cycles  <= res_dst_data[47:0];
                r_abeats  <= res_dst_data[79:48];
                r_bbeats  <= res_dst_data[111:80];
                r_dot     <= res_dst_data[175:112];
                r_suma    <= res_dst_data[239:176];
                r_cnt     <= res_dst_data[303:240];
                r_diag[0] <= res_dst_data[335:304];
                r_diag[1] <= res_dst_data[367:336];
                r_diag[2] <= res_dst_data[399:368];
                r_diag[3] <= res_dst_data[431:400];
                r_diag[4] <= res_dst_data[463:432];
                r_diag[5] <= res_dst_data[495:464];
                st_done   <= 1'b1;
                st_busy   <= 1'b0;
                jobs_done <= jobs_done + 64'd1;
            end else if (st_busy && !ddr_online) begin
                st_busy <= 1'b0;                      // comp_reset during a job: the job is lost
            end
        end
    end

    // ---- register reads: latency 1 (the value registered at the edge that samples reg_read)
    wire [63:0] status_w = {59'd0, ddr_online, st_rej, dma_busy, st_done, st_busy};
    logic [63:0] stage_rd;
    always_comb begin
        stage_rd = 64'd0;
        if (stage_addr[63:3] == 61'd0) begin
            case (stage_addr[2:0])
                3'd0: stage_rd = mb_a;
                3'd1: stage_rd = mb_b;
                3'd2: stage_rd = mb_n;
                3'd3: stage_rd = mb_r;
                3'd4: stage_rd = r_dot;
                3'd5: stage_rd = r_suma;
                3'd6: stage_rd = r_cnt;
                default: stage_rd = 64'd0;
            endcase
        end
    end

    logic [63:0] rd_mux;
    always_comb begin
        case (reg_addr)
            IDX_MAGIC:      rd_mux = {32'd0, ROLE_ID};
            IDX_ABI:        rd_mux = 64'd2;
            IDX_CONTROL:    rd_mux = 64'd0;
            IDX_STATUS:     rd_mux = status_w;
            IDX_STAGE_ADDR: rd_mux = stage_addr;
            IDX_STAGE_DATA: rd_mux = stage_rd;
            IDX_JOB_CYCLES: rd_mux = {16'd0, r_cycles};
            IDX_REJECT:     rd_mux = {53'd0, rej_cause};
            IDX_STARTED:    rd_mux = jobs_started;
            IDX_DONE:       rd_mux = jobs_done;
            IDX_A_BEATS:    rd_mux = {32'd0, r_abeats};
            IDX_B_BEATS:    rd_mux = {32'd0, r_bbeats};
            IDX_REFUSED:    rd_mux = starts_refused;
            IDX_DIAG0:      rd_mux = {32'd0, r_diag[0]};
            IDX_DIAG1:      rd_mux = {32'd0, r_diag[1]};
            IDX_DIAG2:      rd_mux = {32'd0, r_diag[2]};
            IDX_DIAG3:      rd_mux = {32'd0, r_diag[3]};
            IDX_DIAG4:      rd_mux = {32'd0, r_diag[4]};
            IDX_DIAG5:      rd_mux = {32'd0, r_diag[5]};
            IDX_JOB_A:      rd_mux = mb_a;
            IDX_JOB_B:      rd_mux = mb_b;
            IDX_JOB_N:      rd_mux = mb_n;
            IDX_JOB_R:      rd_mux = mb_r;
            default:        rd_mux = dma_reg_hit ? dma_reg_rdata : 64'd0;
        endcase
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

    assign role_id      = ROLE_ID;
    assign role_version = ROLE_VERSION;
    assign role_status  = {27'd0, ddr_online, st_rej, dma_busy, st_done, st_busy};

    // ============================================================================================ crossings
    wire        mb_rst_n = !shell_reset;   // comp_reset is asserted whenever shell_reset is (the shell's)
    wire        cmd_dst_valid, cmd_dst_ready;
    wire [98:0] cmd_dst_data;
    async_mailbox #(.WIDTH(99)) u_cmd_mb (
        .rst_n(mb_rst_n),
        .src_clk(shell_clk), .src_valid(start_ok), .src_ready(cmd_src_ready), .src_data(cmd_word),
        .dst_clk(comp_clk), .dst_valid(cmd_dst_valid), .dst_ready(cmd_dst_ready), .dst_data(cmd_dst_data)
    );

    wire         res_src_valid, res_src_ready;
    wire [495:0] res_src_data;
    async_mailbox #(.WIDTH(496)) u_res_mb (
        .rst_n(mb_rst_n),
        .src_clk(comp_clk), .src_valid(res_src_valid), .src_ready(res_src_ready), .src_data(res_src_data),
        .dst_clk(shell_clk), .dst_valid(res_dst_valid), .dst_ready(1'b1), .dst_data(res_dst_data)
    );

    // ============================================================================================ comp_clk
    // the DMA loader (host ABI registers 16..21)
    wire          ld_a_read, ld_a_write, ld_b_read, ld_b_write, ld_a_ready, ld_b_ready;
    wire [31:0]   ld_a_address, ld_b_address;
    wire [5:0]    ld_a_burst, ld_b_burst;
    wire [127:0]  ld_a_be, ld_b_be;
    wire [1023:0] ld_a_wdata, ld_b_wdata;
    vulcan_host_image_load #(.FIFO_AW(9)) u_loader (
        .shell_clk(shell_clk), .shell_reset(shell_reset),
        .reg_write(reg_write), .reg_addr(reg_addr), .reg_wdata(reg_wdata),
        .dma_reg_hit(dma_reg_hit), .dma_reg_rdata(dma_reg_rdata),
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
        .a_read(ld_a_read), .a_write(ld_a_write), .a_address(ld_a_address), .a_burstcount(ld_a_burst),
        .a_byteenable(ld_a_be), .a_writedata(ld_a_wdata), .a_ready(ld_a_ready),
        .b_read(ld_b_read), .b_write(ld_b_write), .b_address(ld_b_address), .b_burstcount(ld_b_burst),
        .b_byteenable(ld_b_be), .b_writedata(ld_b_wdata), .b_ready(ld_b_ready)
    );

    // the job engine
    wire          en_a_read, en_a_write, en_b_read, en_b_write, en_a_ready, en_b_ready;
    wire [31:0]   en_a_address, en_b_address;
    wire [5:0]    en_a_burst, en_b_burst;
    wire [127:0]  en_a_be, en_b_be;
    wire [1023:0] en_a_wdata, en_b_wdata;
    wire [1023:0] sh_a_rdata, sh_b_rdata;
    wire [1:0]    sh_a_rdv, sh_b_rdv;
    wire          en_cmd_ready;
    assign cmd_dst_ready = comp_reset || en_cmd_ready;   // a command arriving while the DDR is in reset is dropped

    dotprod_engine u_engine (
        .clk(comp_clk), .rst(comp_reset),
        .cmd_valid(cmd_dst_valid), .cmd_ready(en_cmd_ready), .cmd_data(cmd_dst_data),
        .res_valid(res_src_valid), .res_ready(res_src_ready), .res_data(res_src_data),
        .ca_read(en_a_read), .ca_write(en_a_write), .ca_address(en_a_address), .ca_burstcount(en_a_burst),
        .ca_byteenable(en_a_be), .ca_writedata(en_a_wdata), .ca_ready(en_a_ready),
        .ca_readdata(sh_a_rdata), .ca_readdatavalid(sh_a_rdv[1]),
        .cb_read(en_b_read), .cb_write(en_b_write), .cb_address(en_b_address), .cb_burstcount(en_b_burst),
        .cb_byteenable(en_b_be), .cb_writedata(en_b_wdata), .cb_ready(en_b_ready),
        .cb_readdata(sh_b_rdata), .cb_readdatavalid(sh_b_rdv[1]),
        .pa_read(amm_a_read), .pa_write(amm_a_write), .pa_ready(amm_a_ready), .pa_burstcount(amm_a_burstcount),
        .pa_readdatavalid(amm_a_readdatavalid),
        .pb_read(amm_b_read), .pb_write(amm_b_write), .pb_ready(amm_b_ready), .pb_burstcount(amm_b_burstcount),
        .pb_readdatavalid(amm_b_readdatavalid)
    );

    // one vulcan_ddr_share per DIMM: client 0 the loader (writes), client 1 the engine (reads, the result write)
    localparam logic [127:0] SHARE_MAX_OUT = {96'd0, 16'd1024, 16'd128};
    wire [127:0] sa_c0, sa_c1, sa_c2, sa_c3, sb_c0, sb_c1, sb_c2, sb_c3;   // ddr_share's counters: unused
    wire [31:0]  sa_mo, sb_mo;
    wire [1:0]   sa_ready, sb_ready;
    assign ld_a_ready = sa_ready[0];
    assign en_a_ready = sa_ready[1];
    assign ld_b_ready = sb_ready[0];
    assign en_b_ready = sb_ready[1];

    vulcan_ddr_share #(.N(2), .WR_MASK(8'h03), .PRIO(8'h00), .MAX_OUT(SHARE_MAX_OUT), .LAT_BEATS(64), .RTE_AW(7))
    u_share_a (
        .clk(comp_clk), .rst(comp_reset),
        .c_read({en_a_read, ld_a_read}), .c_write({en_a_write, ld_a_write}),
        .c_address({en_a_address, ld_a_address}), .c_burstcount({en_a_burst, ld_a_burst}),
        .c_byteenable({en_a_be, ld_a_be}), .c_writedata({en_a_wdata, ld_a_wdata}),
        .c_ready(sa_ready), .c_readdata(sh_a_rdata), .c_readdatavalid(sh_a_rdv),
        .cnt_rd_beats(sa_c0), .cnt_wr_beats(sa_c1), .cnt_rd_cmds(sa_c2),
        .cnt_wait(sa_c3), .cnt_max_out(sa_mo),
        .amm_ready(amm_a_ready), .amm_read(amm_a_read), .amm_write(amm_a_write), .amm_address(amm_a_address),
        .amm_burstcount(amm_a_burstcount), .amm_byteenable(amm_a_byteenable), .amm_writedata(amm_a_writedata),
        .amm_readdata(amm_a_readdata), .amm_readdatavalid(amm_a_readdatavalid)
    );
    vulcan_ddr_share #(.N(2), .WR_MASK(8'h03), .PRIO(8'h00), .MAX_OUT(SHARE_MAX_OUT), .LAT_BEATS(64), .RTE_AW(7))
    u_share_b (
        .clk(comp_clk), .rst(comp_reset),
        .c_read({en_b_read, ld_b_read}), .c_write({en_b_write, ld_b_write}),
        .c_address({en_b_address, ld_b_address}), .c_burstcount({en_b_burst, ld_b_burst}),
        .c_byteenable({en_b_be, ld_b_be}), .c_writedata({en_b_wdata, ld_b_wdata}),
        .c_ready(sb_ready), .c_readdata(sh_b_rdata), .c_readdatavalid(sh_b_rdv),
        .cnt_rd_beats(sb_c0), .cnt_wr_beats(sb_c1), .cnt_rd_cmds(sb_c2),
        .cnt_wait(sb_c3), .cnt_max_out(sb_mo),
        .amm_ready(amm_b_ready), .amm_read(amm_b_read), .amm_write(amm_b_write), .amm_address(amm_b_address),
        .amm_burstcount(amm_b_burstcount), .amm_byteenable(amm_b_byteenable), .amm_writedata(amm_b_writedata),
        .amm_readdata(amm_b_readdata), .amm_readdatavalid(amm_b_readdatavalid)
    );
endmodule
