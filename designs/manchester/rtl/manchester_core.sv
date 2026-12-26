// manchester_core: IEEE 802.3 Manchester transmitter + receiver (spec/architecture.md §3..§5).
// Order 20261226-896c3a. Written for this order (not the IP library's vulcan_manchester).
//
// Transmitter (§4): accept edge a (tx_start && tx_ready), frame start S = a + 1.
//   Registered outputs tx_line / tx_active / tx_half; a half-bit down counter (hrem) and the half index (tx_half).
//   Byte fetch: P_0 = a + 4; byte j+1 at P_{j+1} = L_j + 1, where L_j = S + (8j+1)D is the edge whose value is the
//   first half of byte j's first data bit (spacing 8D >= 128).  tx_pop is high in the cycle before each P_j.
//   tx_ready: 0 after edge a, 1 again after edge S + (B+3)D - 2 (sampled 1 from S + (B+3)D - 1).
// Receiver (§5): rx_line is sampled into xs1 at edge e (= x(e)); the rules of logical edge e (frame end ->
//   timeout -> transition -> start) are evaluated with xs1 = x(e), xs2 = x(e-1) and registered at edge e + 1,
//   so every decision reaches the ports Lr = 1 cycle after its edge.  ca = e - A, cl = e - L (values for the edge
//   being processed).
module manchester_core (
    input  logic        clk,
    input  logic        rst_n,
    // transmit
    input  logic        tx_start,
    input  logic [15:0] tx_div,
    input  logic [10:0] tx_len,
    output logic        tx_ready,
    input  logic [7:0]  tx_byte,
    output logic        tx_pop,
    output logic        tx_line,
    output logic        tx_active,
    output logic [14:0] tx_half,
    // receive
    input  logic        rx_line,
    input  logic [15:0] rx_div,
    output logic        rx_busy,
    output logic        rx_byte_valid,
    output logic [7:0]  rx_byte,
    output logic [1:0]  rx_invalid,
    output logic        rx_frame_end,
    output logic [10:0] rx_frame_len,
    output logic [2:0]  rx_frame_resid
);

    // ------------------------------------------------------------------------------------------------------
    // Transmitter
    // ------------------------------------------------------------------------------------------------------
    localparam logic [1:0] TS_IDLE = 2'd0, TS_START = 2'd1, TS_FRAME = 2'd2, TS_TAIL = 2'd3;

    logic [1:0]  ts;
    logic [15:0] h0m1, h1m1;      // H0 - 1, H1 - 1
    logic [17:0] d3m3;            // 3D - 3
    logic [14:0] last_half;       // 2B - 1 = 16N + 1
    logic [15:0] hrem;            // cycles left in the current half after this one
    logic [17:0] icnt;            // idle-tail counter
    logic        curv;            // value of the current bit
    logic [6:0]  sh;              // remaining bits of the current byte (LSB next)
    logic [2:0]  bib;             // index of the current data bit in its byte (7 at the start bit)
    logic [7:0]  nxt;             // prefetched next byte
    logic [10:0] rem;             // bytes still to fetch
    logic [2:0]  p0;              // schedule of the first fetch (P_0 = a + 4)

    wire accept = tx_start && tx_ready;

    // 3D - 3 and the half lengths from the input divider, latched at the accept edge
    wire [17:0] div18   = {2'b00, tx_div};
    wire [17:0] d3m3_in = (div18 << 1) + div18 - 18'd3;
    wire [15:0] h0_in   = {1'b0, tx_div[15:1]};
    wire [15:0] h1_in   = tx_div - h0_in;

    // next bit when the line moves from the second half of bit k to the first half of bit k+1
    wire       ld_byte = (bib == 3'd7);
    wire       newv    = ld_byte ? nxt[0] : sh[0];

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            ts        <= TS_IDLE;
            tx_ready  <= 1'b1;
            tx_pop    <= 1'b0;
            tx_line   <= 1'b0;
            tx_active <= 1'b0;
            tx_half   <= '0;
            h0m1      <= '0;
            h1m1      <= '0;
            d3m3      <= '0;
            last_half <= '0;
            hrem      <= '0;
            icnt      <= '0;
            curv      <= 1'b0;
            sh        <= '0;
            bib       <= 3'd7;
            nxt       <= '0;
            rem       <= '0;
            p0        <= '0;
        end else begin
            tx_pop <= 1'b0;
            if (tx_pop) nxt <= tx_byte;

            // first fetch: tx_pop high after edge a+3, sampled at a+4
            if (p0 == 3'd3) begin
                tx_pop <= 1'b1;
                p0     <= 3'd0;
            end else if (p0 != 3'd0) begin
                p0 <= p0 + 3'd1;
            end

            case (ts)
                TS_IDLE: begin
                    if (accept) begin
                        ts        <= TS_START;
                        tx_ready  <= 1'b0;
                        h0m1      <= h0_in - 16'd1;
                        h1m1      <= h1_in - 16'd1;
                        d3m3      <= d3m3_in;
                        last_half <= {tx_len, 4'b0000} + 15'd1;
                        rem       <= tx_len - 11'd1;
                        p0        <= 3'd1;
                    end
                end
                TS_START: begin   // edge S: first half of the start bit (low)
                    ts        <= TS_FRAME;
                    tx_active <= 1'b1;
                    tx_half   <= '0;
                    tx_line   <= 1'b0;
                    hrem      <= h0m1;
                    curv      <= 1'b1;
                    bib       <= 3'd7;
                end
                TS_FRAME: begin
                    if (hrem != 16'd0) begin
                        hrem <= hrem - 16'd1;
                    end else if (tx_half == last_half) begin   // edge S + B*D: idle
                        ts        <= TS_TAIL;
                        tx_active <= 1'b0;
                        tx_line   <= 1'b0;
                        icnt      <= d3m3;
                    end else begin
                        tx_half <= tx_half + 15'd1;
                        if (!tx_half[0]) begin                 // first half -> second half of the same bit
                            tx_line <= curv;
                            hrem    <= h1m1;
                        end else begin                         // second half -> first half of the next bit
                            tx_line <= ~newv;
                            curv    <= newv;
                            hrem    <= h0m1;
                            if (ld_byte) begin
                                sh  <= nxt[7:1];
                                bib <= 3'd0;
                                if (rem != 11'd0) begin
                                    tx_pop <= 1'b1;
                                    rem    <= rem - 11'd1;
                                end
                            end else begin
                                sh  <= {1'b0, sh[6:1]};
                                bib <= bib + 3'd1;
                            end
                        end
                    end
                end
                default: begin   // TS_TAIL
                    if (icnt == 18'd0) begin
                        ts       <= TS_IDLE;
                        tx_ready <= 1'b1;
                    end else begin
                        icnt <= icnt - 18'd1;
                    end
                end
            endcase
        end
    end

    // ------------------------------------------------------------------------------------------------------
    // Receiver
    // ------------------------------------------------------------------------------------------------------
    logic        xs1, xs2;        // x(e), x(e-1) while edge e is processed
    logic        rfr;             // FRAME
    logic [17:0] ca, cl;          // e - A, e - L
    logic [1:0]  pend;            // P
    logic [6:0]  sr;              // partial byte, bits >= r are 0
    logic [2:0]  r;
    logic [10:0] n;
    logic [17:0] th_t, th_ti, th_e, th_timd;   // T, TI, E, TI - D

    // thresholds of §5.2 (all fit in 18 bits for D <= 65535: E = 163837)
    wire [19:0] rd20     = {4'b0000, rx_div};
    /* verilator lint_off UNUSEDSIGNAL */
    wire [19:0] t_in     = ((rd20 << 1) + rd20 + 20'd3) >> 2;
    wire [19:0] ti_in    = ((rd20 << 2) + rd20 + 20'd3) >> 2;
    wire [19:0] e_in     = ((rd20 << 2) + rd20) >> 1;
    wire [19:0] timd_in  = (rd20 + 20'd3) >> 2;
    /* verilator lint_on UNUSEDSIGNAL */

    wire tr  = xs1 ^ xs2;
    wire fe  = rfr && (cl == th_e);
    wire to  = rfr && !fe && (ca == th_ti);
    wire mid = rfr && !fe && !to && tr && (ca >= th_t);
    // a transition that is not a middle edge (d < T, or the timeout moved A) only moves L: cl <= 1 below
    wire st  = (!rfr || fe) && tr && xs1;

    wire        to_commit = to && (pend == 2'd2);
    wire [2:0]  nbv  = mid ? ({2'b00, xs1} << pend) : 3'b000;
    wire [3:0]  nbc  = mid ? ({2'b00, pend} + 4'd1) : (to_commit ? 4'd1 : 4'd0);
    wire [9:0]  comb = {3'b000, sr} | ({7'b0000000, nbv} << r);
    wire [3:0]  tot  = {1'b0, r} + nbc;
    wire        full = (tot >= 4'd8);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            xs1            <= 1'b0;
            xs2            <= 1'b0;
            rfr            <= 1'b0;
            ca             <= '0;
            cl             <= '0;
            pend           <= '0;
            sr             <= '0;
            r              <= '0;
            n              <= '0;
            th_t           <= '0;
            th_ti          <= '0;
            th_e           <= '0;
            th_timd        <= '0;
            rx_busy        <= 1'b0;
            rx_byte_valid  <= 1'b0;
            rx_byte        <= '0;
            rx_invalid     <= '0;
            rx_frame_end   <= 1'b0;
            rx_frame_len   <= '0;
            rx_frame_resid <= '0;
        end else begin
            xs1 <= rx_line;
            xs2 <= xs1;

            rx_byte_valid <= 1'b0;
            rx_invalid    <= 2'd0;
            rx_frame_end  <= 1'b0;
            rx_busy       <= rfr || st;

            // step 1: frame end
            if (fe) begin
                rfr            <= 1'b0;
                rx_frame_end   <= 1'b1;
                rx_frame_len   <= n;
                rx_frame_resid <= r;
            end

            // steps 2 and 3 (in FRAME, frame not ended at this edge)
            if (rfr && !fe) begin
                // commits
                if (full) begin
                    rx_byte_valid <= 1'b1;
                    rx_byte       <= comb[7:0];
                    sr            <= {5'b00000, comb[9:8]};
                    r             <= 3'(tot - 4'd8);
                    n             <= n + 11'd1;
                end else begin
                    sr <= comb[6:0];
                    r  <= tot[2:0];
                end
                if (mid)            rx_invalid <= pend;
                else if (to_commit) rx_invalid <= 2'd1;

                // pending count
                if (mid)                        pend <= 2'd0;
                else if (to && pend != 2'd2)    pend <= pend + 2'd1;

                // anchor distance
                if (mid)     ca <= 18'd1;
                else if (to) ca <= th_timd + 18'd1;
                else         ca <= ca + 18'd1;

                // last transition distance
                if (tr) cl <= 18'd1;
                else    cl <= cl + 18'd1;
            end

            // step 4: start (IDLE, or the frame ended at this edge)
            if (st) begin
                rfr     <= 1'b1;
                ca      <= 18'd1;
                cl      <= 18'd1;
                pend    <= 2'd0;
                sr      <= '0;
                r       <= '0;
                n       <= '0;
                th_t    <= t_in[17:0];
                th_ti   <= ti_in[17:0];
                th_e    <= e_in[17:0];
                th_timd <= timd_in[17:0];
            end
        end
    end

endmodule
