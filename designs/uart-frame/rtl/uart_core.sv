// uart_core: 8N1 transmitter with a TX_DEPTH-byte buffer, 8N1 receiver with a
// RX_DEPTH-byte buffer, frame parser (0x7E, LEN 1..64, payload,
// CRC-16/CCITT-FALSE high byte first) and five 32-bit counters.
// Every rule cited below (T-*, R-*, B-*, P-*) is spec/architecture.md's.
module uart_core #(
    parameter int TX_DEPTH = 1024,
    parameter int RX_DEPTH = 1024
) (
    input  logic        clk,
    input  logic        rst_n,
    input  logic [15:0] div,
    // transmit side
    input  logic        tx_push,
    input  logic [7:0]  tx_byte,
    input  logic        tx_inject,
    output logic [10:0] tx_level,
    output logic        tx_idle,
    output logic        txd,
    // receive side
    input  logic        rxd,
    output logic        rx_valid,
    output logic [7:0]  rx_byte,
    output logic        rx_stop_ok,
    output logic        rx_idle,
    input  logic        rx_pop,
    output logic [8:0]  rx_head,
    output logic [10:0] rx_level,
    // counters
    output logic [31:0] cnt_good,
    output logic [31:0] cnt_bad,
    output logic [31:0] cnt_ferr,
    output logic [31:0] cnt_ovf,
    output logic [31:0] cnt_txdrop,
    input  logic        cnt_clear,
    output logic        all_idle
);
    localparam int TAW = (TX_DEPTH > 1) ? $clog2(TX_DEPTH) : 1;
    localparam int RAW = (RX_DEPTH > 1) ? $clog2(RX_DEPTH) : 1;

    // Elaboration guard: the level ports are 11 bits (0..2047).
    generate
        if (TX_DEPTH < 2 || TX_DEPTH > 2047 || RX_DEPTH < 2 || RX_DEPTH > 2047) begin : g_bad_depth
            uart_core_error_DEPTH_must_be_2_to_2047 u_err ();
        end
    endgenerate

    localparam logic [10:0] TX_FULL_LVL = 11'(TX_DEPTH);
    localparam logic [10:0] RX_FULL_LVL = 11'(RX_DEPTH);

    // =====================================================================
    // Transmit buffer (T-1, T-1b)
    // =====================================================================
    logic [TAW-1:0] tx_wptr, tx_rptr;
    logic [8:0]     tx_rdata;      // mem[tx_rptr] as read on the previous edge
    logic           tx_hv;         // tx_rdata is the head, written >= 2 edges ago
    logic           tx_start;      // this edge is a character start s_j (= dequeue)
    logic           tx_acc;        // push accepted on this edge

    assign tx_acc = tx_push && (tx_level < TX_FULL_LVL);   // T-1: level of (p-1, p)

    uart_sdp_ram #(.DEPTH(TX_DEPTH), .WIDTH(9), .AW(TAW)) u_txram (
        .clk  (clk),
        .we   (tx_acc),
        .waddr(tx_wptr),
        .wdata({tx_inject, tx_byte}),
        .raddr(tx_rptr),
        .rdata(tx_rdata)
    );

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            tx_wptr  <= '0;
            tx_rptr  <= '0;
            tx_level <= '0;
            tx_hv    <= 1'b0;
        end else begin
            if (tx_acc)
                tx_wptr <= (tx_wptr == TAW'(TX_DEPTH - 1)) ? '0 : tx_wptr + 1'b1;
            if (tx_start)
                tx_rptr <= (tx_rptr == TAW'(TX_DEPTH - 1)) ? '0 : tx_rptr + 1'b1;
            // T-1b: same edge push and pop leaves the level unchanged
            tx_level <= tx_level + {10'd0, tx_acc} - {10'd0, tx_start};
            // On this edge the RAM reads mem[tx_rptr] seeing writes of earlier
            // edges only; it is the head iff the buffer held a byte in (E-1, E)
            // and the read pointer does not move now.
            tx_hv <= (tx_level != 11'd0) && !tx_start;
        end
    end

    // =====================================================================
    // Transmitter (T-2 .. T-6)
    // =====================================================================
    logic        tx_busy;          // inside [s_j, e_j)
    logic [3:0]  tx_bit;           // 0 start, 1..8 data, 9 stop, 10 guard
    logic [15:0] tx_cnt;           // edges left in this bit, minus one
    logic [15:0] tx_d;             // D_j
    logic [7:0]  tx_sh;
    logic        tx_inj;
    logic        tx_end;           // this edge is e_j

    assign tx_end   = tx_busy && (tx_cnt == 16'd0) &&
                      ((tx_bit == 4'd10) || (tx_bit == 4'd9 && !tx_inj));
    // T-2/T-5: start when the transmitter is available (idle, or at e_j)
    // and the head byte was pushed at an edge <= this edge - 2.
    assign tx_start = tx_hv && (!tx_busy || tx_end);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            tx_busy <= 1'b0;
            tx_bit  <= 4'd0;
            tx_cnt  <= 16'd0;
            tx_d    <= 16'd16;
            tx_sh   <= 8'd0;
            tx_inj  <= 1'b0;
            txd     <= 1'b1;
        end else if (tx_start) begin
            tx_busy <= 1'b1;
            tx_bit  <= 4'd0;
            tx_cnt  <= div - 16'd1;
            tx_d    <= div;                      // T-3: D_j sampled at s_j
            tx_sh   <= tx_rdata[7:0];
            tx_inj  <= tx_rdata[8];
            txd     <= 1'b0;                     // start bit
        end else if (tx_busy) begin
            if (tx_cnt != 16'd0) begin
                tx_cnt <= tx_cnt - 16'd1;
            end else if (tx_end) begin
                tx_busy <= 1'b0;                 // e_j, nothing ready
                txd     <= 1'b1;
            end else begin
                tx_bit <= tx_bit + 4'd1;
                tx_cnt <= tx_d - 16'd1;
                if (tx_bit <= 4'd7) begin        // next: data bit tx_bit
                    txd   <= tx_sh[0];
                    tx_sh <= {1'b0, tx_sh[7:1]};
                end else if (tx_bit == 4'd8) begin
                    txd <= ~tx_inj;              // T-4 stop bit
                end else begin                   // bit 9 of an injected byte
                    txd <= 1'b1;                 // T-5 guard bit
                end
            end
        end
    end

    assign tx_idle = (tx_level == 11'd0) && !tx_busy;   // T-6

    // =====================================================================
    // Receiver (R-1 .. R-7)
    // =====================================================================
    logic        rx_s1, rx_s2;      // two-stage synchronizer
    logic [15:0] div_d1, div_d2;    // div delayed with the synchronizer
    typedef enum logic [1:0] {RX_HUNT, RX_BITS, RX_WAITHI} rx_state_t;
    rx_state_t   rx_st;
    logic [3:0]  rx_k;              // bit being waited for: 0 start .. 9 stop
    logic [15:0] rx_cnt;
    logic [15:0] rx_d;
    logic [7:0]  rx_sh;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            rx_s1  <= 1'b1;
            rx_s2  <= 1'b1;
            div_d1 <= 16'd16;
            div_d2 <= 16'd16;
        end else begin
            rx_s1  <= rxd;
            rx_s2  <= rx_s1;
            div_d1 <= div;
            div_d2 <= div_d1;
        end
    end

    // The FSM sees at edge E the first stage's sample of edge E-2 (rx_s2) and
    // the div sampled at edge E-2 (div_d2).
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            rx_st      <= RX_HUNT;
            rx_k       <= 4'd0;
            rx_cnt     <= 16'd0;
            rx_d       <= 16'd16;
            rx_sh      <= 8'd0;
            rx_valid   <= 1'b0;
            rx_byte    <= 8'd0;
            rx_stop_ok <= 1'b0;
        end else begin
            rx_valid <= 1'b0;
            unique case (rx_st)
                RX_HUNT: begin
                    if (!rx_s2) begin                    // R-2: f = E-2
                        rx_st  <= RX_BITS;
                        rx_k   <= 4'd0;
                        rx_d   <= div_d2;
                        rx_cnt <= {1'b0, div_d2[15:1]} - 16'd1;   // H-1
                    end
                end
                RX_BITS: begin
                    if (rx_cnt != 16'd0) begin
                        rx_cnt <= rx_cnt - 16'd1;
                    end else begin                       // sample of f+H+k*D
                        rx_cnt <= rx_d - 16'd1;
                        rx_k   <= rx_k + 4'd1;
                        if (rx_k == 4'd0) begin
                            if (rx_s2) rx_st <= RX_HUNT; // R-4 false start
                        end else if (rx_k <= 4'd8) begin
                            rx_sh <= {rx_s2, rx_sh[7:1]};
                        end else begin                   // stop bit: E = g+2
                            rx_valid   <= 1'b1;          // R-5
                            rx_byte    <= rx_sh;
                            rx_stop_ok <= rx_s2;
                            rx_st      <= rx_s2 ? RX_HUNT : RX_WAITHI;   // R-6
                        end
                    end
                end
                RX_WAITHI: begin
                    if (rx_s2) rx_st <= RX_HUNT;         // h = E-2
                end
                default: rx_st <= RX_HUNT;
            endcase
        end
    end

    assign rx_idle = (rx_st == RX_HUNT);                 // R-7

    // =====================================================================
    // Receive buffer (B-1 .. B-3)
    // =====================================================================
    logic [RAW-1:0] rx_wptr, rx_rptr, rx_rptr_nx;
    logic           rx_wr, rx_do_pop;
    logic [8:0]     rx_wdata, rx_rdata, rx_byp;
    logic           rx_use_byp;

    assign rx_wr      = rx_valid && (rx_level != RX_FULL_LVL);   // B-2: full test first
    assign rx_do_pop  = rx_pop && (rx_level != 11'd0);           // B-3
    assign rx_wdata   = {~rx_stop_ok, rx_byte};                  // B-1
    assign rx_rptr_nx = rx_do_pop ? ((rx_rptr == RAW'(RX_DEPTH - 1)) ? '0 : rx_rptr + 1'b1)
                                  : rx_rptr;

    uart_sdp_ram #(.DEPTH(RX_DEPTH), .WIDTH(9), .AW(RAW)) u_rxram (
        .clk  (clk),
        .we   (rx_wr),
        .waddr(rx_wptr),
        .wdata(rx_wdata),
        .raddr(rx_rptr_nx),
        .rdata(rx_rdata)
    );

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            rx_wptr    <= '0;
            rx_rptr    <= '0;
            rx_level   <= '0;
            rx_use_byp <= 1'b0;
            rx_byp     <= 9'd0;
        end else begin
            if (rx_wr)
                rx_wptr <= (rx_wptr == RAW'(RX_DEPTH - 1)) ? '0 : rx_wptr + 1'b1;
            rx_rptr  <= rx_rptr_nx;
            rx_level <= rx_level + {10'd0, rx_wr} - {10'd0, rx_do_pop};
            // The written entry is the new head: the RAM read of this edge
            // does not see it, so the head comes from the bypass register.
            rx_use_byp <= rx_wr && (rx_wptr == rx_rptr_nx);
            rx_byp     <= rx_wdata;
        end
    end

    assign rx_head = rx_use_byp ? rx_byp : rx_rdata;

    // =====================================================================
    // Frame parser (P-0 .. P-5) and counters
    // =====================================================================
    function automatic logic [15:0] crc16_upd(input logic [15:0] c, input logic [7:0] b);
        logic [15:0] r;
        r = c ^ {b, 8'h00};
        for (int i = 0; i < 8; i++)
            r = r[15] ? ((r << 1) ^ 16'h1021) : (r << 1);
        return r;
    endfunction

    typedef enum logic [2:0] {P_HUNT, P_LEN, P_PAY, P_CRCHI, P_CRCLO} p_state_t;
    p_state_t    p_st;
    logic [6:0]  p_rem;
    logic [15:0] p_crc;
    logic [7:0]  p_hi;
    logic        inc_good, inc_bad, inc_ferr, inc_ovf, inc_drop;

    always_comb begin
        inc_good = 1'b0;
        inc_bad  = 1'b0;
        inc_ferr = 1'b0;
        if (rx_valid) begin
            if (!rx_stop_ok) begin
                inc_ferr = 1'b1;                                     // P-0
            end else begin
                unique case (p_st)
                    P_LEN:   inc_bad  = (rx_byte == 8'd0) || (rx_byte > 8'd64);
                    P_CRCLO: begin
                        inc_good = ({p_hi, rx_byte} == p_crc);
                        inc_bad  = ({p_hi, rx_byte} != p_crc);
                    end
                    default: ;
                endcase
            end
        end
    end
    assign inc_ovf  = rx_valid && (rx_level == RX_FULL_LVL);
    assign inc_drop = tx_push && !tx_acc;

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            p_st  <= P_HUNT;
            p_rem <= 7'd0;
            p_crc <= 16'hFFFF;
            p_hi  <= 8'd0;
        end else if (rx_valid) begin
            if (!rx_stop_ok) begin
                p_st <= P_HUNT;                                      // P-0
            end else begin
                unique case (p_st)
                    P_HUNT: if (rx_byte == 8'h7E) p_st <= P_LEN;     // P-1
                    P_LEN: begin                                     // P-2
                        if ((rx_byte == 8'd0) || (rx_byte > 8'd64)) begin
                            p_st <= P_HUNT;
                        end else begin
                            p_st  <= P_PAY;
                            p_rem <= rx_byte[6:0];
                            p_crc <= 16'hFFFF;
                        end
                    end
                    P_PAY: begin                                     // P-3
                        p_crc <= crc16_upd(p_crc, rx_byte);
                        p_rem <= p_rem - 7'd1;
                        if (p_rem == 7'd1) p_st <= P_CRCHI;
                    end
                    P_CRCHI: begin                                   // P-4
                        p_hi <= rx_byte;
                        p_st <= P_CRCLO;
                    end
                    P_CRCLO: p_st <= P_HUNT;                         // P-5
                    default: p_st <= P_HUNT;
                endcase
            end
        end
    end

    always_ff @(posedge clk) begin
        if (!rst_n || cnt_clear) begin            // clear wins over increments
            cnt_good   <= 32'd0;
            cnt_bad    <= 32'd0;
            cnt_ferr   <= 32'd0;
            cnt_ovf    <= 32'd0;
            cnt_txdrop <= 32'd0;
        end else begin
            if (inc_good) cnt_good   <= cnt_good   + 32'd1;
            if (inc_bad)  cnt_bad    <= cnt_bad    + 32'd1;
            if (inc_ferr) cnt_ferr   <= cnt_ferr   + 32'd1;
            if (inc_ovf)  cnt_ovf    <= cnt_ovf    + 32'd1;
            if (inc_drop) cnt_txdrop <= cnt_txdrop + 32'd1;
        end
    end

    assign all_idle = tx_idle && rx_idle && !rx_valid;   // S-2
endmodule
