`timescale 1ns/1ps
// Vulcan CDC and RAM library: single-bit and pulse clock-domain-crossing synchronizers, simple dual-port RAMs for
// small (MLAB-class) and block (M20K-class) memory with the register stages a 200 MHz (comp_clk) or 266.67 MHz (EMIF
// clock) design needs, a dual-clock Gray-pointer FIFO whose read side sustains one word per read clock, a valid/ready
// register slice and a pipelined 64-bit counter.

// Tools: every memory is inferred from plain arrays, the same RTL on every tool; no vendor primitive is instantiated.
// The attributes are hints a tool that does not know them ignores: ramstyle (the memory kind; no_rw_check: a
// mixed-port read of the word written at the same edge may return undefined data, as the block RAMs do in their
// DONT_CARE mode, so synthesis adds no bypass logic), preserve / dont_merge and altera_attribute (register
// duplication and synchronizer identification). The read of a block RAM is registered twice (the block's address
// register, then its output register), so synthesis maps both into the block. Simulation (VULCAN_RAM_SIM: Verilator
// or Icarus, or defined by the caller) adds checks only, after the read that synthesis sees (so that read is the one
// simulated): a mixed-port read-during-write collision never returns a defined word silently (vulcan_m20k_sdp,
// below).
// Clock-domain crossings: vulcan_cdc_bit_sync, vulcan_cdc_toggle_sync and the FIFO's Gray-pointer synchronizers carry
// SYNCHRONIZER_IDENTIFICATION / PRESERVE attributes; the FIFO's pointer registers keep the names (wr_gray ->
// wr_gray_sync1, rd_gray -> rd_gray_sync1) that the platform SDC constrains. The first stage of every synchronizer
// (sync_s1_q, meta_q, wr_gray_sync1, rd_gray_sync1) has no reset, no enable and no logic in front of its D input: the
// source register (or async_in) drives it directly, so the net that set_net_delay / set_max_skew bound exists in the
// netlist. A synchronous reset there is a multiplexer that synthesis may build in a LUT, and the constraint then
// matches no net (the crossing goes unconstrained). Only the later stages are reset.

module vulcan_cdc_bit_sync #(
    parameter int STAGES = 2
) (
    input  wire dst_clk,
    input  wire dst_rst,
    input  wire async_in,
    output wire sync_out
);
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS; -name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic sync_s1_q;
    localparam int S2_W = (STAGES > 2) ? (STAGES - 1) : 1;   // flops after the first stage
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS; -name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic [S2_W-1:0] sync_s2_q;

    // First stage: no reset, async_in straight to D (see the file header).
    always_ff @(posedge dst_clk) begin
        sync_s1_q <= async_in;
    end

    always_ff @(posedge dst_clk) begin
        if (dst_rst) begin
            sync_s2_q <= '0;
        end else begin
            sync_s2_q <= S2_W'({sync_s2_q, sync_s1_q});   // shift towards the MSB
        end
    end
    assign sync_out = sync_s2_q[S2_W-1];
endmodule

module vulcan_cdc_toggle_sync (
    input  wire src_clk,
    input  wire src_rst,
    input  wire src_pulse,
    input  wire dst_clk,
    input  wire dst_rst,
    output wire dst_pulse
);
    (* altera_attribute = "-name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic src_tog_q;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS; -name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic meta_q, sync_q, prev_q;

    always_ff @(posedge src_clk) begin
        if (src_rst) src_tog_q <= 1'b0;
        else if (src_pulse) src_tog_q <= ~src_tog_q;
    end

    // First stage: no reset, src_tog_q straight to D (see the file header).
    always_ff @(posedge dst_clk) begin
        meta_q <= src_tog_q;
    end

    always_ff @(posedge dst_clk) begin
        if (dst_rst) begin
            sync_q <= 1'b0;
            prev_q <= 1'b0;
        end else begin
            sync_q <= meta_q;
            prev_q <= sync_q;
        end
    end
    assign dst_pulse = sync_q ^ prev_q;
endmodule

module vulcan_mlab_sdp #(
    parameter int DATA_W = 64,
    parameter int DEPTH  = 32,
    parameter int ADDR_W = (DEPTH <= 2) ? 1 : $clog2(DEPTH)
) (
    input  wire               clk,
    input  wire               we,
    input  wire  [ADDR_W-1:0] waddr,
    input  wire  [DATA_W-1:0] wdata,
    input  wire  [ADDR_W-1:0] raddr,
    output logic [DATA_W-1:0] rdata_q
);
    (* ramstyle = "MLAB, no_rw_check" *)
    logic [DATA_W-1:0] mlab_mem [0:DEPTH-1];

    always_ff @(posedge clk) begin
        if (we) begin
            mlab_mem[waddr] <= wdata;
        end
        rdata_q <= mlab_mem[raddr];
    end
endmodule

// One column of vulcan_m20k_sdp: the array in the single-clock simple dual-port template, written through the write
// port and read through the block's address register (q, one edge after ra); the caller has the registers around
// it. The array is declared at module scope: Quartus 17.1 synthesizes an array declared in a generate block far more
// slowly and with far more memory (512 x 8192 bits: 27 minutes against 49 seconds), and infers it with old-data
// mixed-port read-during-write, the ramstyle's no_rw_check not applied.
module vulcan_m20k_col #(
    parameter int W     = 32,
    parameter int DEPTH = 512,
    parameter int AW    = 9
) (
    input  wire           clk,
    input  wire           we,
    input  wire  [AW-1:0] wa,
    input  wire  [W-1:0]  wd,
    input  wire  [AW-1:0] ra,
    output logic [W-1:0]  q
);
    (* ramstyle = "M20K, no_rw_check" *) logic [W-1:0] mem [0:DEPTH-1];
    always_ff @(posedge clk) begin
        if (we) mem[wa] <= wd;
        q <= mem[ra];
    end
endmodule

module vulcan_m20k_sdp #(
    parameter int DATA_W     = 64,
    parameter int DEPTH      = 512,
    parameter bit EXT_PIPE   = 1'b1,
    parameter bit RADDR_PIPE = 1'b0,
    parameter bit WRITE_PIPE = 1'b0,
    parameter int ADDR_W     = (DEPTH <= 2) ? 1 : $clog2(DEPTH)
) (
    input  wire               clk,
    input  wire               we,
    input  wire  [ADDR_W-1:0] waddr,
    input  wire  [DATA_W-1:0] wdata,
    input  wire  [ADDR_W-1:0] raddr,
    output logic [DATA_W-1:0] rdata_q
);
    // Read-during-write. A read that samples the address the write port writes at the same edge (we_r && waddr_r
    // == eff_raddr: a collision) returns undefined data on the device (no_rw_check: the block's DONT_CARE mode;
    // deterministic for given data and placement, but unknown). In simulation (VULCAN_RAM_SIM) every collision is
    // detected and never returns a defined word silently; one define selects how:
    //   (none)               the read takes the poison word (32'hDEAD_C0DE repeated, the low DATA_W bits): a design
    //                        that consumes it computes visibly wrong data, one that discards it (an idle or
    //                        speculative read) is unaffected;
    //   VULCAN_RDW_FATAL     the first collision stops the simulation ($fatal: instance, time, address): for a design
    //                        that claims it never reads a word in the cycle it is written;
    //   VULCAN_RDW_OLD_DATA  the read takes the old word: diagnosis only (a result that differs from the default's
    //                        depends on a collision), never evidence of the device.
    // Each instance counts its collisions (rdw_count, rdw_first_t: the time of the first); with VULCAN_RDW_REPORT an
    // instance that had any prints `VULCAN_RDW_COLLISIONS <instance> n=<count> first_t=<time>` at the end of the
    // simulation (a final block: nothing is printed while it runs). Synthesis and front ends see none of this.
`ifndef VULCAN_RAM_SIM
`ifdef verilator
`define VULCAN_RAM_SIM
`elsif __ICARUS__
`define VULCAN_RAM_SIM
`endif
`endif
    // 32-bit column slices: each slice is its own array (vulcan_m20k_col) with its own (dont_merge) write and
    // read-address registers, so a wide word never needs one register to fan out to every block of the word.
    localparam int SLICE_MAX_W = 32;
    localparam int N_SLICES    = (DATA_W + SLICE_MAX_W - 1) / SLICE_MAX_W;
    wire [DATA_W-1:0] m20k_dout;
    genvar sl;
    generate
        for (sl = 0; sl < N_SLICES; sl = sl + 1) begin : g_col
            localparam int LO = sl * SLICE_MAX_W;
            localparam int SW = ((DATA_W - LO) > SLICE_MAX_W) ? SLICE_MAX_W : (DATA_W - LO);

            (* preserve, dont_merge *) logic              sl_we_s0, sl_we_r;
            (* preserve, dont_merge *) logic [ADDR_W-1:0] sl_waddr_s0, sl_waddr_r;
            (* preserve, dont_merge *) logic [ADDR_W-1:0] sl_raddr_r;
            (* altera_attribute = "-name AUTO_SHIFT_REGISTER_RECOGNITION OFF; -name DONT_MERGE_REGISTER ON" *)
            logic [SW-1:0] sl_wdata_s0, sl_wdata_r;
            wire  [ADDR_W-1:0] sl_eff_raddr = RADDR_PIPE ? sl_raddr_r : raddr;
            logic [SW-1:0] sl_rd_s1, sl_dout;   // the array read (address register), the output register
            vulcan_m20k_col #(.W(SW), .DEPTH(DEPTH), .AW(ADDR_W)) u_col (.clk(clk), .we(sl_we_r), .wa(sl_waddr_r),
                .wd(sl_wdata_r), .ra(sl_eff_raddr), .q(sl_rd_s1));
`ifdef VULCAN_RAM_SIM
            localparam logic [SW-1:0] RDW_POISON = SW'(32'hDEAD_C0DE);
            wire rdw_hit = sl_we_r && (sl_waddr_r == sl_eff_raddr);
`ifdef VULCAN_RDW_OLD_DATA
            wire rdw_poison = 1'b0;
`else
            wire rdw_poison = rdw_hit;
`endif
            logic rdw_poison_q;   // the read sampled at the last edge collided
            always @(posedge clk) rdw_poison_q <= rdw_poison;
            if (sl == 0) begin : g_rdw
                logic [63:0] rdw_count   = 64'd0;
                logic [63:0] rdw_first_t = 64'd0;
                always @(posedge clk) begin
                    if (rdw_hit) begin
`ifdef VULCAN_RDW_FATAL
                        $fatal(1, "VULCAN_RDW_COLLISION %m t=%0t addr=%0d: the array read samples the word written at the same edge (mixed-port read-during-write DONT_CARE: undefined data on the device)",
                               $time, sl_eff_raddr);
`endif
                        if (rdw_count == 64'd0) rdw_first_t <= 64'($time);
                        rdw_count <= rdw_count + 64'd1;
                    end
                end
`ifdef VULCAN_RDW_REPORT
                final if (rdw_count != 64'd0)
                    $display("VULCAN_RDW_COLLISIONS %m n=%0d first_t=%0d", rdw_count, rdw_first_t);
`endif
            end
`endif

            always_ff @(posedge clk) begin
                sl_we_s0    <= we;
                sl_waddr_s0 <= waddr;
                sl_wdata_s0 <= wdata[LO +: SW];
                sl_we_r     <= WRITE_PIPE ? sl_we_s0    : we;
                sl_waddr_r  <= WRITE_PIPE ? sl_waddr_s0 : waddr;
                sl_wdata_r  <= WRITE_PIPE ? sl_wdata_s0 : wdata[LO +: SW];
                sl_raddr_r  <= raddr;
                sl_dout     <= sl_rd_s1;
`ifdef VULCAN_RAM_SIM
                if (rdw_poison_q) sl_dout <= RDW_POISON;
`endif
            end
            assign m20k_dout[LO +: SW] = sl_dout;
        end
    endgenerate

    generate
        if (EXT_PIPE) begin : g_ext_hop
            always_ff @(posedge clk) begin
                rdata_q <= m20k_dout;
            end
        end else begin : g_direct
            assign rdata_q = m20k_dout;
        end
    endgenerate
endmodule

// Dual-clock FIFO: binary + Gray pointers, 2-flop Gray synchronizers each way, true dual-clock M20K (write port on
// wr_clk; address register, and with REGISTER_OUTPUT the output register, on rd_clk), and a full-rate read side.
//   Write side (wr_clk): one word per cycle. A write is dropped only when the RAM is physically full (2^ADDR_W words).
//     wr_full is a registered almost-full: occupancy >= 2^ADDR_W - 8 (ADDR_W >= 4; 2^ADDR_W - 1 otherwise); a writer
//     that stops in the cycle after wr_full rises never loses a word. wr_usedw = words in the RAM as the write side
//     sees them (reads reach it through the Gray synchronizer, so it is >= the true count).
//   Read side (rd_clk), show-ahead: rd_valid = 1 means rd_data is the oldest word; rd_ack with rd_valid consumes it,
//     and the next word (if any) is on rd_data in the following cycle. Words are popped from the RAM one per rd_clk
//     into a PF_DEPTH-entry prefetch buffer (PF_DEPTH = 4 with REGISTER_OUTPUT, 3 without = the credit loop: take ->
//     credit -> pop -> RAM read -> buffer). A pop needs a non-empty FIFO and a free credit (buffer entries plus words
//     in the RAM read pipeline < PF_DEPTH); it depends on registered state only, so there is no path from rd_ack to
//     the RAM address or the pointers.
//   Sustained rate: 1 word per rd_clk cycle with rd_ack held high (rd_valid stays 1 while words keep arriving); when
//     wr_clk is slower, the write rate.
//   First-word latency: a word accepted at wr_clk edge W is on rd_data with rd_valid = 1 after the 5th rd_clk edge
//     after W (REGISTER_OUTPUT = 1; 4th with REGISTER_OUTPUT = 0): 2 Gray-sync edges, the M20K read (address and
//     output register: 2 edges; 1 without the output register), the buffer write; plus 0..1 rd_clk edge when the
//     synchronizer resolves late.
//   Storage: 2^ADDR_W words in the M20K plus up to PF_DEPTH words in the prefetch buffer (rd_clk registers).
//   Reset: assert wr_rst and rd_rst together, each for >= 3 cycles of its clock; both sides come out empty. The first
//     Gray-synchronizer stages are not reset (they follow the other side's pointer, which is reset); the second
//     stages are.
module vulcan_async_m20k_fifo #(
    parameter int DATA_W          = 512,
    parameter int ADDR_W          = 9,
    parameter bit REGISTER_OUTPUT = 1'b1
) (
    input  wire              wr_clk,
    input  wire              wr_rst,
    input  wire              wr_en,
    input  wire [DATA_W-1:0] wr_data,
    output wire              wr_full,
    output wire [ADDR_W:0]   wr_usedw,

    input  wire              rd_clk,
    input  wire              rd_rst,
    input  wire              rd_ack,
    output logic             rd_valid,
    output logic [DATA_W-1:0] rd_data
);
    localparam int DEPTH = 1 << ADDR_W;

    (* altera_attribute = "-name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic [ADDR_W:0] wr_bin, wr_gray;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS; -name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic [ADDR_W:0] rd_gray_sync1, rd_gray_sync2;

    (* altera_attribute = "-name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic [ADDR_W:0] rd_bin, rd_gray;
    (* altera_attribute = "-name SYNCHRONIZER_IDENTIFICATION FORCED_IF_ASYNCHRONOUS; -name DONT_MERGE_REGISTER ON; -name PRESERVE_REGISTER ON" *)
    logic [ADDR_W:0] wr_gray_sync1, wr_gray_sync2;

    function automatic logic [ADDR_W:0] bin2gray(input logic [ADDR_W:0] b);
        bin2gray = b ^ (b >> 1);
    endfunction

    function automatic logic [ADDR_W:0] gray2bin(input logic [ADDR_W:0] g);
        logic [ADDR_W:0] b;
        for (int i = 0; i <= ADDR_W; i++) begin
            b[i] = ^(g >> i);
        end
        gray2bin = b;
    endfunction

    localparam int              AF_MARGIN          = (ADDR_W >= 4) ? 8 : 1;
    localparam logic [ADDR_W:0] FULL_COUNT         = {1'b1, {ADDR_W{1'b0}}};
    localparam logic [ADDR_W:0] ALMOST_FULL_THRESH = FULL_COUNT - (ADDR_W + 1)'(AF_MARGIN);

    // ------------------------------------------------------------------------------------------------ write side
    logic [ADDR_W:0] rd_bin_in_wr_q;
    logic            wr_full_q;
    logic            phys_full_q;
    assign wr_usedw = wr_bin - rd_bin_in_wr_q;
    assign wr_full  = wr_full_q;

    wire do_wr = wr_en && !phys_full_q;
    wire [ADDR_W:0] wr_bin_next   = wr_bin + {{ADDR_W{1'b0}}, do_wr};
    wire [ADDR_W:0] wr_usedw_next = wr_bin_next - rd_bin_in_wr_q;

    // First synchronizer stage: no reset, rd_gray (rd_clk) straight to D (see the file header).
    always_ff @(posedge wr_clk) begin
        rd_gray_sync1 <= rd_gray;
    end

    always_ff @(posedge wr_clk) begin
        if (wr_rst) begin
            wr_bin         <= '0;
            wr_gray        <= '0;
            rd_gray_sync2  <= '0;
            rd_bin_in_wr_q <= '0;
            wr_full_q      <= 1'b0;
            phys_full_q    <= 1'b0;
        end else begin
            wr_bin         <= wr_bin_next;
            wr_gray        <= bin2gray(wr_bin_next);
            rd_gray_sync2  <= rd_gray_sync1;
            rd_bin_in_wr_q <= gray2bin(rd_gray_sync2);
            wr_full_q      <= (wr_usedw_next >= ALMOST_FULL_THRESH);
            phys_full_q    <= (wr_usedw_next >= FULL_COUNT);
        end
    end

    // ------------------------------------------------------------------------------------------------ RAM
    // The read address is rd_bin (the head) every cycle: a word popped in cycle t is in the M20K address register
    // after edge t+1 and on m20k_q_b in cycle t+1 (REGISTER_OUTPUT = 0) or t+2 (output register on rd_clk).
    localparam int RAM_LAT = REGISTER_OUTPUT ? 2 : 1;
    logic [DATA_W-1:0] m20k_q_b;
    // The array: written on wr_clk, read on rd_clk through the block's address register (mem_s1_q) and, with
    // REGISTER_OUTPUT, its output register. The read side never reads a word the write side is writing: a word is
    // read only after its pointer has crossed the Gray synchronizer.
    (* ramstyle = "M20K, no_rw_check" *) logic [DATA_W-1:0] mem [0:DEPTH-1];
    logic [DATA_W-1:0] mem_s1_q;
    always_ff @(posedge wr_clk) begin
        if (do_wr) mem[wr_bin[ADDR_W-1:0]] <= wr_data;
    end
    always_ff @(posedge rd_clk) begin
        mem_s1_q <= mem[rd_bin[ADDR_W-1:0]];
    end
    generate
        if (REGISTER_OUTPUT) begin : g_oreg
            always_ff @(posedge rd_clk) m20k_q_b <= mem_s1_q;
        end else begin : g_no_oreg
            assign m20k_q_b = mem_s1_q;
        end
    endgenerate

    // ------------------------------------------------------------------------------------------------ read side
    localparam int              PF_DEPTH = RAM_LAT + 2;   // credit loop in rd_clk cycles
    localparam int              PF_IDX_W = 2;
    localparam int              PF_CNT_W = 3;
    localparam logic [PF_IDX_W-1:0] PF_LAST    = PF_IDX_W'(PF_DEPTH - 1);
    localparam logic [PF_CNT_W-1:0] PF_CREDITS = PF_CNT_W'(PF_DEPTH);
    localparam logic [PF_DEPTH-1:0] PF_ONE     = PF_DEPTH'(1);

    function automatic logic [PF_IDX_W-1:0] pf_inc(input logic [PF_IDX_W-1:0] i);
        pf_inc = (i == PF_LAST) ? '0 : i + 1'b1;
    endfunction

    logic [PF_CNT_W-1:0] pf_credit_q;   // words in the buffer + words in the RAM read pipeline
    logic [PF_CNT_W-1:0] pf_occ_q;      // words in the buffer
    logic [PF_IDX_W-1:0] pf_wi_q;       // buffer slot the next landing word goes to
    (* maxfan = 64, dont_merge *) logic [PF_IDX_W-1:0] pf_hi_q;    // head slot (select of the rd_data mux)
    (* maxfan = 64, dont_merge *) logic [PF_DEPTH-1:0] pf_we_q;    // one-hot slot write enable, registered a cycle ahead
    logic [DATA_W-1:0] pf_q [0:PF_DEPTH-1];
    logic              pop_mem_d1, pop_mem_d2;

    wire fifo_raw_empty = (rd_gray == wr_gray_sync2);
    wire pop_mem  = !fifo_raw_empty && (pf_credit_q < PF_CREDITS);
    wire take     = rd_ack && rd_valid;
    wire land_pre = REGISTER_OUTPUT ? pop_mem_d1 : pop_mem;      // a popped word reaches m20k_q_b next cycle
    wire land     = REGISTER_OUTPUT ? pop_mem_d2 : pop_mem_d1;   // a popped word is on m20k_q_b this cycle
    wire [ADDR_W:0]       rd_bin_next = rd_bin + {{ADDR_W{1'b0}}, pop_mem};
    wire [PF_IDX_W-1:0]   pf_wi_next  = land ? pf_inc(pf_wi_q) : pf_wi_q;
    wire [PF_CNT_W-1:0]   pf_occ_next = pf_occ_q + {{(PF_CNT_W-1){1'b0}}, land} - {{(PF_CNT_W-1){1'b0}}, take};

    // First synchronizer stage: no reset, wr_gray (wr_clk) straight to D (see the file header).
    always_ff @(posedge rd_clk) begin
        wr_gray_sync1 <= wr_gray;
    end

    always_ff @(posedge rd_clk) begin
        if (rd_rst) begin
            rd_bin        <= '0;
            rd_gray       <= '0;
            wr_gray_sync2 <= '0;
            pop_mem_d1    <= 1'b0;
            pop_mem_d2    <= 1'b0;
            pf_credit_q   <= '0;
            pf_occ_q      <= '0;
            pf_wi_q       <= '0;
            pf_hi_q       <= '0;
            pf_we_q       <= '0;
            rd_valid      <= 1'b0;
        end else begin
            rd_bin        <= rd_bin_next;
            rd_gray       <= bin2gray(rd_bin_next);
            wr_gray_sync2 <= wr_gray_sync1;
            pop_mem_d1    <= pop_mem;
            pop_mem_d2    <= pop_mem_d1;
            pf_credit_q   <= pf_credit_q + {{(PF_CNT_W-1){1'b0}}, pop_mem} - {{(PF_CNT_W-1){1'b0}}, take};
            pf_occ_q      <= pf_occ_next;
            pf_we_q       <= land_pre ? (PF_ONE << pf_wi_next) : '0;
            rd_valid      <= (pf_occ_next != '0);
            if (land) pf_wi_q <= pf_inc(pf_wi_q);
            if (take) pf_hi_q <= pf_inc(pf_hi_q);
        end
    end

    // Prefetch buffer: no reset on the data (meaningful only under rd_valid).
    always_ff @(posedge rd_clk) begin
        for (int s = 0; s < PF_DEPTH; s++) begin
            if (pf_we_q[s]) pf_q[s] <= m20k_q_b;
        end
    end
    assign rd_data = pf_q[pf_hi_q];
endmodule

// Valid/ready register slice (2 entries): m_valid, m_data and s_ready are registers; one beat per cycle while m_ready
// stays 1; latency 1.
module vulcan_axis_skid_pipe #(
    parameter int DATA_W = 64
) (
    input  wire              clk,
    input  wire              rst,
    input  wire              s_valid,
    output wire              s_ready,
    input  wire [DATA_W-1:0] s_data,
    output logic             m_valid,
    input  wire              m_ready,
    output logic [DATA_W-1:0] m_data
);
    logic              skid_valid;
    (* altera_attribute = "-name AUTO_SHIFT_REGISTER_RECOGNITION OFF" *)
    logic [DATA_W-1:0] skid_data;
    assign s_ready = !skid_valid;

    always_ff @(posedge clk) begin
        if (rst) begin
            skid_valid <= 1'b0;
            m_valid    <= 1'b0;
        end else if (skid_valid) begin
            if (m_ready) begin
                skid_valid <= 1'b0;
                m_valid    <= 1'b1;
            end
        end else if (!m_valid || m_ready) begin
            m_valid <= s_valid;
        end else if (s_valid) begin
            skid_valid <= 1'b1;
        end

        if (!skid_valid) begin
            if (!m_valid || m_ready) m_data <= s_data;
            else if (s_valid)        skid_data <= s_data;
        end else if (m_ready) begin
            m_data <= skid_data;
        end
    end
endmodule

// Pipelined 64-bit counter: count = running sum of inc (mod 2^64), 3 cycles behind. inc is registered locally
// (dont_merge), the low 32 bits add it, and their carry reaches the high 32 bits one stage later; {hi, lo} is always
// a consistent snapshot.
module vulcan_cnt64 #(
    parameter int INC_W = 1
) (
    input  wire              clk,
    input  wire              rst,
    input  wire  [INC_W-1:0] inc,
    output wire  [63:0]      count
);
    (* dont_merge *) logic [INC_W-1:0] inc_s0;
    logic [31:0] lo_s1, lo_s2, hi_s2;
    logic        carry_s1;

    always_ff @(posedge clk) begin
        if (rst) begin
            inc_s0   <= '0;
            lo_s1    <= 32'd0;
            carry_s1 <= 1'b0;
            lo_s2    <= 32'd0;
            hi_s2    <= 32'd0;
        end else begin
            inc_s0             <= inc;
            {carry_s1, lo_s1}  <= {1'b0, lo_s1} + {{(33-INC_W){1'b0}}, inc_s0};
            lo_s2              <= lo_s1;
            hi_s2              <= hi_s2 + {31'd0, carry_s1};
        end
    end
    assign count = {hi_s2, lo_s2};
endmodule
