// cobs_sdp_ram: simple dual-port RAM, one clock, a registered read every edge (q <= mem[raddr], no enable, no
// reset), a full-word write. The array is at this module's scope (not in a generate loop) so its ramstyle holds
// (knowledge:quartus/sv.md). A read of the address written at the same edge is "don't care" (no_rw_check): the
// user of a read port that can meet a write (cobs: ENCBUF, RESBUF) forwards the written word itself.
module cobs_sdp_ram #(
    parameter int AW = 7,
    parameter int DW = 64
) (
    input  logic          clk,
    input  logic          we,
    input  logic [AW-1:0] waddr,
    input  logic [DW-1:0] wdata,
    input  logic [AW-1:0] raddr,
    output logic [DW-1:0] q
);
    (* ramstyle = "M20K, no_rw_check" *) logic [DW-1:0] mem [2**AW];
    always_ff @(posedge clk) begin
        if (we) mem[waddr] <= wdata;
        q <= mem[raddr];
    end
endmodule
