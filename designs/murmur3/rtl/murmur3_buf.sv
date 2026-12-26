// murmur3_buf: 512 x 64 simple dual-port RAM (one write port, one registered read port), single clock.
// Written for Quartus 17.1 to infer one M20K-based altsyncram (array at module scope, no reset, registered read).
// Read-during-write at the same address is "don't care" (no_rw_check): murmur3 never reads a word in the cycle it
// is written (writes are taken only while idle, reads are used only while busy).
module murmur3_buf (
    input  logic        clk,
    input  logic        we,
    input  logic [8:0]  waddr,
    input  logic [63:0] wdata,
    input  logic [8:0]  raddr,
    output logic [63:0] rdata
);
    (* ramstyle = "M20K, no_rw_check" *) logic [63:0] mem [0:511];

    always_ff @(posedge clk) begin
        if (we) mem[waddr] <= wdata;
        rdata <= mem[raddr];
    end
endmodule
