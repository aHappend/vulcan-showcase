// mc_sdp_ram: simple dual-port RAM, one clock, registered read (q is mem[ra] as of the last edge).
// Order 20261226-896c3a, written for it (inference template after knowledge:quartus/sv.md "RAM inference":
// array at module scope, no reset, unconditional registered read).  A read of the address written at the same
// edge is undefined on the device (no_rw_check); the design never uses such a read (notes/design.md).
module mc_sdp_ram #(
    parameter int W  = 8,
    parameter int AW = 10
) (
    input  logic          clk,
    input  logic          we,
    input  logic [AW-1:0] wa,
    input  logic [W-1:0]  wd,
    input  logic [AW-1:0] ra,
    output logic [W-1:0]  q
);
    (* ramstyle = "M20K, no_rw_check" *) logic [W-1:0] mem [0:(1<<AW)-1];

    always_ff @(posedge clk) begin
        if (we) mem[wa] <= wd;
        q <= mem[ra];
    end
endmodule
