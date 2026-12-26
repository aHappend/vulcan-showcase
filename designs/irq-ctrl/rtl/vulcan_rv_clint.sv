`timescale 1ns/1ps
// vulcan_rv_clint: RISC-V core-local interruptor in the SiFive CLINT layout (= RISC-V ACLINT 1.0 MSWI device at
// offset 0x0000 followed by an MTIMER device: mtimecmp at 0x4000, mtime at 0xBFF8), on the mmio_word slave port.
//
//   0x0000 + 4h  msip[h]      32-bit, bit 0 RW (the hart's machine software interrupt), bits 31:1 read 0
//   0x4000 + 8h  mtimecmp[h]  64-bit RW (reset: all ones)
//   0xBFF8       mtime        64-bit RW (reset: 0); increments once every TICK_DIV clk cycles
//   other offsets of the 64 KiB window read 0 and ignore writes; rsp_error is always 0.
//
// Every register honours the byte strobes (a 32-bit half write of mtimecmp / mtime changes that half only).
// Timing contract (cycle a = the cycle a request is accepted, req_valid && req_ready):
//   - the access executes in cycle a + 1 against the register values of that cycle; a write's new value is in the
//     register from cycle a + 2; the response is valid from cycle a + 2 (held until rsp_ready); req_ready is high
//     again the cycle after the response handshake (one request in flight).
//   - irq_msip and mtime are the registers themselves; irq_mtip[h] is registered: irq_mtip(t) = mtime(t-1) >=
//     mtimecmp[h](t-1) (unsigned), so a write accepted in cycle a shows on irq_msip / mtime in cycle a + 2 and on
//     irq_mtip in cycle a + 3.
//   - mtime prescaler: a counter 0 .. TICK_DIV-1; mtime increments at the end of a cycle whose count is TICK_DIV-1 (the
//     counter wraps to 0). A write to any byte of mtime sets the written bytes and restarts the counter at 0, so the
//     written value holds for TICK_DIV cycles; the increment of that cycle is dropped (the write wins).
// clk = comp_clk, rst = comp_reset (synchronous, active high): every register returns to its reset value, an access
// in flight is dropped (no response), req_ready and rsp_valid are low while rst is high.
module vulcan_rv_clint #(
    parameter int HARTS = 1,       // harts served (1 .. 8)
    parameter int TICK_DIV = 20,   // clk cycles per mtime increment (1 .. 65536): 200 MHz / 20 = 10 MHz timebase
    parameter int AW = 16          // byte offset width of the 64 KiB window (fixed: 16)
) (
    input  wire              clk,
    input  wire              rst,
    input  wire              req_valid,
    output wire              req_ready,
    input  wire              req_write,
    input  wire [AW-1:0]     req_addr,
    input  wire [63:0]       req_wdata,
    input  wire [7:0]        req_wstrb,
    input  wire [1:0]        req_size,
    output wire              rsp_valid,
    input  wire              rsp_ready,
    output wire [63:0]       rsp_rdata,
    output wire              rsp_error,
    output wire [63:0]       mtime,
    output wire [HARTS-1:0]  irq_msip,
    output wire [HARTS-1:0]  irq_mtip
);
    // Static checks: an illegal parameter stops elaboration (the module below does not exist).
    generate
        if (HARTS < 1 || HARTS > 8 || TICK_DIV < 1 || TICK_DIV > 65536 || AW != 16) begin : g_illegal_parameters
            vulcan_rv_clint_illegal_parameters u_illegal ();
        end
    endgenerate

    localparam int PW = (TICK_DIV > 1) ? $clog2(TICK_DIV) : 1;
    localparam int PRE_LAST = TICK_DIV - 1;

    // ---------------------------------------------------------------- request / response handshake
    reg          busy_q;     // a request is accepted and its response not yet taken
    reg          ex_q;       // the accepted request executes this cycle
    reg          rsp_q;
    reg          op_write;
    reg [AW-1:0] op_addr;
    reg [63:0]   op_wdata;
    reg [7:0]    op_wstrb;
    reg [1:0]    op_size;
    reg [63:0]   rdata_q;

    assign req_ready = ~busy_q & ~rst;
    assign rsp_valid = rsp_q & ~rst;
    assign rsp_rdata = rdata_q;
    assign rsp_error = 1'b0;
    wire accept = req_valid & req_ready;

    always_ff @(posedge clk) begin
        if (rst) begin
            busy_q <= 1'b0;
            ex_q   <= 1'b0;
            rsp_q  <= 1'b0;
        end else begin
            ex_q <= accept;
            if (accept) busy_q <= 1'b1;
            else if (rsp_q && rsp_ready) busy_q <= 1'b0;
            if (ex_q) rsp_q <= 1'b1;
            else if (rsp_ready) rsp_q <= 1'b0;
        end
    end

    always_ff @(posedge clk) begin
        if (accept) begin
            op_write <= req_write;
            op_addr  <= req_addr;
            op_wdata <= req_wdata;
            op_wstrb <= req_wstrb;
            op_size  <= req_size;
        end
    end

    // ---------------------------------------------------------------- decode (execute cycle)
    wire [12:0] word = op_addr[15:3];                       // the naturally aligned 64-bit word
    // lanes of the access: [addr, addr + 2^size) inside the word (the address aligned down to the size)
    wire [7:0] lanes = (op_size == 2'd3) ? 8'hFF :
                       (op_size == 2'd2) ? (8'h0F << {op_addr[2], 2'b00}) :
                       (op_size == 2'd1) ? (8'h03 << {op_addr[2:1], 1'b0}) :
                                           (8'h01 << op_addr[2:0]);
    wire [63:0] lane_bits;
    wire [63:0] strobe_bits;
    genvar k;
    generate
        for (k = 0; k < 8; k = k + 1) begin : g_lane
            assign lane_bits[8*k +: 8]   = {8{lanes[k]}};
            assign strobe_bits[8*k +: 8] = {8{op_wstrb[k]}};
        end
    endgenerate

    wire        in_msip  = (word[12:11] == 2'b00);          // 0x0000 .. 0x3FFF: msip pairs (2 harts per word)
    wire [10:0] msip_pair = word[10:0];
    wire [12:0] cmp_idx  = word - 13'h0800;                 // 0x4000 + 8h
    wire        in_cmp   = (word >= 13'h0800) && (cmp_idx < 13'(HARTS));
    wire        in_mtime = (word == 13'h17FF);              // 0xBFF8
    wire        wr       = ex_q & op_write;

    // ---------------------------------------------------------------- registers (per hart in g_hart)
    reg  [63:0]       mtime_q;
    reg  [PW-1:0]     pre_q;
    wire [7:0]        msip_pad;                             // padded to 8 harts (absent harts read 0)
    wire [63:0]       cmp_pad [8];
    wire [HARTS-1:0]  mtip_w;

    genvar h;
    generate
        for (h = 0; h < 8; h = h + 1) begin : g_hart
            if (h < HARTS) begin : g_on
                localparam logic [10:0] PAIR = 11'(h / 2);
                localparam int    LANE = (h % 2) * 4;           // msip[2p] in lane 0, msip[2p+1] in lane 4
                reg        msip_r, mtip_r;
                reg [63:0] cmp_r;
                wire msip_we = wr & in_msip & (msip_pair == PAIR) & op_wstrb[LANE];
                wire cmp_we  = wr & in_cmp & (cmp_idx[2:0] == 3'(h));
                always_ff @(posedge clk) begin
                    if (rst) begin
                        msip_r <= 1'b0;
                        cmp_r  <= {64{1'b1}};
                        mtip_r <= 1'b0;
                    end else begin
                        if (msip_we) msip_r <= op_wdata[8*LANE];
                        if (cmp_we) cmp_r <= (op_wdata & strobe_bits) | (cmp_r & ~strobe_bits);
                        mtip_r <= (mtime_q >= cmp_r);
                    end
                end
                assign msip_pad[h] = msip_r;
                assign cmp_pad[h]  = cmp_r;
                assign mtip_w[h]   = mtip_r;
            end else begin : g_off
                assign msip_pad[h] = 1'b0;
                assign cmp_pad[h]  = 64'd0;
            end
        end
    endgenerate

    wire tick = (TICK_DIV == 1) ? 1'b1 : (pre_q == PRE_LAST[PW-1:0]);
    wire mtime_we = wr & in_mtime & (|op_wstrb);
    always_ff @(posedge clk) begin
        if (rst) begin
            mtime_q <= 64'd0;
            pre_q   <= '0;
        end else if (mtime_we) begin                        // the written bytes; the prescaler restarts
            mtime_q <= (op_wdata & strobe_bits) | (mtime_q & ~strobe_bits);
            pre_q   <= '0;   // restart
        end else if (tick) begin
            mtime_q <= mtime_q + 64'd1;
            pre_q   <= '0;   // wrap
        end else begin
            pre_q   <= pre_q + 1'b1;
        end
    end

    // ---------------------------------------------------------------- read data (execute cycle)
    // msip pair p: harts 2p (lane 0) and 2p+1 (lane 4); only pair index < 4 can hold a hart
    wire        pair_ok = (msip_pair[10:2] == 9'd0);
    wire [1:0]  pair    = msip_pair[1:0];
    wire        msip_lo = pair_ok & msip_pad[{pair, 1'b0}];
    wire        msip_hi = pair_ok & msip_pad[{pair, 1'b1}];
    wire [63:0] rd_word = in_msip  ? {31'd0, msip_hi, 31'd0, msip_lo} :
                          in_cmp   ? cmp_pad[cmp_idx[2:0]] :
                          in_mtime ? mtime_q : 64'd0;

    always_ff @(posedge clk) begin
        if (ex_q) rdata_q <= op_write ? 64'd0 : (rd_word & lane_bits);
    end

    assign mtime    = mtime_q;
    assign irq_msip = msip_pad[HARTS-1:0];
    assign irq_mtip = mtip_w;
endmodule
