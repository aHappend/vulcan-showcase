// Simple dual-port RAM, one clock, registered read (one M20K on Arria 10).
// Read-during-write to the same address is "don't care" (no_rw_check): the
// callers never use the read data of an address written on the same edge
// (uart_core: TX reads only entries written >= 1 edge earlier; RX uses a
// bypass register for that case).
module uart_sdp_ram #(
    parameter int DEPTH = 1024,
    parameter int WIDTH = 9,
    parameter int AW    = 10
) (
    input  logic             clk,
    input  logic             we,
    input  logic [AW-1:0]    waddr,
    input  logic [WIDTH-1:0] wdata,
    input  logic [AW-1:0]    raddr,
    output logic [WIDTH-1:0] rdata
);
    (* ramstyle = "M20K, no_rw_check" *) logic [WIDTH-1:0] mem [0:DEPTH-1];

    always_ff @(posedge clk) begin
        if (we) mem[waddr] <= wdata;
        rdata <= mem[raddr];
    end
endmodule
