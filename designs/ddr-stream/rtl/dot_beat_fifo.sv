`timescale 1ns/1ps
// dot_beat_fifo: 512 x 1024-bit synchronous show-ahead FIFO for one (vector, DIMM) read stream (spec §7).
//   Storage: vulcan_m20k_sdp (32 columns of 512 x 32, EXT_PIPE 0: read latency 2), then a 4-entry prefetch buffer with
//   a credit loop (the read side of vulcan_async_m20k_fifo, single clock), so the read side sustains 1 word / cycle.
//   Write: we/wdata in cycle t; the RAM's write register takes it at edge t+1 and the array at edge t+2. The visible
//   write pointer (wptr_vis) lags wptr by one edge, so a word is first read at an edge after the one that wrote it.
//   No full flag: the issuer reserves a credit per beat before it reads (512 per FIFO), so at most 512 words are ever
//   outstanding between the write and rd_ack (RAM + read pipeline + prefetch buffer).
//   Read: rd_valid = 1 means rd_data is the oldest word; rd_ack with rd_valid takes it.
module dot_beat_fifo (
    input  wire           clk,
    input  wire           rst,
    input  wire           we,
    input  wire  [1023:0] wdata,
    input  wire           rd_ack,
    output logic          rd_valid,
    output wire  [1023:0] rd_data
);
    logic [9:0] wptr, wptr_vis, rptr;
    wire  [1023:0] ram_q;

    vulcan_m20k_sdp #(.DATA_W(1024), .DEPTH(512), .EXT_PIPE(1'b0), .RADDR_PIPE(1'b0), .WRITE_PIPE(1'b0)) u_ram (
        .clk(clk), .we(we), .waddr(wptr[8:0]), .wdata(wdata), .raddr(rptr[8:0]), .rdata_q(ram_q));

    // ---- read side: prefetch buffer of 4 words (RAM latency 2 + 2)
    logic [2:0] pf_credit_q;    // words in the buffer + words in the RAM read pipeline
    logic [2:0] pf_occ_q;       // words in the buffer
    logic [1:0] pf_wi_q;        // slot of the next landing word
    (* maxfan = 64, dont_merge *) logic [1:0] pf_hi_q;   // head slot (select of the rd_data mux)
    (* maxfan = 64, dont_merge *) logic [3:0] pf_we_q;   // one-hot slot write enable, a cycle ahead
    logic [1023:0] pf_q [0:3];
    logic pop_d1, pop_d2;

    wire       empty      = (rptr == wptr_vis);
    wire       pop        = !empty && (pf_credit_q < 3'd4);
    wire       take       = rd_ack && rd_valid;
    wire [1:0] pf_wi_next = pop_d2 ? (pf_wi_q + 2'd1) : pf_wi_q;
    wire [2:0] pf_occ_next = pf_occ_q + {2'd0, pop_d2} - {2'd0, take};

    always_ff @(posedge clk) begin
        if (rst) begin
            wptr <= '0; wptr_vis <= '0; rptr <= '0;
            pop_d1 <= 1'b0; pop_d2 <= 1'b0;
            pf_credit_q <= '0; pf_occ_q <= '0; pf_wi_q <= '0; pf_hi_q <= '0; pf_we_q <= '0;
            rd_valid <= 1'b0;
        end else begin
            wptr        <= wptr + {9'd0, we};
            wptr_vis    <= wptr;
            rptr        <= rptr + {9'd0, pop};
            pop_d1      <= pop;
            pop_d2      <= pop_d1;
            pf_credit_q <= pf_credit_q + {2'd0, pop} - {2'd0, take};
            pf_occ_q    <= pf_occ_next;
            pf_we_q     <= pop_d1 ? (4'b0001 << pf_wi_next) : 4'b0000;
            rd_valid    <= (pf_occ_next != 3'd0);
            if (pop_d2) pf_wi_q <= pf_wi_q + 2'd1;
            if (take)   pf_hi_q <= pf_hi_q + 2'd1;
        end
    end

    // prefetch buffer data: no reset (meaningful only under rd_valid)
    always_ff @(posedge clk) begin
        for (int s = 0; s < 4; s++) begin
            if (pf_we_q[s]) pf_q[s] <= ram_q;
        end
    end
    assign rd_data = pf_q[pf_hi_q];
endmodule
