// sha256_add32: 32-bit Kogge-Stone adder (mod 2^32), the carry-propagate adder of sha256_host.
// 5 prefix levels of the carries. The carries of each level are kept nets for Yosys (keep), so its abc cannot fold
// the prefix tree back into a ripple carry, which its delay model (no wire load) believes fast enough and placement
// then finds is not (spec/architecture.md §10: the arithmetic structure is the RTL's, not a flow option).
// Quartus (it defines ALTERA_RESERVED_QIS) gets the same logic without the attribute.
module sha256_add32 (
    input  logic [31:0] a,
    input  logic [31:0] b,
    output logic [31:0] s
);
    /* verilator lint_off UNUSEDSIGNAL */
`ifdef ALTERA_RESERVED_QIS
    logic [5:0][31:0] gl;      // group generates per level (gl[5][31], the carry out, is unused)
`else
    (* keep *) logic [5:0][31:0] gl;
`endif
    logic [5:0][31:0] pl;      // group propagates (the high levels' are unused: Yosys and Quartus drop them)
    /* verilator lint_on UNUSEDSIGNAL */
    genvar l, i;
    assign gl[0] = a & b;
    assign pl[0] = a ^ b;
    generate
        for (l = 0; l < 5; l = l + 1) begin : g_lvl
            for (i = 0; i < 32; i = i + 1) begin : g_bit
                if (i >= (1 << l)) begin : g_op
                    assign gl[l + 1][i] = gl[l][i] | (pl[l][i] & gl[l][i - (1 << l)]);
                    assign pl[l + 1][i] = pl[l][i] & pl[l][i - (1 << l)];
                end else begin : g_pass
                    assign gl[l + 1][i] = gl[l][i];
                    assign pl[l + 1][i] = pl[l][i];
                end
            end
        end
    endgenerate
    assign s = pl[0] ^ {gl[5][30:0], 1'b0};
endmodule
