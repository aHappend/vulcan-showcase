// uart_frame: softreg role. Register decode, DIV/CTRL registers, a fixed
// two-edge read response (L = 2), the WAIT held read (R-BUS-4), the loopback
// mux (L-1) and the serial core u_core. Rules cited are spec/architecture.md's.
module uart_frame (
    input  logic        clk,
    input  logic        rst_n,
    input  logic        reg_read,
    input  logic        reg_write,
    input  logic [17:0] reg_addr,
    input  logic [63:0] reg_wdata,
    output logic [63:0] reg_rdata,
    output logic        reg_rvalid
);
    localparam logic [63:0] ID_VALUE = 64'h5546_524D_0000_0002;

    localparam logic [17:0] A_ID      = 18'h00;
    localparam logic [17:0] A_CTRL    = 18'h01;
    localparam logic [17:0] A_DIV     = 18'h02;
    localparam logic [17:0] A_STATUS  = 18'h03;
    localparam logic [17:0] A_TXLVL   = 18'h04;
    localparam logic [17:0] A_RXLVL   = 18'h05;
    localparam logic [17:0] A_TXDATA  = 18'h06;
    localparam logic [17:0] A_RXDATA  = 18'h07;
    localparam logic [17:0] A_WAIT    = 18'h08;
    localparam logic [17:0] A_GOOD    = 18'h10;
    localparam logic [17:0] A_BAD     = 18'h11;
    localparam logic [17:0] A_FERR    = 18'h12;
    localparam logic [17:0] A_OVF     = 18'h13;
    localparam logic [17:0] A_TXDROP  = 18'h14;
    localparam logic [17:0] A_CLEAR   = 18'h18;

    localparam logic [9:0]  WAIT_MAX  = 10'd960;

    // ---------------------------------------------------------------------
    // R-BUS-1: the bus inputs are registered; edge t latches them.
    // ---------------------------------------------------------------------
    logic        in_rd, in_wr;
    logic [17:0] in_addr;
    logic [15:0] in_wdata;      // no register uses wdata bits above 15

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            in_rd    <= 1'b0;
            in_wr    <= 1'b0;
            in_addr  <= '0;
            in_wdata <= '0;
        end else begin
            in_rd    <= reg_read;
            in_wr    <= reg_write;
            in_addr  <= reg_addr;
            in_wdata <= reg_wdata[15:0];
        end
    end

    /* verilator lint_off UNUSEDSIGNAL */
    logic [47:0] unused_wdata_hi;
    assign unused_wdata_hi = reg_wdata[63:16];
    /* verilator lint_on UNUSEDSIGNAL */

    // ---------------------------------------------------------------------
    // Registers written by the host (R-BUS-2: effective at edge t+1)
    // ---------------------------------------------------------------------
    logic [15:0] div_q;
    logic        loopback;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            div_q    <= 16'd868;
            loopback <= 1'b0;
        end else if (in_wr) begin
            if (in_addr == A_DIV)                                   // R-DIV
                div_q <= (in_wdata[15:0] < 16'd16) ? 16'd16 : in_wdata[15:0];
            if (in_addr == A_CTRL)
                loopback <= in_wdata[0];
        end
    end

    // ---------------------------------------------------------------------
    // Core
    // ---------------------------------------------------------------------
    logic        wait_active;
    logic        is_rxdata;
    logic        core_txd, core_rxd;
    logic [10:0] tx_level, rx_level;
    logic        tx_idle, rx_idle, all_idle;
    /* verilator lint_off UNUSEDSIGNAL */
    logic        rx_valid, rx_stop_ok;  // core's delivery port: the unit tests' view only
    logic [7:0]  rx_byte;
    /* verilator lint_on UNUSEDSIGNAL */
    logic [8:0]  rx_head;
    logic [31:0] cnt_good, cnt_bad, cnt_ferr, cnt_ovf, cnt_txdrop;
    logic        core_tx_push, core_rx_pop, core_cnt_clear;

    assign is_rxdata      = (in_addr == A_RXDATA) || (in_addr[17:15] == 3'b001);  // 0x07, 0x8000-0xFFFF
    assign core_tx_push   = in_wr && (in_addr == A_TXDATA);                       // p = t+1
    assign core_cnt_clear = in_wr && (in_addr == A_CLEAR) && in_wdata[0];         // c = t+1
    assign core_rx_pop    = in_rd && is_rxdata && !wait_active;                   // q = t+1
    assign core_rxd       = loopback ? core_txd : 1'b1;                           // L-1

    uart_core u_core (
        .clk        (clk),
        .rst_n      (rst_n),
        .div        (div_q),
        .tx_push    (core_tx_push),
        .tx_byte    (in_wdata[7:0]),
        .tx_inject  (in_wdata[8]),
        .tx_level   (tx_level),
        .tx_idle    (tx_idle),
        .txd        (core_txd),
        .rxd        (core_rxd),
        .rx_valid   (rx_valid),
        .rx_byte    (rx_byte),
        .rx_stop_ok (rx_stop_ok),
        .rx_idle    (rx_idle),
        .rx_pop     (core_rx_pop),
        .rx_head    (rx_head),
        .rx_level   (rx_level),
        .cnt_good   (cnt_good),
        .cnt_bad    (cnt_bad),
        .cnt_ferr   (cnt_ferr),
        .cnt_ovf    (cnt_ovf),
        .cnt_txdrop (cnt_txdrop),
        .cnt_clear  (core_cnt_clear),
        .all_idle   (all_idle)
    );

    // ---------------------------------------------------------------------
    // Read data: value of period (t, t+1), latched at edge t+1 (R-BUS-3)
    // ---------------------------------------------------------------------
    logic [7:0]  status;
    logic [63:0] rd_mux;

    assign status = {loopback,
                     all_idle,
                     rx_idle,
                     (rx_level == 11'd1024),
                     (rx_level == 11'd0),
                     tx_idle,
                     (tx_level == 11'd1024),
                     (tx_level == 11'd0)};

    always_comb begin
        rd_mux = 64'd0;
        if (is_rxdata) begin
            rd_mux = (rx_level == 11'd0) ? 64'h8000_0000 : {55'd0, rx_head};
        end else begin
            unique case (in_addr)
                A_ID:     rd_mux = ID_VALUE;
                A_CTRL:   rd_mux = {63'd0, loopback};
                A_DIV:    rd_mux = {48'd0, div_q};
                A_STATUS: rd_mux = {56'd0, status};
                A_TXLVL:  rd_mux = {53'd0, tx_level};
                A_RXLVL:  rd_mux = {53'd0, rx_level};
                A_GOOD:   rd_mux = {32'd0, cnt_good};
                A_BAD:    rd_mux = {32'd0, cnt_bad};
                A_FERR:   rd_mux = {32'd0, cnt_ferr};
                A_OVF:    rd_mux = {32'd0, cnt_ovf};
                A_TXDROP: rd_mux = {32'd0, cnt_txdrop};
                default:  rd_mux = 64'd0;   // TX_DATA, WAIT, CNT_CLEAR, undefined
            endcase
        end
    end

    logic        s1_valid;
    logic [63:0] s1_data;
    logic [9:0]  wait_cnt;      // = j of the edge t+j being evaluated

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            s1_valid    <= 1'b0;
            s1_data     <= 64'd0;
            wait_active <= 1'b0;
            wait_cnt    <= 10'd0;
            reg_rvalid  <= 1'b0;
            reg_rdata   <= 64'd0;
        end else begin
            // stage 1 (edge t+1)
            s1_valid <= in_rd && !wait_active && (in_addr != A_WAIT);
            s1_data  <= rd_mux;

            // output stage (edge t+2), reg_rdata = 0 while reg_rvalid = 0
            reg_rvalid <= 1'b0;
            reg_rdata  <= 64'd0;
            if (s1_valid) begin
                reg_rvalid <= 1'b1;
                reg_rdata  <= s1_data;
            end

            // R-BUS-4: WAIT sampled at edge t; at edge t+j (j >= 2) all_idle
            // is its value in period (t+j-1, t+j).
            if (wait_active) begin
                if (all_idle || (wait_cnt == WAIT_MAX)) begin
                    reg_rvalid  <= 1'b1;
                    reg_rdata   <= {63'd0, all_idle};
                    wait_active <= 1'b0;
                end else begin
                    wait_cnt <= wait_cnt + 10'd1;
                end
            end else if (in_rd && (in_addr == A_WAIT)) begin   // edge t+1
                wait_active <= 1'b1;
                wait_cnt    <= 10'd2;
            end
        end
    end
endmodule
