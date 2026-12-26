// packbits_sdp: simple dual-port RAM, one clock, registered read (latency 1), no reset.
// Written so Quartus 17.1 infers an M20K block (module-scope array, unconditional registered read).
// Read-during-write at the same address on the same edge is DONT_CARE on the device (no_rw_check);
// the design never relies on such a read (see notes/design.md). Verilator returns the old word.
module packbits_sdp #(
    parameter int W  = 8,
    parameter int D  = 1024,
    parameter int AW = 10
) (
    input  logic          clk,
    input  logic          we,
    input  logic [AW-1:0] waddr,
    input  logic [W-1:0]  wdata,
    input  logic [AW-1:0] raddr,
    output logic [W-1:0]  q
);
    (* ramstyle = "M20K, no_rw_check" *) logic [W-1:0] mem [0:D-1];

    always_ff @(posedge clk) begin
        if (we) mem[waddr] <= wdata;
        q <= mem[raddr];
    end
endmodule
