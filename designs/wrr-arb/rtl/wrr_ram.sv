// wrr_ram: single-clock simple dual-port RAM, inferred as M20K.
// Write port: mem[waddr] <= wdata at the edge where we = 1.
// Read port:  q <= mem[raddr] at every edge (the block's address register; one-edge read latency, unregistered
//             output). A read at the edge of a write to the same word returns undefined data on the device
//             (no_rw_check); the design never uses such a read.
// The array is at module scope (knowledge:quartus/sv.md: a RAM declared in a generate loop loses its ramstyle),
// no reset, no combinational read: the template of the IP library's vulcan_m20k_col (cdc_ram_lib).
module wrr_ram #(
    parameter int W     = 64,
    parameter int DEPTH = 512,
    parameter int AW    = 9
) (
    input  wire           clk,
    input  wire           we,
    input  wire  [AW-1:0] waddr,
    input  wire  [W-1:0]  wdata,
    input  wire  [AW-1:0] raddr,
    output logic [W-1:0]  q
);
    (* ramstyle = "M20K, no_rw_check" *) logic [W-1:0] mem [0:DEPTH-1];

    always_ff @(posedge clk) begin
        if (we) mem[waddr] <= wdata;
        q <= mem[raddr];
    end
endmodule
