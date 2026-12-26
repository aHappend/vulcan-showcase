`timescale 1ns/1ps
// irq_core: the interrupt core of the irq_ctrl role (order 20261225-1f05fa), addressed by physical byte address so a
// RISC-V CPU can reuse it as is: a CLINT (IP library vulcan_rv_clint, HARTS=1, TICK_DIV=1: mtime +1 every clk) at
// CLINT_BASE (64 KiB window) and a PLIC (irq_plic, the library's vulcan_rv_plic with the threshold-free claim;
// SOURCES=16, CONTEXTS=1, PRIO_BITS=3) at PLIC_BASE (64 MiB window), behind one mmio_word slave port (valid/ready
// request: 32-bit address, 64-bit data with byte strobes, size = log2 bytes; valid/ready response).
//
// Routing adds no cycle: a request is passed combinationally to the slave its address selects, so the slaves'
// timing contracts hold at this port unchanged (cycle a = the cycle req_valid && req_ready):
//   CLINT: executes in a+1 on the registers of a+1, write visible from a+2, response from a+2.
//   PLIC : evaluates S(a), state changes at the end of a+5, response from a+6.
//   Outside both windows: no side effect, response from a+1 with rdata 0 and rsp_error 1.
// One request in flight over the whole core (busy_q), so responses come back in request order.
// This core passes every size to the slaves; the rules of the irq_ctrl contract (PLIC: 4-byte accesses only,
// natural alignment, BUS_SIZE 4 or 8) are enforced by the irq_ctrl bridge in front of it.
// clk, rst: synchronous, active high.
module irq_core #(
    parameter logic [31:0] CLINT_BASE = 32'h0200_0000,   // 64 KiB aligned
    parameter logic [31:0] PLIC_BASE  = 32'h0C00_0000    // 64 MiB aligned
) (
    input  wire        clk,
    input  wire        rst,
    input  wire        req_valid,
    output wire        req_ready,
    input  wire        req_write,
    input  wire [31:0] req_addr,
    input  wire [63:0] req_wdata,
    input  wire [7:0]  req_wstrb,
    input  wire [1:0]  req_size,
    output wire        rsp_valid,
    input  wire        rsp_ready,
    output wire [63:0] rsp_rdata,
    output wire        rsp_error,
    input  wire [16:1] irq_src,      // external interrupt lines, synchronous to clk (level)
    output wire [63:0] mtime,
    output wire        irq_msip,
    output wire        irq_mtip,
    output wire        irq_meip
);
    wire sel_c = (req_addr[31:16] == CLINT_BASE[31:16]);
    wire sel_p = (req_addr[31:26] == PLIC_BASE[31:26]);
    wire sel_n = ~sel_c & ~sel_p;

    reg  busy_q;
    reg  err_q;
    wire c_ready, p_ready;
    wire c_rsp_valid, p_rsp_valid;
    wire [63:0] c_rdata, p_rdata;

    assign req_ready = ~busy_q & ~rst & (sel_c ? c_ready : (sel_p ? p_ready : 1'b1));
    wire accept = req_valid & req_ready;

    always_ff @(posedge clk) begin
        if (rst) begin
            busy_q <= 1'b0;
            err_q  <= 1'b0;
        end else begin
            if (accept) busy_q <= 1'b1;
            else if (rsp_valid && rsp_ready) busy_q <= 1'b0;
            if (accept && sel_n) err_q <= 1'b1;
            else if (rsp_ready) err_q <= 1'b0;
        end
    end

    /* verilator lint_off UNUSEDSIGNAL */
    wire c_err, p_err;                // the library slaves never flag an error
    /* verilator lint_on UNUSEDSIGNAL */
    wire [0:0] msip_v, mtip_v, eip_v;

    vulcan_rv_clint #(.HARTS(1), .TICK_DIV(1), .AW(16)) u_clint (
        .clk(clk), .rst(rst),
        .req_valid(req_valid & ~busy_q & sel_c), .req_ready(c_ready),
        .req_write(req_write), .req_addr(req_addr[15:0]), .req_wdata(req_wdata),
        .req_wstrb(req_wstrb), .req_size(req_size),
        .rsp_valid(c_rsp_valid), .rsp_ready(rsp_ready), .rsp_rdata(c_rdata), .rsp_error(c_err),
        .mtime(mtime), .irq_msip(msip_v), .irq_mtip(mtip_v)
    );

    irq_plic #(.SOURCES(16), .CONTEXTS(1), .PRIO_BITS(3), .AW(26)) u_plic (
        .clk(clk), .rst(rst),
        .req_valid(req_valid & ~busy_q & sel_p), .req_ready(p_ready),
        .req_write(req_write), .req_addr(req_addr[25:0]), .req_wdata(req_wdata),
        .req_wstrb(req_wstrb), .req_size(req_size),
        .rsp_valid(p_rsp_valid), .rsp_ready(rsp_ready), .rsp_rdata(p_rdata), .rsp_error(p_err),
        .irq_src(irq_src), .eip(eip_v)
    );

    wire err_v = err_q & ~rst;
    assign rsp_valid = c_rsp_valid | p_rsp_valid | err_v;
    assign rsp_rdata = (c_rsp_valid ? c_rdata : 64'd0) | (p_rsp_valid ? p_rdata : 64'd0);
    assign rsp_error = err_v;
    assign irq_msip  = msip_v[0];
    assign irq_mtip  = mtip_v[0];
    assign irq_meip  = eip_v[0];
endmodule
