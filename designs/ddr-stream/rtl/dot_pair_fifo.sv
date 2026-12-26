`timescale 1ns/1ps
// dot_pair_fifo: 16-word FIFO (MLAB, registered read) between a realigner and the multiply-accumulate pipeline, so
// the pipeline takes an A group and a B group together (fire = both ne) with no enable on its wide data registers.
//   rdata is the head word whenever ne = 1: the read address is the next head (rp + fire) at every edge, and ne is
//   set only for an entry written at least one edge before the read (ne compares the write pointer as it was before
//   the edge, so the entry written at that edge is not yet counted).
//   room: fewer than 16 words (as the write side sees them).
module dot_pair_fifo #(
    parameter int W = 1024
) (
    input  wire          clk,
    input  wire          rst,
    input  wire          we,
    input  wire  [W-1:0] wdata,
    output wire          room,
    input  wire          fire,
    output logic         ne,
    output wire  [W-1:0] rdata
);
    logic [4:0] wp, rp;
    wire  [4:0] rp_n = rp + {4'd0, fire};

    vulcan_mlab_sdp #(.DATA_W(W), .DEPTH(16)) u_mem (
        .clk(clk), .we(we), .waddr(wp[3:0]), .wdata(wdata), .raddr(rp_n[3:0]), .rdata_q(rdata));

    assign room = ((wp - rp) != 5'd16);

    always_ff @(posedge clk) begin
        if (rst) begin
            wp <= '0; rp <= '0; ne <= 1'b0;
        end else begin
            wp <= wp + {4'd0, we};
            rp <= rp_n;
            ne <= (wp != rp_n);   // wp before this edge: entries written at an earlier edge
        end
    end
endmodule
