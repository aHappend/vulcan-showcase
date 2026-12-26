`timescale 1ns/1ps
// dotprod_beat_fifo: single-clock, show-ahead FIFO of 2^ADDR_W words in block RAM (vulcan_m20k_sdp, 32-bit column
// slices) plus a 4-word prefetch buffer that sustains one word per clock.
//   Write side: wr_en writes wr_data; there is no full flag: the caller never writes more words than it reserved
//   (dotprod_dimm_reader's credits: at most 2^ADDR_W words in the FIFO, RAM, read pipeline and prefetch together).
//   A word written with wr_en in cycle t is in the RAM after edge t+2 (vulcan_m20k_sdp registers the write once);
//   it becomes poppable from cycle t+2 (the visible write pointer lags one more edge), so the RAM never reads a word
//   at the edge it is written (no mixed-port read-during-write on a word that is used).
//   Read side: rd_valid = 1 means rd_data is the oldest word; rd_ack with rd_valid consumes it and the next word, if
//   any, is on rd_data in the next cycle. A RAM pop in cycle t lands in the prefetch buffer at edge t+3 (RAM read:
//   address register at t+1, output register at t+2). First-word latency: wr_en in cycle t -> rd_valid in cycle t+5.
//   Synchronous active-high reset: empty.
module dotprod_beat_fifo #(
    parameter int DATA_W = 1024,
    parameter int ADDR_W = 9
) (
    input  wire              clk,
    input  wire              rst,
    input  wire              wr_en,
    input  wire [DATA_W-1:0] wr_data,
    output logic             rd_valid,
    input  wire              rd_ack,
    output wire [DATA_W-1:0] rd_data
);
    logic [ADDR_W:0] wptr, wvis, rptr;
    wire  [DATA_W-1:0] ram_q;

    vulcan_m20k_sdp #(.DATA_W(DATA_W), .DEPTH(1 << ADDR_W), .EXT_PIPE(1'b0), .RADDR_PIPE(1'b0),
                      .WRITE_PIPE(1'b0)) u_ram (
        .clk(clk), .we(wr_en), .waddr(wptr[ADDR_W-1:0]), .wdata(wr_data), .raddr(rptr[ADDR_W-1:0]), .rdata_q(ram_q)
    );

    // ---- prefetch (the credit loop: pop -> RAM read 2 edges -> buffer write -> take -> credit: 4 cycles)
    logic [2:0] pf_credit_q;            // words popped from the RAM and not taken
    logic [2:0] pf_occ_q;               // words in the buffer
    logic [1:0] pf_wi_q;                // slot of the next landing word
    (* maxfan = 64, dont_merge *) logic [1:0] pf_hi_q;   // head slot (select of rd_data)
    (* maxfan = 64, dont_merge *) logic [3:0] pf_we_q;   // one-hot slot write enable, a cycle ahead
    logic [DATA_W-1:0] pf_q [0:3];
    logic pop_d1, pop_d2;

    wire       raw_empty   = (rptr == wvis);
    wire       pop         = !raw_empty && (pf_credit_q < 3'd4);
    wire       take        = rd_ack && rd_valid;
    wire       land        = pop_d2;      // the word popped two cycles ago is on ram_q
    wire [1:0] pf_wi_next  = pf_wi_q + {1'b0, land};
    wire [2:0] pf_occ_next = pf_occ_q + {2'd0, land} - {2'd0, take};

    always_ff @(posedge clk) begin
        if (rst) begin
            wptr        <= '0;
            wvis        <= '0;
            rptr        <= '0;
            pop_d1      <= 1'b0;
            pop_d2      <= 1'b0;
            pf_credit_q <= '0;
            pf_occ_q    <= '0;
            pf_wi_q     <= '0;
            pf_hi_q     <= '0;
            pf_we_q     <= '0;
            rd_valid    <= 1'b0;
        end else begin
            wptr        <= wptr + {{ADDR_W{1'b0}}, wr_en};
            wvis        <= wptr;
            rptr        <= rptr + {{ADDR_W{1'b0}}, pop};
            pop_d1      <= pop;
            pop_d2      <= pop_d1;
            pf_credit_q <= pf_credit_q + {2'd0, pop} - {2'd0, take};
            pf_occ_q    <= pf_occ_next;
            pf_we_q     <= pop_d1 ? (4'd1 << pf_wi_next) : 4'd0;
            rd_valid    <= (pf_occ_next != 3'd0);
            pf_wi_q     <= pf_wi_next;
            if (take) pf_hi_q <= pf_hi_q + 2'd1;
        end
    end

    // buffer data: no reset (meaningful only under rd_valid)
    always_ff @(posedge clk) begin
        for (int s = 0; s < 4; s++) begin
            if (pf_we_q[s]) pf_q[s] <= ram_q;
        end
    end
    assign rd_data = pf_q[pf_hi_q];
endmodule
