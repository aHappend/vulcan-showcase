`timescale 1ns/1ps
// irq_ctrl: the softreg role of order 20261225-1f05fa: a CLINT + PLIC interrupt block (irq_core) reached from the
// softreg register bus through an indirect bus window (BUS_ADDR / BUS_SIZE / BUS_DATA), with the 16 interrupt lines
// driven by IRQ_LINES and the three outputs read in IRQ_STATUS. Contract and timing: spec/architecture.md (A-1..A-18).
//
// softreg registers (index: access, reset):
//   0 ID         RO  0x4952_5143_0000_0001
//   1 BUS_ADDR   RW  [31:0] physical byte address, 0
//   2 BUS_SIZE   RW  [3:0] access bytes (4 or 8 legal), 4
//   3 BUS_DATA   RW  read / write: one device access at BUS_ADDR of BUS_SIZE bytes (side effects: claim, complete)
//   4 IRQ_LINES  RW  bits 16:1 drive the interrupt lines, 0           (status)
//   5 IRQ_STATUS RO  bit 3 MSIP, bit 7 MTIP, bit 11 MEIP, 0           (status)
//   6 BUS_COUNT  RO  BUS_DATA accesses executed (A-6 drops not counted), 0 (status)
//   others: read 0, writes ignored.
// Every read is answered by reg_rvalid exactly in cycle T+8 of its strobe cycle T (an 8-stage reply pipeline).
// A BUS_DATA access executed in cycle T is handed to irq_core in cycle T+1 (one request register): CLINT executes in
// T+2, PLIC evaluates S(T+1) and changes the state at the end of T+6; it occupies T+1..T+7 (BUS_DATA accesses strobed
// there are dropped: reads answer 0, nothing executes, not counted).
module irq_ctrl (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        reg_read,
    input  wire        reg_write,
    input  wire [17:0] reg_addr,
    input  wire [63:0] reg_wdata,
    output wire [63:0] reg_rdata,
    output wire        reg_rvalid
);
    localparam logic [63:0] ID_VALUE       = 64'h4952_5143_0000_0001;
    localparam logic [17:0] IDX_ID         = 18'd0;
    localparam logic [17:0] IDX_BUS_ADDR   = 18'd1;
    localparam logic [17:0] IDX_BUS_SIZE   = 18'd2;
    localparam logic [17:0] IDX_BUS_DATA   = 18'd3;
    localparam logic [17:0] IDX_IRQ_LINES  = 18'd4;
    localparam logic [17:0] IDX_IRQ_STATUS = 18'd5;
    localparam logic [17:0] IDX_BUS_COUNT  = 18'd6;
    localparam int          RD_LAT         = 8;      // reply cycle = strobe cycle + RD_LAT (A-1)
    localparam logic [2:0]  OCC_CYCLES     = 3'd7;   // T+1 .. T+7 occupied (A-6)

    wire rst = ~rst_n;

    // ---------------------------------------------------------------- softreg registers
    reg [31:0] bus_addr_q;
    reg [3:0]  bus_size_q;
    reg [16:1] lines_q;
    reg [63:0] count_q;
    reg [2:0]  occ_q;          // cycles of occupancy left (0: a BUS_DATA access executes)

    wire msip, mtip, meip;

    // ---------------------------------------------------------------- BUS_DATA access (strobe cycle T)
    wire bus_acc  = (reg_read | reg_write) & (reg_addr == IDX_BUS_DATA);
    wire bus_exec = bus_acc & (occ_q == 3'd0);           // executed (else dropped, A-6)
    wire sz4      = (bus_size_q == 4'd4);
    wire sz8      = (bus_size_q == 4'd8);
    wire aligned  = sz8 ? (bus_addr_q[2:0] == 3'd0) : (bus_addr_q[1:0] == 2'd0);
    wire in_clint = (bus_addr_q[31:16] == 16'h0200);     // 0x0200_0000 .. 0x0200_FFFF
    wire in_plic  = (bus_addr_q[31:26] == 6'h03);        // 0x0C00_0000 .. 0x0FFF_FFFF
    wire legal    = (sz4 | sz8) & aligned & (in_clint | (in_plic & sz4));   // A-8

    always_ff @(posedge clk) begin
        if (rst) begin
            bus_addr_q <= 32'd0;
            bus_size_q <= 4'd4;
            lines_q    <= 16'd0;
            count_q    <= 64'd0;
            occ_q      <= 3'd0;
        end else begin
            if (reg_write && reg_addr == IDX_BUS_ADDR)  bus_addr_q <= reg_wdata[31:0];
            if (reg_write && reg_addr == IDX_BUS_SIZE)  bus_size_q <= reg_wdata[3:0];
            if (reg_write && reg_addr == IDX_IRQ_LINES) lines_q    <= reg_wdata[16:1];
            if (bus_exec) count_q <= count_q + 64'd1;
            if (bus_exec) occ_q <= OCC_CYCLES;
            else if (occ_q != 3'd0) occ_q <= occ_q - 3'd1;
        end
    end

    // ---------------------------------------------------------------- request to irq_core (cycle T+1)
    reg        rq_valid_q;
    reg        rq_write_q;
    reg [31:0] rq_addr_q;
    reg [63:0] rq_wdata_q;
    reg [7:0]  rq_wstrb_q;
    reg [1:0]  rq_size_q;
    reg        ex_sz8_q;       // the executed access: 8 bytes
    reg        ex_hi_q;        // the executed 4-byte access: upper half of the 64-bit word (addr[2])

    always_ff @(posedge clk) begin
        if (rst) rq_valid_q <= 1'b0;
        else     rq_valid_q <= bus_exec & legal;
    end
    always_ff @(posedge clk) begin
        if (bus_exec) begin
            rq_write_q <= reg_write;
            rq_addr_q  <= bus_addr_q;
            rq_wdata_q <= sz8 ? reg_wdata : {2{reg_wdata[31:0]}};             // A-5
            rq_wstrb_q <= ~reg_write ? 8'h00 : (sz8 ? 8'hFF : (bus_addr_q[2] ? 8'hF0 : 8'h0F));
            rq_size_q  <= sz8 ? 2'd3 : 2'd2;
            ex_sz8_q   <= sz8;
            ex_hi_q    <= bus_addr_q[2];
        end
    end

    // ---------------------------------------------------------------- irq_core
    wire        core_rsp_valid;
    wire [63:0] core_rsp_rdata;
    /* verilator lint_off UNUSEDSIGNAL */
    wire        core_rsp_error;    // never set: the bridge sends legal accesses only
    wire [63:0] core_mtime;
    // core_ready is high in every cycle T+1 the bridge requests in: the previous access (strobed <= T-8) has
    // responded by T-1 (PLIC) or T-5 (CLINT), so irq_core and its slave are idle again. Not used.
    wire        core_ready;
    /* verilator lint_on UNUSEDSIGNAL */

    irq_core u_core (
        .clk(clk), .rst(rst),
        .req_valid(rq_valid_q), .req_ready(core_ready),
        .req_write(rq_write_q), .req_addr(rq_addr_q), .req_wdata(rq_wdata_q),
        .req_wstrb(rq_wstrb_q), .req_size(rq_size_q),
        .rsp_valid(core_rsp_valid), .rsp_ready(1'b1), .rsp_rdata(core_rsp_rdata), .rsp_error(core_rsp_error),
        .irq_src(lines_q), .mtime(core_mtime),
        .irq_msip(msip), .irq_mtip(mtip), .irq_meip(meip)
    );

    // the read data of the executed access: CLINT responds in T+3 (held in brd_q), PLIC in T+7 (taken directly)
    wire [63:0] rsp_lane = ex_sz8_q ? core_rsp_rdata
                                    : {32'd0, (ex_hi_q ? core_rsp_rdata[63:32] : core_rsp_rdata[31:0])};
    reg  [63:0] brd_q;
    always_ff @(posedge clk) begin
        if (bus_exec)            brd_q <= 64'd0;      // an illegal access reads 0 (A-8)
        else if (core_rsp_valid) brd_q <= rsp_lane;
    end
    wire [63:0] bus_rdata = core_rsp_valid ? rsp_lane : brd_q;

    // ---------------------------------------------------------------- read reply pipeline (A-1, A-2)
    reg [63:0] rd_value;
    always_comb begin
        case (reg_addr)
            IDX_ID:         rd_value = ID_VALUE;
            IDX_BUS_ADDR:   rd_value = {32'd0, bus_addr_q};
            IDX_BUS_SIZE:   rd_value = {60'd0, bus_size_q};
            IDX_IRQ_LINES:  rd_value = {47'd0, lines_q, 1'b0};
            IDX_IRQ_STATUS: rd_value = {52'd0, meip, 3'd0, mtip, 3'd0, msip, 3'd0};
            IDX_BUS_COUNT:  rd_value = count_q;
            default:        rd_value = 64'd0;          // BUS_DATA (filled at the end) and undefined indexes
        endcase
    end

    reg [RD_LAT-1:1] pv_q;                 // stage k holds the read strobed k cycles ago (cycle T+k)
    // plain registers, not Quartus's shift-register RAM (knowledge:quartus/timing.md, "Delay lines made into
    // shift-register RAM"); area is no concern of the contract.
    (* altera_attribute = "-name AUTO_SHIFT_REGISTER_RECOGNITION OFF" *)
    reg [RD_LAT-1:1] pb_q;                 // ... an executed BUS_DATA read
    (* altera_attribute = "-name AUTO_SHIFT_REGISTER_RECOGNITION OFF" *)
    reg [63:0]       pd_q [1:RD_LAT-1];    // ... its value (non-BUS_DATA reads: the value of cycle T)
    reg              rv_q;
    reg [63:0]       rd_q;

    always_ff @(posedge clk) begin
        if (rst) begin
            pv_q <= '0;
            rv_q <= 1'b0;
        end else begin
            pv_q <= {pv_q[RD_LAT-2:1], reg_read};
            rv_q <= pv_q[RD_LAT-1];
        end
    end
    always_ff @(posedge clk) begin
        pb_q    <= {pb_q[RD_LAT-2:1], reg_read & bus_exec};
        pd_q[1] <= rd_value;
        for (int k = 2; k < RD_LAT; k++) pd_q[k] <= pd_q[k-1];
        rd_q    <= pb_q[RD_LAT-1] ? bus_rdata : pd_q[RD_LAT-1];
    end

    assign reg_rvalid = rv_q & rst_n;      // A-7
    assign reg_rdata  = rd_q;
endmodule
